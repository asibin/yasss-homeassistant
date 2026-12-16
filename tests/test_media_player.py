"""The TVs as media players."""

from __future__ import annotations

from homeassistant.components.media_player import (
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_CONTENT_TYPE,
    ATTR_MEDIA_DURATION,
    ATTR_MEDIA_POSITION,
    ATTR_MEDIA_SEEK_POSITION,
    ATTR_MEDIA_TITLE,
    DOMAIN as MP_DOMAIN,
    SERVICE_PLAY_MEDIA,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_URL,
    SERVICE_MEDIA_PAUSE,
    SERVICE_MEDIA_PLAY,
    SERVICE_MEDIA_SEEK,
    SERVICE_MEDIA_STOP,
    STATE_IDLE,
    STATE_OFF,
    STATE_PAUSED,
    STATE_PLAYING,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.yasss import async_remove_config_entry_device
from custom_components.yasss.const import DOMAIN

from .conftest import API, INFO, MOVIE, PLAYING, SERVER_ID, TOKEN, URL, devices

TV = "media_player.living_room_tv"


async def test_playing(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """What the TV plays, with the title's runtime and poster."""
    state = hass.states.get(TV)
    assert state is not None
    assert state.state == STATE_PLAYING
    assert state.attributes[ATTR_MEDIA_TITLE] == "Interstellar"
    assert state.attributes[ATTR_MEDIA_CONTENT_ID] == MOVIE["id"]
    assert state.attributes[ATTR_MEDIA_CONTENT_TYPE] == "movie"
    assert state.attributes[ATTR_MEDIA_DURATION] == 169 * 60
    assert state.attributes[ATTR_MEDIA_POSITION] == 600
    # The poster goes through Home Assistant's proxy, not the server's address.
    assert state.attributes["entity_picture"].startswith("/api/media_player_proxy/")


@pytest.mark.parametrize(
    ("listing", "expected"),
    [
        (devices({**PLAYING, "paused": True}), STATE_PAUSED),
        (devices(), STATE_IDLE),
        (devices(online=False), STATE_OFF),
    ],
)
async def test_states(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker, listing: dict, expected: str
) -> None:
    """Paused, on with nothing playing, and off."""
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/devices", json=listing)
    aioclient_mock.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(TV).state == expected


@pytest.mark.parametrize(
    ("service", "data", "body"),
    [
        (SERVICE_MEDIA_PAUSE, {}, {"command": "pause"}),
        (SERVICE_MEDIA_PLAY, {}, {"command": "resume"}),
        (SERVICE_MEDIA_STOP, {}, {"command": "stop"}),
        (SERVICE_MEDIA_SEEK, {ATTR_MEDIA_SEEK_POSITION: 90.5}, {"command": "seek", "position_ms": 90500}),
        (
            SERVICE_PLAY_MEDIA,
            {ATTR_MEDIA_CONTENT_ID: MOVIE["id"], ATTR_MEDIA_CONTENT_TYPE: "movie"},
            {"command": "play", "item_id": MOVIE["id"]},
        ),
    ],
)
async def test_commands(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, service: str, data: dict, body: dict
) -> None:
    """Each action is a command to this TV alone."""
    await hass.services.async_call(MP_DOMAIN, service, {ATTR_ENTITY_ID: TV, **data}, blocking=True)
    sent = [call for call in server.mock_calls if str(call[1]).endswith("/devices/commands")]
    assert sent[-1][2] == {"devices": ["tv00000000000001"], **body}


async def test_play_media_refuses_odd_ids(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Only an item ID is sent on."""
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            MP_DOMAIN,
            SERVICE_PLAY_MEDIA,
            {ATTR_ENTITY_ID: TV, ATTR_MEDIA_CONTENT_ID: "../../admin", ATTR_MEDIA_CONTENT_TYPE: "movie"},
            blocking=True,
        )


async def test_command_not_reached(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A TV whose stream is closed is an error, not a silent success."""
    server.clear_requests()
    server.get(f"{API}/devices", json=devices(PLAYING))
    server.post(f"{API}/devices/commands", json={"reached": [], "not_reached": ["tv00000000000001"]})
    with pytest.raises(HomeAssistantError, match="not connected"):
        await hass.services.async_call(MP_DOMAIN, SERVICE_MEDIA_PAUSE, {ATTR_ENTITY_ID: TV}, blocking=True)


async def test_server_down_at_start(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """Setup is retried while the server does not answer."""
    aioclient_mock.get(f"{API}/devices", status=502)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Unloading removes the TVs."""
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED


async def test_new_tv_appears(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A TV set up after Home Assistant is added on the next poll."""
    listing = devices(PLAYING)
    listing["items"].append({"id": "tv00000000000002", "name": "Office TV", "online": True})
    server.clear_requests()
    server.get(f"{API}/devices", json=listing)
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("media_player.office_tv").state == STATE_IDLE


async def test_tv_renamed_and_removed(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """A renamed TV keeps its name current; one the server forgot becomes unavailable and can be deleted."""
    registry = dr.async_get(hass)
    (device,) = dr.async_entries_for_config_entry(registry, loaded.entry_id)
    assert (DOMAIN, f"{SERVER_ID}_tv00000000000001") in device.identifiers
    assert device.name == "Living room TV"
    assert not await async_remove_config_entry_device(hass, loaded, device)

    renamed = devices(PLAYING)
    renamed["items"][0].update(name="Den TV", app_version="1.1.0")
    server.clear_requests()
    server.get(f"{API}/devices", json=renamed)
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    device = registry.async_get(device.id)
    assert (device.name, device.sw_version) == ("Den TV", "1.1.0")

    server.clear_requests()
    server.get(f"{API}/devices", json={"items": []})
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(TV).state == STATE_UNAVAILABLE
    assert await async_remove_config_entry_device(hass, loaded, device)


async def test_malformed_tv_skipped(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """One bad device does not keep the others from showing; bad fields are left out."""
    listing = devices({**PLAYING, "position_ms": "x"})
    listing["items"].insert(0, {"name": "no id"})
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/devices", json=listing)
    aioclient_mock.get(f"{API}/items/{MOVIE['id']}", json={**MOVIE, "artwork": {"poster": "http://192.168.1.1/admin"}})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(TV)
    assert state.state == STATE_PLAYING
    assert ATTR_MEDIA_POSITION not in state.attributes
    assert "entity_picture" not in state.attributes


async def test_item_failure_not_kept(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """A title that could not be read is asked for again on the next poll."""
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/devices", json=devices(PLAYING))
    aioclient_mock.get(f"{API}/items/{MOVIE['id']}", status=503)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert ATTR_MEDIA_DURATION not in hass.states.get(TV).attributes

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/devices", json=devices(PLAYING))
    aioclient_mock.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(TV).attributes[ATTR_MEDIA_DURATION] == 169 * 60


async def test_poster_through_proxy(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """Home Assistant's image proxy gets the poster through the integration's bounded fetch."""
    server.get(f"{API}/images/img0000000000001?w=500", content=b"jpeg", headers={"Content-Type": "image/jpeg"})
    entity = hass.data["entity_components"]["media_player"].get_entity(TV)
    assert await entity.async_get_media_image() == (b"jpeg", "image/jpeg")
    assert await entity.async_get_media_image() == (b"jpeg", "image/jpeg")
    assert len([c for c in server.mock_calls if "/images/" in str(c[1])]) == 1


async def test_deleted_tv_comes_back(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A TV deleted while the server forgot it returns when the server lists it again."""
    registry = dr.async_get(hass)
    (device,) = dr.async_entries_for_config_entry(registry, loaded.entry_id)
    server.clear_requests()
    server.get(f"{API}/devices", json={"items": []})
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    registry.async_remove_device(device.id)
    await hass.async_block_till_done()
    assert hass.states.get(TV) is None

    server.clear_requests()
    server.get(f"{API}/devices", json=devices(PLAYING))
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(TV).state == STATE_PLAYING


async def test_remove_device_while_server_down(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """With the entry not loaded, a TV can still be deleted."""
    aioclient_mock.get(f"{API}/devices", status=502)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{SERVER_ID}_tv00000000000001")}
    )
    assert await async_remove_config_entry_device(hass, entry, device)


async def test_entity_id_renamed(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    """Renaming the entity ID re-adds the same entity, not a second one, and names still follow the server."""
    er.async_get(hass).async_update_entity(TV, new_entity_id="media_player.den")
    await hass.async_block_till_done()
    renamed = devices(PLAYING)
    renamed["items"][0]["name"] = "Den TV"
    server.clear_requests()
    server.get(f"{API}/devices", json=renamed)
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("media_player.den").attributes["friendly_name"] == "Den TV"
    entries = er.async_entries_for_config_entry(er.async_get(hass), loaded.entry_id)
    assert len([e for e in entries if e.domain == "media_player"]) == 1
    assert "already exists" not in caplog.text


async def test_token_sent_and_refusal_asks_again(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """Every request carries the token; a 401 makes Home Assistant ask for a new one."""
    assert all(c[3]["Authorization"] == f"Bearer {TOKEN}" for c in server.mock_calls)
    server.clear_requests()
    server.get(f"{API}/devices", status=401)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_entry_without_token_asks_for_one(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """An entry made before the server had sign-in starts by asking for a token."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERVER_ID, data={CONF_URL: URL})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert aioclient_mock.call_count == 0
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


RICH = {
    **PLAYING,
    "title": "The Long Night",
    "show_title": "Some Show",
    "artwork": {"poster": "/api/v1/images/img0000000000002"},
    "duration_ms": 3_600_500,
    "method": "direct",
    "video": {"width": 3840, "height": 2160, "codec": "hevc", "hdr": "dolby_vision"},
    "audio": {"codec": "eac3", "channels": 6},
    "subtitle": "en",
}


async def test_richer_now_playing(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """A newer server's playing card: its show, length and poster win over the title's, and how it plays."""
    listing = devices(RICH)
    listing["items"][0]["profile"] = "mom"
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/devices", json=listing)
    aioclient_mock.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    attributes = hass.states.get(TV).attributes
    assert attributes[ATTR_MEDIA_TITLE] == "The Long Night"
    assert attributes["media_series_title"] == "Some Show"
    assert attributes[ATTR_MEDIA_DURATION] == 3600
    assert attributes["profile"] == "mom"
    assert attributes["playback_method"] == "direct"
    assert attributes["video_resolution"] == "3840x2160"
    assert attributes["hdr"] == "dolby_vision"
    assert attributes["audio_channels"] == 6
    assert attributes["subtitle_language"] == "en"
    entity = hass.data["entity_components"]["media_player"].get_entity(TV)
    assert entity.media_image_url == f"{API}/images/img0000000000002?w=500"


async def setup_in_area(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker, area_id: str | None
) -> None:
    listing = devices()
    if area_id:
        listing["items"][0]["area_id"] = area_id
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/devices", json=listing)
    if entry.state is ConfigEntryState.LOADED:
        await entry.runtime_data.async_refresh()
    else:
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def tv_device(hass: HomeAssistant, entry: MockConfigEntry) -> dr.DeviceEntry:
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return device


async def test_area_from_server(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """The server's room puts a TV with no area in that area; an area set in Home Assistant stays."""
    living = ar.async_get(hass).async_create("Living room")
    office = ar.async_get(hass).async_create("Office")
    await setup_in_area(hass, entry, aioclient_mock, living.id)
    assert tv_device(hass, entry).area_id == living.id

    # Set in Home Assistant: the server's change of room does not override it.
    dr.async_get(hass).async_update_device(tv_device(hass, entry).id, area_id=office.id)
    await setup_in_area(hass, entry, aioclient_mock, "kitchen")
    await setup_in_area(hass, entry, aioclient_mock, living.id)
    assert tv_device(hass, entry).area_id == office.id

    # Cleared in Home Assistant: it stays cleared until the server's room changes.
    dr.async_get(hass).async_update_device(tv_device(hass, entry).id, area_id=None)
    await setup_in_area(hass, entry, aioclient_mock, living.id)
    assert tv_device(hass, entry).area_id is None
    await setup_in_area(hass, entry, aioclient_mock, office.id)
    assert tv_device(hass, entry).area_id == office.id


async def test_area_unknown_to_home_assistant(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """A room Home Assistant does not have is not made."""
    await setup_in_area(hass, entry, aioclient_mock, "attic")
    assert tv_device(hass, entry).area_id is None
    assert ar.async_get(hass).async_get_area("attic") is None
