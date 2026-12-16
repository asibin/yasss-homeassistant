"""The Yasss integration: TVs as media players with their remotes and screens, and notifications on them."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_TOKEN, CONF_URL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import YasssClient
from .const import DOMAIN
from .coordinator import YasssCoordinator
from .services import async_setup_services

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.IMAGE, Platform.MEDIA_PLAYER, Platform.REMOTE]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type YasssConfigEntry = ConfigEntry[YasssCoordinator]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the notify and update_tile actions once, for every server."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: YasssConfigEntry) -> bool:
    """Connect to one server and add its TVs."""
    if not entry.data.get(CONF_TOKEN):
        # Set up before the server had sign-in: ask for a token.
        raise ConfigEntryAuthFailed("A token from the Yasss admin page (Access) is needed")
    client = YasssClient(async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_TOKEN])
    coordinator = YasssCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: YasssConfigEntry) -> bool:
    """Remove the server's TVs."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: YasssConfigEntry, device: dr.DeviceEntry
) -> bool:
    """A TV can be deleted once the server no longer lists it."""
    prefix = f"{entry.unique_id}_"
    coordinator = getattr(entry, "runtime_data", None)
    listed = (coordinator.data if coordinator else None) or {}
    return not any(
        domain == DOMAIN and key.startswith(prefix) and key.removeprefix(prefix) in listed
        for domain, key in device.identifiers
    )
