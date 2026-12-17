"""What a command does shows at once, and the TV is read again soon after."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.media_player import (
    ATTR_MEDIA_POSITION,
    ATTR_MEDIA_POSITION_UPDATED_AT,
    ATTR_MEDIA_SEEK_POSITION,
    DOMAIN as MP_DOMAIN,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_MEDIA_PAUSE,
    SERVICE_MEDIA_PLAY,
    SERVICE_MEDIA_SEEK,
    SERVICE_MEDIA_STOP,
    STATE_IDLE,
    STATE_PAUSED,
    STATE_PLAYING,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.yasss.coordinator import position_now, settled

from .conftest import API, MOVIE, PLAYING, devices

TV = "media_player.living_room_tv"
START = "2026-01-01T12:09:00+00:00"


@pytest.fixture(autouse=True)
def frozen(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """The clock stands at START unless a test moves it."""
    freezer.move_to(START)
    return freezer


def reports(server: AiohttpClientMocker, playing: dict | None) -> None:
    """From now on the server says the TV plays this (None: nothing)."""
    server.clear_requests()
    server.get(f"{API}/devices", json=devices(playing))
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    server.post(f"{API}/devices/commands", json={"reached": ["tv00000000000001"], "not_reached": []})


def device_reads(server: AiohttpClientMocker) -> int:
    return sum(1 for call in server.mock_calls if str(call[1]).endswith("/devices"))


async def poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def call(hass: HomeAssistant, service: str, **data: object) -> None:
    await hass.services.async_call(MP_DOMAIN, service, {ATTR_ENTITY_ID: TV, **data}, blocking=True)


async def test_pause_shows_at_once_and_outlasts_a_stale_poll(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, frozen: FrozenDateTimeFactory
) -> None:
    """Paused at once, where it was; a poll still carrying the TV's older report does not undo it."""
    playing = {**PLAYING, "at": START}
    reports(server, playing)
    await poll(hass, loaded)
    frozen.tick(timedelta(seconds=2))

    await call(hass, SERVICE_MEDIA_PAUSE)
    state = hass.states.get(TV)
    assert state.state == STATE_PAUSED
    assert state.attributes[ATTR_MEDIA_POSITION] == 602

    # The TV has not reported yet: the server still says it plays.
    await poll(hass, loaded)
    assert hass.states.get(TV).state == STATE_PAUSED

    # It reports the pause; then someone resumes on the TV itself, which shows.
    reports(server, {**playing, "paused": True, "position_ms": 602000, "at": dt_util.utcnow().isoformat()})
    await poll(hass, loaded)
    assert hass.states.get(TV).state == STATE_PAUSED
    reports(server, {**playing, "position_ms": 602000, "at": dt_util.utcnow().isoformat()})
    await poll(hass, loaded)
    assert hass.states.get(TV).state == STATE_PLAYING


