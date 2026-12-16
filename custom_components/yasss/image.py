"""Each TV's Screen: the last picture of its screen, taken with its Take screenshot button."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import YasssConfigEntry
from .api import YasssError
from .coordinator import YasssCoordinator
from .entity import YasssEntity, add_per_tv

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: YasssConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add a screen for each TV, and for each TV that appears later."""
    entry.async_on_unload(
        add_per_tv(
            entry.runtime_data,
            async_add_entities,
            lambda coordinator, device_id, forget: YasssScreen(hass, coordinator, device_id, forget),
        )
    )


class YasssScreen(YasssEntity, ImageEntity):
    """What the Yasss app showed on the TV when it last sent its screen.

    The picture is fetched only when it is looked at, once per picture: never polled.
    The server keeps it 10 minutes; the last one fetched stays here after that.
    """

    _attr_translation_key = "screen"
    _attr_content_type = "image/jpeg"
    _key = "screen"
    # The screenshot_at of the picture kept, and the picture.
    _picture: tuple[str, bytes] | None = None

    def __init__(
        self, hass: HomeAssistant, coordinator: YasssCoordinator, device_id: str, forget: Callable[[str], None]
    ) -> None:
        """Follow one TV's screenshot_at."""
        YasssEntity.__init__(self, coordinator, device_id, forget)
        ImageEntity.__init__(self, hass)
        self._at: str | None = None
        self._update_at()

    @callback
    def _update_at(self) -> None:
        """A new picture when the server's screenshot_at moves on; an expired one leaves the last."""
        at = self._device.get("screenshot_at")
        if at and at != self._at and (when := dt_util.parse_datetime(at)) is not None:
            self._at = at
            self._attr_image_last_updated = when

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_at()
        super()._handle_coordinator_update()

    async def async_image(self) -> bytes | None:
        """The picture, fetched from the server the first time it is asked for."""
        if self._picture and (self._picture[0] == self._at or self._at is None):
            return self._picture[1]
        # Labelled with the screenshot_at asked for: a newer one may come while it is fetched.
        at = self._at
        try:
            data, content_type = await self.coordinator.client.screenshot(self.device_id)
        except YasssError:
            # Expired on the server, or not reachable: the last picture, if any.
            return self._picture[1] if self._picture else None
        self._attr_content_type = content_type
        self._picture = (at or "", data)
        return data
