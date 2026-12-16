"""Each TV's remote."""

from __future__ import annotations

from homeassistant.components.remote import (
    ATTR_COMMAND,
    ATTR_DELAY_SECS,
    ATTR_NUM_REPEATS,
    DOMAIN as REMOTE_DOMAIN,
    SERVICE_SEND_COMMAND,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import API, INFO, devices

REMOTE = "remote.living_room_tv"


def keys(server: AiohttpClientMocker) -> list[str]:
    return [call[2]["key"] for call in server.mock_calls if str(call[1]).endswith("/devices/commands")]


async def test_remote_on_and_keys(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """On while the app is connected; send_command presses each key in turn, repeated."""
    assert hass.states.get(REMOTE).state == STATE_ON
    await hass.services.async_call(
        REMOTE_DOMAIN,
        SERVICE_SEND_COMMAND,
        {ATTR_ENTITY_ID: REMOTE, ATTR_COMMAND: ["down", "OK"], ATTR_NUM_REPEATS: 2, ATTR_DELAY_SECS: 0},
        blocking=True,
    )
    assert keys(server) == ["down", "ok", "down", "ok"]


async def test_remote_unknown_key(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A name that is not a key sends nothing, and the error lists the keys."""
    with pytest.raises(ServiceValidationError, match="play_pause"):
        await hass.services.async_call(
            REMOTE_DOMAIN, SERVICE_SEND_COMMAND, {ATTR_ENTITY_ID: REMOTE, ATTR_COMMAND: ["ok", "power"]}, blocking=True
        )
    assert keys(server) == []


async def test_remote_off(hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker) -> None:
    """Off while the app is not connected; a key then is an error."""
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/devices", json=devices(online=False))
    aioclient_mock.post(f"{API}/devices/commands", json={"reached": [], "not_reached": ["tv00000000000001"]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(REMOTE).state == STATE_OFF
    with pytest.raises(HomeAssistantError, match="not connected"):
        await hass.services.async_call(
            REMOTE_DOMAIN, SERVICE_SEND_COMMAND, {ATTR_ENTITY_ID: REMOTE, ATTR_COMMAND: "back"}, blocking=True
        )
