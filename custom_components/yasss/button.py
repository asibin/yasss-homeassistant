"""Each TV's Take screenshot button: asks the TV for a picture of its screen, for its Screen image."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import YasssConfigEntry
from .entity import YasssEntity, add_per_tv

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: YasssConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add a button for each TV, and for each TV that appears later."""
    entry.async_on_unload(add_per_tv(entry.runtime_data, async_add_entities, YasssScreenshotButton))


class YasssScreenshotButton(YasssEntity, ButtonEntity):
    """Takes a picture of what the Yasss app shows on the TV."""

    _attr_translation_key = "screenshot"
    _key = "screenshot"

    async def async_press(self) -> None:
        """Ask the TV, and wait until the server has the picture (a few seconds at most)."""
        await self.coordinator.take_screenshot(self.device_id)
