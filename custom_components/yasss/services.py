"""The actions: notify (a message, and a camera's live picture, on the TVs) and
update_tile (data for a dashboard's pushed tile)."""

from __future__ import annotations

import math
import re
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .api import YasssAuthError, YasssError, YasssNotFound
from .const import (
    ATTR_CAMERA,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DASHBOARD,
    ATTR_DURATION,
    ATTR_ENTRIES,
    ATTR_HEADLINE,
    ATTR_IMAGE_URL,
    ATTR_LABEL,
    ATTR_LINES,
    ATTR_MESSAGE,
    ATTR_POSITION,
    ATTR_TILE,
    ATTR_TITLE,
    ATTR_UNIT,
    ATTR_VALUE,
    DEFAULT_DURATION,
    DOMAIN,
    POSITIONS,
    SERVICE_NOTIFY,
    SERVICE_UPDATE_TILE,
)

NOTIFY_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_TITLE): vol.All(cv.string, vol.Length(min=1, max=100)),
        vol.Optional(ATTR_MESSAGE): vol.All(cv.string, vol.Length(max=300)),
        vol.Optional(ATTR_CAMERA): cv.entity_domain("camera"),
        vol.Optional(ATTR_IMAGE_URL): vol.All(cv.url, vol.Length(max=2000)),
        vol.Optional(ATTR_DURATION, default=DEFAULT_DURATION): vol.All(vol.Coerce(int), vol.Range(min=3, max=300)),
        vol.Optional(ATTR_POSITION): vol.In(POSITIONS),
    }
)


NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?\Z", re.ASCII)


def text(limit: int, minimum: int = 0) -> Any:
    """Text of at most limit bytes, as the server counts it."""

    def check(value: Any) -> str:
        value = cv.string(value)
        if not minimum <= len(value.encode()) <= limit:
            raise vol.Invalid(f"text of {minimum} to {limit} bytes")
        return value

    return check


def tile_value(value: Any) -> float | int | str:
    """A tile's value: a number, also one a template gave as text, or a word of at most 40 bytes."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, int):
        if abs(value) > 2**53:
            raise vol.Invalid("a number the server can keep")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise vol.Invalid("a finite number")
        return value
    if isinstance(value, str):
        word = value.strip()
        # Plain ASCII numbers only; "007" or "1_000" stay as written.
        if NUMBER.match(word) and not re.match(r"[+-]?0\d", word):
            if re.fullmatch(r"[+-]?\d+", word):
                return tile_value(int(word))
            return tile_value(float(word))
        if 1 <= len(word.encode()) <= 40:
            return word
    raise vol.Invalid("a number or a word of at most 40 bytes")


def some_data(data: dict[str, Any]) -> dict[str, Any]:
    """At least one of the tile's fields."""
    if not any(k in data for k in (ATTR_VALUE, ATTR_HEADLINE, ATTR_LINES, ATTR_ENTRIES)):
        raise vol.Invalid("give a value, a headline, lines or entries")
    return data


def entry(value: Any) -> dict[str, str]:
    """A list tile's entry: a title, and a line unless it is missing or empty."""
    if not isinstance(value, dict) or set(value) - {"title", "line"}:
        raise vol.Invalid("an entry is a title and a line")
    out = {"title": text(120, 1)(value.get("title"))}
    if value.get("line") not in (None, ""):
        out["line"] = text(300)(value["line"])
    return out


UPDATE_TILE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
            vol.Required(ATTR_DASHBOARD): text(64, 1),
            vol.Required(ATTR_TILE): vol.All(cv.string, vol.Match(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")),
            vol.Optional(ATTR_VALUE): tile_value,
            vol.Optional(ATTR_UNIT): text(40),
            vol.Optional(ATTR_LABEL): text(40),
            vol.Optional(ATTR_HEADLINE): text(120),
            vol.Optional(ATTR_LINES): vol.All(cv.ensure_list, vol.Length(max=6), [text(200)]),
            vol.Optional(ATTR_ENTRIES): vol.All(cv.ensure_list, vol.Length(max=20), [entry]),
        }
    ),
    some_data,
)


