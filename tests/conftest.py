"""Fixtures: a fake server's answers and a set-up entry."""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.yasss.const import DOMAIN

URL = "http://192.0.2.10:8080"
API = f"{URL}/api/v1"
SERVER_ID = "srv0000000000001"

# A made-up token in the server's format.
TOKEN = "yasss_" + "t" * 43
SIGNED_IN = {"signed_in": True, "admin": False, "required": True, "admin_key_set": True}

INFO = {"name": "mediaserver", "server_id": SERVER_ID, "version": "1.0"}

MOVIE = {
    "id": "item000000000001",
    "type": "movie",
    "title": "Interstellar",
    "runtime": 169,
    "artwork": {"poster": "/api/v1/images/img0000000000001"},
}


def devices(playing: dict[str, Any] | None = None, online: bool = True) -> dict[str, Any]:
    """The devices list with one TV."""
    tv: dict[str, Any] = {
        "id": "tv00000000000001",
        "name": "Living room TV",
        "model": "Android TV",
        "app_version": "1.0.0",
        "online": online,
        "created_at": "2026-01-01T12:02:54Z",
        "last_seen_at": "2026-01-01T12:08:58Z",
    }
    if playing is not None:
        tv["playing"] = playing
    return {"items": [tv]}


PLAYING = {
    "item_id": MOVIE["id"],
    "title": "Interstellar",
    "position_ms": 600000,
    "paused": False,
    "at": "2026-01-01T12:08:58Z",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components."""


@pytest.fixture
def entry() -> MockConfigEntry:
    """A server already set up."""
    return MockConfigEntry(
        domain=DOMAIN, title="mediaserver", unique_id=SERVER_ID, data={CONF_URL: URL, CONF_TOKEN: TOKEN}
    )


@pytest.fixture
def server(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """A server with one TV playing a film."""
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/auth/session", json=SIGNED_IN)
    aioclient_mock.get(f"{API}/devices", json=devices(PLAYING))
    aioclient_mock.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    aioclient_mock.post(f"{API}/devices/commands", json={"reached": ["tv00000000000001"], "not_reached": []})
    aioclient_mock.post(f"{API}/notify", status=202, json={"id": "n1"})
    return aioclient_mock


@pytest.fixture
async def loaded(hass: HomeAssistant, entry: MockConfigEntry, server: AiohttpClientMocker) -> MockConfigEntry:
    """The entry, set up against the server."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
