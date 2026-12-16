"""Each TV's remote: the keys of its remote pressed in the Yasss app, for remote.send_command."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from homeassistant.components.remote import ATTR_DELAY_SECS, ATTR_NUM_REPEATS, DEFAULT_DELAY_SECS, RemoteEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import YasssConfigEntry
from .const import KEYS
from .entity import YasssEntity, add_per_tv

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: YasssConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add a remote for each TV, and for each TV that appears later."""
    entry.async_on_unload(add_per_tv(entry.runtime_data, async_add_entities, YasssRemote))


class YasssRemote(YasssEntity, RemoteEntity):
    """The remote of one TV running Yasss: on while the app is connected."""

    _attr_name = None
    _key = "remote"

    @property
    def is_on(self) -> bool:
        """The app is connected, so keys reach it."""
        return bool(self._device.get("online"))

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        """Press keys in turn, by their names (up, ok, back, play_pause, ...), repeated as asked."""
        keys = [key.strip().lower() for key in command]
        if unknown := [key for key in keys if key not in KEYS]:
            raise ServiceValidationError(f"Unknown key {', '.join(unknown)}; the keys are {', '.join(KEYS)}")
        delay = float(kwargs.get(ATTR_DELAY_SECS, DEFAULT_DELAY_SECS))
        presses = keys * int(kwargs.get(ATTR_NUM_REPEATS, 1))
        for index, key in enumerate(presses):
            if index:
                await asyncio.sleep(delay)
            await self.coordinator.command(self.device_id, "key", key=key)