class NoDashboard(Exception):
    """This server has no dashboard by that name or ID."""


def find_board(boards: list[dict[str, str]], wanted: str) -> str | None:
    """A dashboard's ID by its ID or its name; exact case first. None to try it as an ID."""
    if any(b["id"] == wanted for b in boards):
        return wanted
    for named in (
        [b for b in boards if b["name"] == wanted],
        [b for b in boards if b["name"].casefold() == wanted.casefold()],
    ):
        if len(named) == 1:
            return named[0]["id"]
        if len(named) > 1:
            # Counted against this server alone; the others are still tried.
            raise YasssError(f"several dashboards are named {wanted}; give its ID from the admin page")
    if wanted.isascii() and wanted.isalnum():
        return None
    raise NoDashboard


def _loaded(hass: HomeAssistant, call: ServiceCall) -> list:
    """The servers the action is for: the one named, or every one set up."""
    entries = [e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED]
    if entry_id := call.data.get(ATTR_CONFIG_ENTRY_ID):
        entries = [e for e in entries if e.entry_id == entry_id]
    if not entries:
        raise ServiceValidationError("No Yasss server is set up and connected")
    return entries


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register yasss.notify and yasss.update_tile."""

    async def notify(call: ServiceCall) -> None:
        entries = _loaded(hass, call)
        body: dict[str, Any] = {"title": call.data[ATTR_TITLE], "duration_seconds": call.data[ATTR_DURATION]}
        for attr, key in (
            (ATTR_MESSAGE, "message"),
            (ATTR_CAMERA, "camera"),
            (ATTR_IMAGE_URL, "image_url"),
            (ATTR_POSITION, "position"),
        ):
            if attr in call.data:
                body[key] = call.data[attr]
        errors = []
        for entry in entries:
            try:
                await entry.runtime_data.client.notify(body)
            except YasssAuthError:
                entry.async_start_reauth(hass)
                errors.append(f"{entry.title}: the server refused the token; enter a new one")
            except YasssError as err:
                errors.append(f"{entry.title}: {err}")
        if errors:
            raise HomeAssistantError("; ".join(errors))

    hass.services.async_register(
        DOMAIN, SERVICE_NOTIFY, notify, schema=NOTIFY_SCHEMA, supports_response=SupportsResponse.NONE
    )

    async def update_tile(call: ServiceCall) -> None:
        entries = _loaded(hass, call)
        body: dict[str, Any] = {
            key: call.data[key]
            for key in (ATTR_VALUE, ATTR_UNIT, ATTR_LABEL, ATTR_HEADLINE, ATTR_LINES, ATTR_ENTRIES)
            if key in call.data
        }
        wanted = call.data[ATTR_DASHBOARD].strip()
        # Dashboards are each server's own: with several servers, those without it are passed over.
        errors, found = [], False
        for config in entries:
            client = config.runtime_data.client
            try:
                board = find_board(await client.dashboards(), wanted)
                try:
                    await client.update_tile(board or wanted, call.data[ATTR_TILE], body)
                except YasssNotFound:
                    if board is None:
                        raise NoDashboard from None
                    raise
                found = True
            except NoDashboard:
                continue
            except YasssAuthError:
                config.async_start_reauth(hass)
                errors.append(f"{config.title}: the server refused the token; enter a new one")
            except YasssError as err:
                found = True
                errors.append(f"{config.title}: {err}")
        if errors:
            raise HomeAssistantError("; ".join(errors))
        if not found:
            raise HomeAssistantError(
                f"no dashboard named or with the ID {wanted} that has a tile {call.data[ATTR_TILE]}"
            )

    hass.services.async_register(
        DOMAIN, SERVICE_UPDATE_TILE, update_tile, schema=UPDATE_TILE_SCHEMA, supports_response=SupportsResponse.NONE
    )
