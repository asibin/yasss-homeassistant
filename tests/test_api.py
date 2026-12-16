"""The client: a server's answers are checked before they are used."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.yasss.api import MAX_BODY, YasssClient, YasssError, parse_device, parse_item

from .conftest import API, URL


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api/v1/images/abc", f"{URL}/api/v1/images/abc"),
        ("/api/v1/images/abc?w=300", f"{URL}/api/v1/images/abc?w=300"),
        ("http://192.168.1.1/admin", None),
        ("//evil.example/api/v1/x", None),
        (".evil.example/x", None),
        ("/admin", None),
        ("/api/v1/../../admin", None),
        ("/api/v1/%2e%2e/admin", f"{URL}/api/v1/%2e%2e/admin"),
        ("/api/v1\\@evil.example", None),
        ("", None),
        (None, None),
    ],
)
async def test_picture_stays_on_server(hass: HomeAssistant, path: str | None, expected: str | None) -> None:
    """Home Assistant fetches posters itself, so only the server's own addresses are used."""
    assert YasssClient(async_get_clientsession(hass), URL).url(path) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        "tv",
        {"name": "no id"},
        {"id": 7},
        {"id": "../x"},
        {"id": "ünïcode"},
    ],
)
def test_device_without_id_is_skipped(raw: object) -> None:
    """A device the client cannot address is left out, not an error for the rest."""
    assert parse_device(raw) is None


def test_device_fields_are_typed() -> None:
    """Wrong types become absent instead of failing later."""
    device = parse_device(
        {
            "id": "tv1",
            "name": 5,
            "online": "yes",
            "playing": {"item_id": "i1", "position_ms": "x", "paused": 1, "title": ["x"], "at": None},
        }
    )
    assert device == {
        "id": "tv1",
        "name": None,
        "model": None,
        "app_version": None,
        "online": False,
        "area_id": None,
        "profile": None,
        "screenshot_at": None,
        "playing": {
            "item_id": "i1",
            "title": None,
            "show_title": None,
            "poster": None,
            "position_ms": None,
            "duration_ms": None,
            "paused": False,
            "at": None,
            "method": None,
            "preset": None,
            "video_width": None,
            "video_height": None,
            "video_codec": None,
            "hdr": None,
            "audio_codec": None,
            "audio_channels": None,
            "subtitle": None,
        },
    }
    assert parse_device({"id": "tv1", "playing": {"item_id": None}})["playing"] is None


def test_item_fields_are_typed() -> None:
    """A poster that is not a string, a runtime that is not a number."""
    assert parse_item({"artwork": "x", "runtime": "99", "season_number": True}) == {
        "type": None,
        "title": None,
        "show_title": None,
        "season_number": None,
        "episode_number": None,
        "runtime": None,
        "poster": None,
    }
    assert parse_item([1]) == {}


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        ({"text": "not json"}, "not JSON"),
        ({"json": [1, 2]}, "not an object"),
        ({"json": {"items": "x"}}, "no list"),
        ({"text": "x" * (MAX_BODY + 1)}, "too large"),
        ({"status": 302, "headers": {"Location": "http://elsewhere/"}}, "redirect"),
        ({"status": 500, "json": {"title": "Internal error"}}, "500 Internal error"),
        ({"text": "[" * 100000}, "not JSON"),
    ],
)
async def test_bad_answers(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, answer: dict, match: str) -> None:
    """Anything unexpected is a YasssError, which the coordinator turns into unavailable."""
    aioclient_mock.get(f"{API}/devices", **answer)
    with pytest.raises(YasssError, match=match):
        await YasssClient(async_get_clientsession(hass), URL).devices()


async def test_item_id_is_encoded(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """An ID is one path segment."""
    aioclient_mock.get(f"{API}/items/a%2Fb", json={"title": "x"})
    assert (await YasssClient(async_get_clientsession(hass), URL).item("a/b"))["title"] == "x"


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        ({"status": 302, "headers": {"Location": "http://192.168.1.1/admin"}}, "302"),
        ({"text": "<html>", "headers": {"Content-Type": "text/html"}}, "not a picture"),
        ({"text": "<svg/>", "headers": {"Content-Type": "image/svg+xml"}}, "not a picture"),
        ({"content": b"x" * (5 * 1024 * 1024 + 1), "headers": {"Content-Type": "image/jpeg"}}, "too large"),
    ],
)
async def test_picture_fetch_is_bounded(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, answer: dict, match: str
) -> None:
    """A poster is fetched without redirects, as a picture, and of bounded size."""
    aioclient_mock.get(f"{API}/images/p1", **answer)
    with pytest.raises(YasssError, match=match):
        await YasssClient(async_get_clientsession(hass), URL).image(f"{API}/images/p1")


async def test_picture_fetch(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A poster on the server; nothing elsewhere is fetched at all."""
    aioclient_mock.get(f"{API}/images/p1", content=b"jpeg", headers={"Content-Type": "image/jpeg"})
    client = YasssClient(async_get_clientsession(hass), URL)
    assert await client.image(f"{API}/images/p1") == (b"jpeg", "image/jpeg")
    for elsewhere in ("http://192.168.1.1/api/v1/images/p1", f"{URL}/admin"):
        with pytest.raises(YasssError, match="not on the server"):
            await client.image(elsewhere)
    assert aioclient_mock.call_count == 1


def test_newer_device_fields_are_typed() -> None:
    """A newer server's fields: kept when well formed, absent otherwise."""
    device = parse_device(
        {
            "id": "tv1",
            "area_id": "living_room",
            "profile": "mom",
            "screenshot_at": "2026-12-16T10:00:00Z",
            "playing": {"item_id": "i1", "duration_ms": 0, "video": {"width": "4k"}, "audio": [], "artwork": "x"},
        }
    )
    assert (device["area_id"], device["profile"], device["screenshot_at"]) == (
        "living_room",
        "mom",
        "2026-12-16T10:00:00Z",
    )
    assert device["playing"]["duration_ms"] is None
    assert device["playing"]["video_width"] is None
    assert device["playing"]["poster"] is None
    odd = parse_device({"id": "tv1", "area_id": "x" * 101, "profile": "../owner", "screenshot_at": 5})
    assert (odd["area_id"], odd["profile"], odd["screenshot_at"]) == (None, None, None)


async def test_queue_names_the_profile(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Titles are added as the profile, in its X-Profile header."""
    aioclient_mock.post(f"{API}/queue/items", json={"items": [], "total_runtime": 0, "added": []})
    await YasssClient(async_get_clientsession(hass), URL, "t").add_to_queue("mom", ["i1"], "next")
    ((_, _, body, headers),) = aioclient_mock.mock_calls
    assert body == {"item_ids": ["i1"], "at": "next"}
    assert headers["X-Profile"] == "mom"
    assert headers["Authorization"] == "Bearer t"
