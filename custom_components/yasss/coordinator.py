"""Reads the TVs every few seconds."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import YasssAuthError, YasssClient, YasssError, YasssInvalid, YasssNotFound
from .const import (
    COMMAND_FOLLOW_UP,
    DOMAIN,
    EXPECT_FOR,
    EXPECT_POSITION_MS,
    OWNER_PROFILE,
    SCAN_INTERVAL,
    SCREENSHOT_LOOK,
    SCREENSHOT_WAIT,
)

_LOGGER = logging.getLogger(__name__)


class YasssCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """The TVs by their ID, and the runtime and poster of what they play."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: YasssClient) -> None:
        """Poll the server through the client."""
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL)
        self.client = client
        # Titles do not change while they play: each is read once, and kept
        # only while some TV plays it.
        self._items: dict[str, dict[str, Any]] = {}
        # What a command is expected to have done to a TV's playback (None: stopped), the title it
        # was given for, and until when it is kept over polls that still have the TV's report
        # from before it.
        self._expected: dict[str, tuple[datetime, dict[str, Any] | None, str]] = {}
        self._follow_up: CALLBACK_TYPE | None = None
        self._follow_up_job = HassJob(self._async_follow_up, "yasss follow-up read", cancel_on_shutdown=True)

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        try:
            devices = await self.client.devices()
        except YasssAuthError as err:
            # Revoked, or sign-in now required: Home Assistant asks for a new token.
            raise ConfigEntryAuthFailed(str(err)) from err
        except YasssError as err:
            raise UpdateFailed(str(err)) from err
        playing = {d["playing"]["item_id"] for d in devices if d["playing"]}
        self._items = {item_id: item for item_id, item in self._items.items() if item_id in playing}
        for item_id in playing - self._items.keys():
            try:
                self._items[item_id] = await self.client.item(item_id)
            except YasssError as err:
                # Not kept: the next poll asks again.
                _LOGGER.debug("Reading %s: %s", item_id, err)
        return self._with_expected({d["id"]: d for d in devices})

    def _with_expected(self, data: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """The TVs as read, with what a recent command did that their reports do not say yet."""
        now = dt_util.utcnow()
        for device_id, (until, playing, item_id) in list(self._expected.items()):
            device = data.get(device_id)
            if device is None or now >= until or settled(device.get("playing"), playing, item_id, now):
                del self._expected[device_id]
                continue
            data[device_id] = {**device, "playing": playing}
        return data

    def item(self, item_id: str) -> dict[str, Any]:
        """A playing title's details, read when it first played."""
        return self._items.get(item_id, {})

    def tv_name(self, device_id: str) -> str:
        """A TV's name, for messages."""
        return (self.data or {}).get(device_id, {}).get("name") or device_id

    def profile(self, device_id: str) -> str:
        """The profile a TV watches as now: that of its last request, else the owner's."""
        return (self.data or {}).get(device_id, {}).get("profile") or OWNER_PROFILE

    def _failed(self, device_id: str, err: YasssError, command: str) -> HomeAssistantError:
        """A refusal as an error for the automation's trace."""
        name = self.tv_name(device_id)
        if isinstance(err, YasssAuthError):
            self.config_entry.async_start_reauth(self.hass)
            return HomeAssistantError(f"{name}: the Yasss server refused the token; enter a new one")
        if isinstance(err, YasssInvalid) and (not err.fields or "command" in err.fields):
            # An older server: the command, or one of its fields, is not one it knows.
            return HomeAssistantError(
                f"{name}: the Yasss server does not take the {command} command; update Yasss ({err})"
            )
        return HomeAssistantError(f"{name}: {err}")

    async def command(self, device_id: str, command: str, **fields: Any) -> None:
        """Sends a command to one TV; an error for Home Assistant when it is refused or the TV is off."""
        try:
            reached = await self.client.command({"devices": [device_id], "command": command, **fields})
        except YasssError as err:
            raise self._failed(device_id, err, command) from err
        if device_id not in reached:
            raise HomeAssistantError(f"{self.tv_name(device_id)} is not connected")
        self._expect(device_id, command, fields)
        if command != "screenshot":
            self._read_soon()

    @callback
    def _expect(self, device_id: str, command: str, fields: dict[str, Any]) -> None:
        """Shows what a pause, resume, seek or stop does at once, before the TV reports it."""
        device = (self.data or {}).get(device_id)
        if device is None or not device.get("playing"):
            return
        playing = device["playing"]
        now = dt_util.utcnow()
        expected: dict[str, Any] | None
        if command == "stop":
            expected = None
        elif command in ("pause", "resume"):
            expected = {**playing, "paused": command == "pause", "position_ms": position_now(playing, now)}
        elif command == "seek" and isinstance(fields.get("position_ms"), int):
            expected = {**playing, "position_ms": fields["position_ms"]}
        else:
            # A key, a title or a queue: what it does is the TV's to say.
            return
        if expected is not None:
            expected["at"] = now.isoformat()
        self._expected[device_id] = (now + EXPECT_FOR, expected, playing["item_id"])
        self.async_set_updated_data({**self.data, device_id: {**device, "playing": expected}})

    @callback
    def _read_soon(self) -> None:
        """Reads the TVs again in a moment, when the TV has said what the command did."""
        if self._follow_up is not None:
            self._follow_up()
        self._follow_up = async_call_later(self.hass, COMMAND_FOLLOW_UP, self._follow_up_job)

    async def _async_follow_up(self, _now: datetime) -> None:
        self._follow_up = None
        await self.async_refresh()

    async def async_shutdown(self) -> None:
        """No read is left waiting once the entry goes."""
        if self._follow_up is not None:
            self._follow_up()
            self._follow_up = None
        await super().async_shutdown()

    async def add_to_queue(self, device_id: str, profile: str, item_ids: list[str], at: str) -> None:
        """Adds titles to the play queue of the profile a TV plays as."""
        try:
            await self.client.add_to_queue(profile, item_ids, at)
        except YasssNotFound as err:
            raise HomeAssistantError(
                f"{self.tv_name(device_id)}: an item is not in the library, or the Yasss server is too old for"
                f" play queues ({err})"
            ) from err
        except YasssError as err:
            raise self._failed(device_id, err, "queue") from err

    async def take_screenshot(self, device_id: str) -> None:
        """Asks a TV for a picture of its screen and waits until the server has it."""
        # The server's own, not the last poll's: one taken since then is not this one.
        try:
            before = (await self.client.device(device_id))["screenshot_at"]
        except YasssError as err:
            raise self._failed(device_id, err, "screenshot") from err
        await self.command(device_id, "screenshot")
        loop = asyncio.get_running_loop()
        until = loop.time() + SCREENSHOT_WAIT
        while loop.time() < until:
            await asyncio.sleep(SCREENSHOT_LOOK)
            try:
                device = await self.client.device(device_id)
            except YasssError as err:
                raise self._failed(device_id, err, "screenshot") from err
            if (at := device["screenshot_at"]) and at != before:
                if self.data and device_id in self.data:
                    # Kept until the next poll brings it, so the picture shows now.
                    self.async_set_updated_data({**self.data, device_id: {**self.data[device_id], "screenshot_at": at}})
                return
        raise HomeAssistantError(f"{self.tv_name(device_id)} did not send a picture of its screen")


def position_now(playing: dict[str, Any], now: datetime) -> int | None:
    """Where playback is now, in ms: the last report, moved on by the time since if it plays."""
    position = playing.get("position_ms")
    if position is None or playing.get("paused"):
        return position
    at = dt_util.parse_datetime(playing.get("at") or "")
    if at is None:
        return position
    return max(position + int((now - at).total_seconds() * 1000), 0)


def settled(reported: dict[str, Any] | None, expected: dict[str, Any] | None, item_id: str, now: datetime) -> bool:
    """Whether the TV's report says what a command on [item_id] was expected to do, or something else happened.

    Another title, or nothing playing where something was expected, means the TV moved on: the
    report is shown.
    """
    if reported is None:
        return True
    if reported.get("item_id") != item_id:
        return True
    if expected is None:
        # Stopped, and the TV still reports the title: its report is from before the stop.
        return False
    if bool(reported.get("paused")) != bool(expected.get("paused")):
        return False
    there, wanted = position_now(reported, now), position_now(expected, now)
    return there is None or wanted is None or abs(there - wanted) <= EXPECT_POSITION_MS
