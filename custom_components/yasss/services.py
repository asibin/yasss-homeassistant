"""The notify action: a message, and a camera's live picture, on the TVs."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .api import YasssAuthError, YasssError
from .const import (
    ATTR_CAMERA,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DURATION,
    ATTR_IMAGE_URL,
    ATTR_MESSAGE,
    ATTR_POSITION,
    ATTR_TITLE,
    DEFAULT_DURATION,
    DOMAIN,
    POSITIONS,
    SERVICE_NOTIFY,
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


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register yasss.notify."""

    async def notify(call: ServiceCall) -> None:
        entries = [e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED]
        if entry_id := call.data.get(ATTR_CONFIG_ENTRY_ID):
            entries = [e for e in entries if e.entry_id == entry_id]
        if not entries:
            raise ServiceValidationError("No Yasss server is set up and connected")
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
