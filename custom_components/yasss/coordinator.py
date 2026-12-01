"""Reads the TVs every few seconds."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import YasssAuthError, YasssClient, YasssError
from .const import DOMAIN, SCAN_INTERVAL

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
        return {d["id"]: d for d in devices}

    def item(self, item_id: str) -> dict[str, Any]:
        """A playing title's details, read when it first played."""
        return self._items.get(item_id, {})
