"""The TV actions: press_key, queue and play_playlist, and play_media for a playlist."""

from __future__ import annotations

from homeassistant.components.media_player import (
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_CONTENT_TYPE,
    DOMAIN as MP_DOMAIN,
    SERVICE_PLAY_MEDIA,
)
from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
import voluptuous as vol

from custom_components.yasss.const import DOMAIN

from .conftest import API, MOVIE, PLAYING, devices

TV = "media_player.living_room_tv"
TV_ID = "tv00000000000001"


def commands(server: AiohttpClientMocker) -> list[dict]:
    return [call[2] for call in server.mock_calls if str(call[1]).endswith("/devices/commands")]


def queued(server: AiohttpClientMocker) -> list[tuple[dict, str | None]]:
    return [(call[2], call[3].get("X-Profile")) for call in server.mock_calls if str(call[1]).endswith("/queue/items")]


def as_profile(server: AiohttpClientMocker, profile: str) -> None:
    """The TV says which profile it watches as."""
    listing = devices(PLAYING)
    listing["items"][0]["profile"] = profile
    server.clear_requests()
    server.get(f"{API}/devices", json=listing)
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    server.post(f"{API}/devices/commands", json={"reached": [TV_ID], "not_reached": []})


async def test_press_key(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A key of the remote, to this TV alone."""
    await hass.services.async_call(DOMAIN, "press_key", {ATTR_ENTITY_ID: TV, "key": "ok"}, blocking=True)
    assert commands(server)[-1] == {"devices": [TV_ID], "command": "key", "key": "ok"}


async def test_press_key_by_device(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """The TV's device as the target."""
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), loaded.entry_id)
    await hass.services.async_call(DOMAIN, "press_key", {ATTR_DEVICE_ID: device.id, "key": "home"}, blocking=True)
    assert commands(server) == [{"devices": [TV_ID], "command": "key", "key": "home"}]


async def test_press_key_unknown(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """Only the server's keys are sent."""
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "press_key", {ATTR_ENTITY_ID: TV, "key": "power"}, blocking=True)
    assert commands(server) == []


async def test_older_server(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A server without the command says so clearly."""
    server.clear_requests()
    server.get(f"{API}/devices", json=devices(PLAYING))
    server.post(
        f"{API}/devices/commands",
        status=422,
        json={"title": "Invalid", "errors": [{"field": "command", "reason": "one of play, pause"}]},
    )
    with pytest.raises(HomeAssistantError, match="does not take the key command; update Yasss"):
        await hass.services.async_call(DOMAIN, "press_key", {ATTR_ENTITY_ID: TV, "key": "ok"}, blocking=True)


async def test_queue(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """Titles go into the queue of the profile the TV watches as; nothing plays unless asked."""
    as_profile(server, "mom")
    server.post(f"{API}/queue/items", json={"items": [], "total_runtime": 0, "added": []})
    await loaded.runtime_data.async_refresh()
    await hass.services.async_call(
        DOMAIN, "queue", {ATTR_ENTITY_ID: TV, "item_id": [MOVIE["id"], "item000000000002"], "at": "next"}, blocking=True
    )
    assert queued(server) == [({"item_ids": [MOVIE["id"], "item000000000002"], "at": "next"}, "mom")]
    assert commands(server) == []


async def test_queue_and_play(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """One title, a profile given, and the queue played on the TV."""
    server.post(f"{API}/queue/items", json={"items": [], "total_runtime": 0, "added": []})
    await hass.services.async_call(
        DOMAIN, "queue", {ATTR_ENTITY_ID: TV, "item_id": MOVIE["id"], "profile": "kids", "play": True}, blocking=True
    )
    assert queued(server) == [({"item_ids": [MOVIE["id"]], "at": "end"}, "kids")]
    assert commands(server) == [{"devices": [TV_ID], "command": "queue", "profile": "kids"}]


async def test_queue_owner_by_default(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """A TV that has not said its profile watches as the owner."""
    server.post(f"{API}/queue/items", json={"items": [], "total_runtime": 0, "added": []})
    await hass.services.async_call(DOMAIN, "queue", {ATTR_ENTITY_ID: TV, "item_id": MOVIE["id"]}, blocking=True)
    assert queued(server)[0][1] == "owner"


@pytest.mark.parametrize(
    "data",
    [
        {"item_id": []},
        {"item_id": ["../admin"]},
        {"item_id": MOVIE["id"], "at": "middle"},
        {"item_id": MOVIE["id"], "profile": "Bad Profile"},
    ],
)
async def test_queue_validation(hass: HomeAssistant, loaded: MockConfigEntry, data: dict) -> None:
    """Fields are checked before anything is sent."""
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "queue", {ATTR_ENTITY_ID: TV, **data}, blocking=True)


async def test_queue_unknown_item(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """An item the server does not have, or a server without queues."""
    server.post(f"{API}/queue/items", status=404, json={"title": "Not found", "detail": "no such item"})
    with pytest.raises(HomeAssistantError, match="too old for play queues"):
        await hass.services.async_call(DOMAIN, "queue", {ATTR_ENTITY_ID: TV, "item_id": MOVIE["id"]}, blocking=True)


async def test_play_playlist(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A playlist as the TV's profile, or as the profile given."""
    as_profile(server, "mom")
    await loaded.runtime_data.async_refresh()
    await hass.services.async_call(
        DOMAIN, "play_playlist", {ATTR_ENTITY_ID: TV, "playlist_id": "list000000000001"}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN,
        "play_playlist",
        {ATTR_ENTITY_ID: TV, "playlist_id": "list000000000001", "profile": "owner"},
        blocking=True,
    )
    assert commands(server) == [
        {"devices": [TV_ID], "command": "queue", "profile": "mom", "playlist_id": "list000000000001"},
        {"devices": [TV_ID], "command": "queue", "profile": "owner", "playlist_id": "list000000000001"},
    ]


async def test_play_playlist_refused(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """The server's reason reaches the automation's trace."""
    server.clear_requests()
    server.get(f"{API}/devices", json=devices(PLAYING))
    server.post(
        f"{API}/devices/commands",
        status=422,
        json={"errors": [{"field": "playlist_id", "reason": "no such playlist for that profile"}]},
    )
    with pytest.raises(HomeAssistantError, match="no such playlist for that profile"):
        await hass.services.async_call(
            DOMAIN, "play_playlist", {ATTR_ENTITY_ID: TV, "playlist_id": "list000000000001"}, blocking=True
        )


async def test_play_media_playlist(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """play_media with the playlist type plays it as the TV's profile."""
    await hass.services.async_call(
        MP_DOMAIN,
        SERVICE_PLAY_MEDIA,
        {ATTR_ENTITY_ID: TV, ATTR_MEDIA_CONTENT_ID: "list000000000001", ATTR_MEDIA_CONTENT_TYPE: "playlist"},
        blocking=True,
    )
    assert commands(server) == [
        {"devices": [TV_ID], "command": "queue", "profile": "owner", "playlist_id": "list000000000001"}
    ]
    with pytest.raises(ServiceValidationError, match="playlist ID"):
        await hass.services.async_call(
            MP_DOMAIN,
            SERVICE_PLAY_MEDIA,
            {ATTR_ENTITY_ID: TV, ATTR_MEDIA_CONTENT_ID: "a/b", ATTR_MEDIA_CONTENT_TYPE: "playlist"},
            blocking=True,
        )
