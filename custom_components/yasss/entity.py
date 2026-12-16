"""What every TV's entities share: the device they belong to, and coming and going with the server's list."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import YasssCoordinator


def device_key(coordinator: YasssCoordinator, device_id: str) -> str:
    """A TV's identity in Home Assistant: the server's and the TV's IDs."""
    return f"{coordinator.config_entry.unique_id}_{device_id}"


def add_per_tv(
    coordinator: YasssCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    make: Callable[[YasssCoordinator, str, Callable[[str], None]], YasssEntity],
) -> Callable[[], None]:
    """Add an entity for each TV, and for each TV that appears later; the listener's remover."""
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = [make(coordinator, device_id, known.discard) for device_id in coordinator.data if device_id not in known]
        known.update(entity.device_id for entity in new)
        if new:
            async_add_entities(new)

    add_new()
    return coordinator.async_add_listener(add_new)


class YasssEntity(CoordinatorEntity[YasssCoordinator]):
    """An entity of one TV running Yasss."""

    _attr_has_entity_name = True
    # The part after the TV's key in the unique ID; none for the media player, as before 0.4.0.
    _key: str | None = None

    def __init__(self, coordinator: YasssCoordinator, device_id: str, forget: Callable[[str], None]) -> None:
        """Follow one device of the coordinator's; forget is called when the entity goes, so it can come back."""
        super().__init__(coordinator)
        self.device_id = device_id
        self._forget = forget
        self._device_key = device_key(coordinator, device_id)
        self._attr_unique_id = f"{self._device_key}_{self._key}" if self._key else self._device_key
        name, model, version = self._description()
        # Each entity names the device in full, so whichever is added first gives the entity IDs their TV's name.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._device_key)},
            manufacturer="Yasss",
            name=name,
            model=model,
            sw_version=version,
        )

    def _description(self) -> tuple[str, str | None, str | None]:
        """The TV's name, model and app version."""
        device = self._device
        return device.get("name") or self.device_id, device.get("model"), device.get("app_version")

    async def async_will_remove_from_hass(self) -> None:
        """A deleted entity is added again if the server lists its TV again.

        Renaming the entity ID or reloading also removes the entity, to add it again at
        once; only a deletion leaves no registry entry behind.
        """
        await super().async_will_remove_from_hass()
        if not er.async_get(self.hass).async_get_entity_id(self.platform.domain, DOMAIN, self._attr_unique_id or ""):
            self._forget(self.device_id)

    @property
    def _device(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self.device_id, {})

    @property
    def available(self) -> bool:
        """Known to the server; a TV that is off is still there."""
        return super().available and self.device_id in (self.coordinator.data or {})
