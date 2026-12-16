"""Each TV's Take screenshot button and Screen image."""

from __future__ import annotations

from http import HTTPStatus

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.yasss import coordinator as coordinator_module

from .conftest import API, MOVIE, PLAYING, devices

BUTTON = "button.living_room_tv_take_screenshot"
SCREEN = "image.living_room_tv_screen"
TV_ID = "tv00000000000001"
JPEG = b"\xff\xd8\xff\xe0jpeg"


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """No waiting between looks in tests."""
    monkeypatch.setattr(coordinator_module, "SCREENSHOT_LOOK", 0)
    monkeypatch.setattr(coordinator_module, "SCREENSHOT_WAIT", 0.2)


def device(screenshot_at: str | None) -> dict:
    tv = devices(PLAYING)["items"][0]
    if screenshot_at:
        tv["screenshot_at"] = screenshot_at
    return tv


async def test_take_and_show(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, hass_client: ClientSessionGenerator
) -> None:
    """The button asks the TV, waits for the server to have it, and the screen shows it, fetched once."""
    assert hass.states.get(SCREEN).state == STATE_UNKNOWN
    server.get(f"{API}/devices/{TV_ID}", json=device("2026-12-16T10:00:00Z"))
    server.get(f"{API}/devices/{TV_ID}/screenshot", content=JPEG, headers={"Content-Type": "image/jpeg"})
    await hass.services.async_call(BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: BUTTON}, blocking=True)
    await hass.async_block_till_done()
    sent = [c[2] for c in server.mock_calls if str(c[1]).endswith("/devices/commands")]
    assert sent == [{"devices": [TV_ID], "command": "screenshot"}]
    assert hass.states.get(SCREEN).state == "2026-12-16T10:00:00+00:00"

    client = await hass_client()
    for _ in range(2):
        resp = await client.get(f"/api/image_proxy/{SCREEN}")
        assert resp.status == HTTPStatus.OK
        assert await resp.read() == JPEG
    assert len([c for c in server.mock_calls if str(c[1]).endswith("/screenshot")]) == 1


async def test_no_picture_in_time(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A TV that does not send its screen is an error, not a wait without end."""
    server.get(f"{API}/devices/{TV_ID}", json=device(None))
    with pytest.raises(HomeAssistantError, match="did not send a picture"):
        await hass.services.async_call(BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: BUTTON}, blocking=True)


async def test_older_server(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A server without screenshots says so."""
    server.clear_requests()
    server.get(f"{API}/devices", json=devices(PLAYING))
    server.post(f"{API}/devices/commands", status=422, json={"errors": [{"field": "command", "reason": "one of"}]})
    with pytest.raises(HomeAssistantError, match="does not take the screenshot command"):
        await hass.services.async_call(BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: BUTTON}, blocking=True)


async def test_picture_from_poll_and_expiry(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, hass_client: ClientSessionGenerator
) -> None:
    """A picture taken elsewhere (the admin page) shows after a poll; once the server drops it, the last stays."""
    listing = {"items": [device("2026-12-16T11:00:00Z")]}
    server.clear_requests()
    server.get(f"{API}/devices", json=listing)
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    server.get(f"{API}/devices/{TV_ID}/screenshot", content=JPEG, headers={"Content-Type": "image/jpeg"})
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(SCREEN).state == "2026-12-16T11:00:00+00:00"
    client = await hass_client()
    assert await (await client.get(f"/api/image_proxy/{SCREEN}")).read() == JPEG

    server.clear_requests()
    server.get(f"{API}/devices", json=devices(PLAYING))
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    server.get(f"{API}/devices/{TV_ID}/screenshot", status=404, json={"title": "Not found"})
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(SCREEN).state == "2026-12-16T11:00:00+00:00"
    assert await (await client.get(f"/api/image_proxy/{SCREEN}")).read() == JPEG
    assert not [c for c in server.mock_calls if str(c[1]).endswith("/screenshot")]
