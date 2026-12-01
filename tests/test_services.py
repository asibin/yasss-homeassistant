"""The notify action."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
import voluptuous as vol

from custom_components.yasss.const import DOMAIN

from .conftest import API


def notified(server: AiohttpClientMocker) -> list[dict]:
    return [call[2] for call in server.mock_calls if str(call[1]).endswith("/notify")]


async def test_notify_with_camera(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """The doorbell: a title, the camera, how long and where."""
    await hass.services.async_call(
        DOMAIN,
        "notify",
        {"title": "Someone is at the door", "camera": "camera.entrance", "duration": 20, "position": "top_right"},
        blocking=True,
    )
    assert notified(server) == [
        {
            "title": "Someone is at the door",
            "camera": "camera.entrance",
            "duration_seconds": 20,
            "position": "top_right",
        }
    ]


async def test_notify_defaults(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """Only what was given is sent, with the default duration."""
    await hass.services.async_call(DOMAIN, "notify", {"title": "Dinner", "message": "Ready"}, blocking=True)
    assert notified(server) == [{"title": "Dinner", "message": "Ready", "duration_seconds": 20}]


@pytest.mark.parametrize(
    "data",
    [
        {"title": ""},
        {"title": "x" * 101},
        {"title": "Door", "camera": "light.kitchen"},
        {"title": "Door", "duration": 1000},
        {"title": "Door", "position": "middle"},
        {"title": "Door", "image_url": "not a url"},
    ],
)
async def test_notify_validation(hass: HomeAssistant, loaded: MockConfigEntry, data: dict) -> None:
    """Fields are checked before anything is sent."""
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "notify", data, blocking=True)


async def test_notify_no_server(hass: HomeAssistant) -> None:
    """With no server set up the action says so."""
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "notify", {"title": "Door"}, blocking=True)


async def test_notify_server_refuses(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """The server's refusal reaches the automation's trace."""
    server.clear_requests()
    server.get(f"{API}/devices", json={"items": []})
    server.post(f"{API}/notify", status=422, json={"title": "Validation failed", "detail": "camera not found"})
    with pytest.raises(HomeAssistantError, match="camera not found"):
        await hass.services.async_call(DOMAIN, "notify", {"title": "Door"}, blocking=True)