async def test_resume_shows_at_once(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """Playing at once, from where it was paused."""
    reports(server, {**PLAYING, "paused": True, "at": START})
    await poll(hass, loaded)
    assert hass.states.get(TV).state == STATE_PAUSED

    await call(hass, SERVICE_MEDIA_PLAY)
    state = hass.states.get(TV)
    assert state.state == STATE_PLAYING
    assert state.attributes[ATTR_MEDIA_POSITION] == 600
    assert state.attributes[ATTR_MEDIA_POSITION_UPDATED_AT] == dt_util.utcnow()


async def test_seek_shows_at_once_and_a_second_one_adds_up(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """The new place shows at once, so a second skip right after starts from it."""
    reports(server, {**PLAYING, "at": START})
    await poll(hass, loaded)

    await call(hass, SERVICE_MEDIA_SEEK, **{ATTR_MEDIA_SEEK_POSITION: 610})
    assert hass.states.get(TV).attributes[ATTR_MEDIA_POSITION] == 610
    await poll(hass, loaded)
    position = hass.states.get(TV).attributes[ATTR_MEDIA_POSITION]
    assert position == 610

    await call(hass, SERVICE_MEDIA_SEEK, **{ATTR_MEDIA_SEEK_POSITION: position + 10})
    assert hass.states.get(TV).attributes[ATTR_MEDIA_POSITION] == 620


async def test_stop_shows_idle_at_once(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """Idle at once; the TV's report of the stop then agrees."""
    reports(server, {**PLAYING, "at": START})
    await poll(hass, loaded)

    await call(hass, SERVICE_MEDIA_STOP)
    assert hass.states.get(TV).state == STATE_IDLE
    await poll(hass, loaded)
    assert hass.states.get(TV).state == STATE_IDLE
    reports(server, None)
    await poll(hass, loaded)
    assert hass.states.get(TV).state == STATE_IDLE


async def test_new_title_after_stop_shows(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """Stopped, then another title started on the TV: it shows at once, not the stop."""
    reports(server, {**PLAYING, "at": START})
    await poll(hass, loaded)
    await call(hass, SERVICE_MEDIA_STOP)
    assert hass.states.get(TV).state == STATE_IDLE

    other = {**PLAYING, "item_id": "item000000000002", "title": "Arrival", "at": START}
    server.clear_requests()
    server.get(f"{API}/devices", json=devices(other))
    server.get(f"{API}/items/item000000000002", json={**MOVIE, "id": "item000000000002", "title": "Arrival"})
    await poll(hass, loaded)
    state = hass.states.get(TV)
    assert state.state == STATE_PLAYING
    assert state.attributes["media_title"] == "Arrival"


async def test_expectation_lapses(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, frozen: FrozenDateTimeFactory
) -> None:
    """A command the TV never carries out stops showing after a few seconds."""
    reports(server, {**PLAYING, "at": START})
    await poll(hass, loaded)
    await call(hass, SERVICE_MEDIA_PAUSE)
    assert hass.states.get(TV).state == STATE_PAUSED

    frozen.tick(timedelta(seconds=7))
    reports(server, {**PLAYING, "position_ms": 607000, "at": dt_util.utcnow().isoformat()})
    await poll(hass, loaded)
    assert hass.states.get(TV).state == STATE_PLAYING


async def test_another_title_ends_the_expectation(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """Something else started on the TV: its report shows, not the pause asked for before."""
    reports(server, {**PLAYING, "at": START})
    await poll(hass, loaded)
    await call(hass, SERVICE_MEDIA_PAUSE)

    other = {**PLAYING, "item_id": "item000000000002", "title": "Arrival", "at": START}
    server.clear_requests()
    server.get(f"{API}/devices", json=devices(other))
    server.get(f"{API}/items/{MOVIE['id']}", json=MOVIE)
    server.get(f"{API}/items/item000000000002", json={**MOVIE, "id": "item000000000002", "title": "Arrival"})
    await poll(hass, loaded)
    state = hass.states.get(TV)
    assert state.state == STATE_PLAYING
    assert state.attributes["media_title"] == "Arrival"


async def test_tv_read_again_soon_after_a_command(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, frozen: FrozenDateTimeFactory
) -> None:
    """A second after a command the TVs are read again, without waiting for the next poll."""
    reports(server, {**PLAYING, "at": START})
    await call(hass, SERVICE_MEDIA_PAUSE)
    assert device_reads(server) == 0

    frozen.tick(timedelta(seconds=1.1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert device_reads(server) == 1


async def test_quick_commands_read_once(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, frozen: FrozenDateTimeFactory
) -> None:
    """Commands in a quick row lead to one read, a second after the last."""

    async def later(seconds: float) -> None:
        # async_fire_time_changed runs half a second ahead (the coordinators' jitter).
        frozen.tick(timedelta(seconds=seconds))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    reports(server, {**PLAYING, "at": START})
    await call(hass, SERVICE_MEDIA_SEEK, **{ATTR_MEDIA_SEEK_POSITION: 610})
    await later(0.3)
    await call(hass, SERVICE_MEDIA_SEEK, **{ATTR_MEDIA_SEEK_POSITION: 620})
    # Past when the first command's read was due: it was put off by the second.
    await later(0.3)
    assert device_reads(server) == 0
    await later(0.3)
    assert device_reads(server) == 1


async def test_key_reads_again_without_guessing(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, frozen: FrozenDateTimeFactory
) -> None:
    """A key's effect is the TV's to say: nothing is shown before it, but it is read soon."""
    reports(server, {**PLAYING, "at": START})
    await hass.services.async_call("yasss", "press_key", {ATTR_ENTITY_ID: TV, "key": "rewind"}, blocking=True)
    assert hass.states.get(TV).attributes[ATTR_MEDIA_POSITION] == 600

    frozen.tick(timedelta(seconds=1.1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert device_reads(server) == 1


def test_position_now() -> None:
    """Moved on while playing, held while paused, as reported when the time is unreadable."""
    now = dt_util.parse_datetime("2026-01-01T12:00:10+00:00")
    assert position_now({"position_ms": 1000, "paused": False, "at": "2026-01-01T12:00:00Z"}, now) == 11000
    assert position_now({"position_ms": 1000, "paused": True, "at": "2026-01-01T12:00:00Z"}, now) == 1000
    assert position_now({"position_ms": 1000, "paused": False, "at": None}, now) == 1000
    assert position_now({"position_ms": None, "paused": False, "at": "2026-01-01T12:00:00Z"}, now) is None


def test_settled() -> None:
    """A report agrees when it plays the same title, the same way, near the expected place."""
    now = dt_util.parse_datetime("2026-01-01T12:00:00+00:00")
    expected = {"item_id": "a", "paused": True, "position_ms": 10000, "at": "2026-01-01T12:00:00Z"}
    assert settled({**expected, "position_ms": 12000}, expected, "a", now)
    assert not settled({**expected, "position_ms": 20000}, expected, "a", now)
    assert not settled({**expected, "paused": False}, expected, "a", now)
    assert settled({**expected, "item_id": "b"}, expected, "a", now)
    assert settled(None, expected, "a", now)
    # A stop: settled once nothing plays, or once something else does.
    assert settled(None, None, "a", now)
    assert not settled(expected, None, "a", now)
    assert settled({**expected, "item_id": "b"}, None, "a", now)
