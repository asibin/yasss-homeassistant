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


BOARDS = {"items": [{"id": "sdzdw6htccu6pup6", "name": "Home", "position": 0}]}
TILE = {"key": "office", "type": "stat", "col": 0, "row": 0, "width": 2, "height": 1, "data": {}, "updated_at": "x"}


def pushed(server: AiohttpClientMocker) -> list[tuple[str, dict]]:
    return [(str(call[1]), call[2]) for call in server.mock_calls if call[0] == "PUT"]


async def test_update_tile_by_name(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A dashboard named as the admin page shows it; a template's number arrives as a number."""
    server.get(f"{API}/dashboards", json=BOARDS)
    server.put(f"{API}/dashboards/sdzdw6htccu6pup6/tiles/office/data", json=TILE)
    await hass.services.async_call(
        DOMAIN,
        "update_tile",
        {"dashboard": "home", "tile": "office", "value": "21.5", "unit": "°C", "label": "Office"},
        blocking=True,
    )
    assert pushed(server) == [
        (f"{API}/dashboards/sdzdw6htccu6pup6/tiles/office/data", {"value": 21.5, "unit": "°C", "label": "Office"})
    ]


async def test_update_tile_by_id_and_list(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """Another profile's dashboard by its ID; a list's entries and a word as they are."""
    server.get(f"{API}/dashboards", json=BOARDS)
    server.put(f"{API}/dashboards/kidsboard000001/tiles/news/data", json=TILE)
    await hass.services.async_call(
        DOMAIN,
        "update_tile",
        {
            "dashboard": "kidsboard000001",
            "tile": "news",
            "entries": [{"title": "Rain tomorrow", "line": "From noon"}, {"title": "Bins"}],
        },
        blocking=True,
    )
    assert pushed(server) == [
        (
            f"{API}/dashboards/kidsboard000001/tiles/news/data",
            {"entries": [{"title": "Rain tomorrow", "line": "From noon"}, {"title": "Bins"}]},
        )
    ]


async def test_update_tile_errors(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """No such dashboard by name; the server's refusal reaches the trace."""
    server.get(f"{API}/dashboards", json=BOARDS)
    server.put(
        f"{API}/dashboards/sdzdw6htccu6pup6/tiles/clock/data",
        status=422,
        json={"title": "Validation failed", "detail": "a clock tile is not fed by push"},
    )
    with pytest.raises(HomeAssistantError, match="no dashboard named or with the ID Garden shed"):
        await hass.services.async_call(
            DOMAIN, "update_tile", {"dashboard": "Garden shed", "tile": "x", "value": 1}, blocking=True
        )
    with pytest.raises(HomeAssistantError, match="not fed by push"):
        await hass.services.async_call(
            DOMAIN, "update_tile", {"dashboard": "Home", "tile": "clock", "value": 1}, blocking=True
        )


@pytest.mark.parametrize(
    "data",
    [
        {"dashboard": "Home", "tile": "office"},
        {"dashboard": "Home", "tile": "Office Temp", "value": 1},
        {"dashboard": "Home", "tile": "office", "value": 10**400},
        {"dashboard": "Home", "tile": "office\n", "value": 1},
        {"dashboard": "Home", "tile": "office", "value": "x" * 41},
        {"dashboard": "Home", "tile": "office", "unit": "é" * 21, "value": 1},
        {"dashboard": "Home", "tile": "office", "lines": ["1", "2", "3", "4", "5", "6", "7"]},
        {"dashboard": "Home", "tile": "office", "entries": [{"line": "no title"}]},
        {"dashboard": "Home", "tile": "office", "entries": [{"title": "a", "url": "http://x"}]},
    ],
)
async def test_update_tile_validation(hass: HomeAssistant, loaded: MockConfigEntry, data: dict) -> None:
    """Fields are checked before anything is sent."""
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "update_tile", data, blocking=True)


@pytest.mark.parametrize(
    ("given", "sent"),
    [
        ("21", 21),
        ("21.5", 21.5),
        ("-0.5", -0.5),
        ("007", "007"),
        ("1_000", "1_000"),
        ("nan", "nan"),
        (True, "on"),
        ("Open", "Open"),
    ],
)
async def test_update_tile_values(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker, given, sent
) -> None:
    """Plain numbers go as numbers; anything else as the word it is."""
    server.get(f"{API}/dashboards", json=BOARDS)
    server.put(f"{API}/dashboards/sdzdw6htccu6pup6/tiles/office/data", json=TILE)
    await hass.services.async_call(
        DOMAIN, "update_tile", {"dashboard": "Home", "tile": "office", "value": given}, blocking=True
    )
    body = pushed(server)[0][1]
    assert body == {"value": sent} and type(body["value"]) is type(sent)


async def test_update_tile_one_word_not_found(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """A one-word name no dashboard has is tried as an ID; its 404 says so plainly."""
    server.get(f"{API}/dashboards", json=BOARDS)
    server.put(f"{API}/dashboards/Kitchen/tiles/x/data", status=404, json={"title": "Not found"})
    with pytest.raises(HomeAssistantError, match="no dashboard named or with the ID Kitchen"):
        await hass.services.async_call(
            DOMAIN, "update_tile", {"dashboard": "Kitchen", "tile": "x", "value": 1}, blocking=True
        )


async def test_update_tile_names(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """The exact name first; two by the same name ask for the ID."""
    server.get(
        f"{API}/dashboards",
        json={
            "items": [
                {"id": "a1", "name": "home"},
                {"id": "b2", "name": "Home"},
                {"id": "c3", "name": "Den"},
                {"id": "d4", "name": "Den"},
            ]
        },
    )
    server.put(f"{API}/dashboards/b2/tiles/x/data", json=TILE)
    await hass.services.async_call(DOMAIN, "update_tile", {"dashboard": "Home", "tile": "x", "value": 1}, blocking=True)
    assert pushed(server)[0][0].endswith("/dashboards/b2/tiles/x/data")
    with pytest.raises(HomeAssistantError, match="mediaserver: several dashboards are named Den"):
        await hass.services.async_call(
            DOMAIN, "update_tile", {"dashboard": "Den", "tile": "x", "value": 1}, blocking=True
        )


async def test_update_tile_reauth(hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker) -> None:
    """A refused token asks for a new one."""
    server.get(f"{API}/dashboards", status=401)
    with pytest.raises(HomeAssistantError, match="refused the token"):
        await hass.services.async_call(
            DOMAIN, "update_tile", {"dashboard": "Home", "tile": "x", "value": 1}, blocking=True
        )
    assert any(flow["context"]["source"] == "reauth" for flow in hass.config_entries.flow.async_progress())


async def test_update_tile_entries_and_lines(
    hass: HomeAssistant, loaded: MockConfigEntry, server: AiohttpClientMocker
) -> None:
    """A missing line is left out; one line alone is a list of one."""
    server.get(f"{API}/dashboards", json=BOARDS)
    server.put(f"{API}/dashboards/sdzdw6htccu6pup6/tiles/x/data", json=TILE)
    await hass.services.async_call(
        DOMAIN,
        "update_tile",
        {"dashboard": "Home", "tile": "x", "entries": [{"title": "Bins", "line": None}], "lines": "Only one"},
        blocking=True,
    )
    assert pushed(server)[0][1] == {"entries": [{"title": "Bins"}], "lines": ["Only one"]}


URL2 = "http://192.0.2.11:8080"
API2 = f"{URL2}/api/v1"


@pytest.fixture
async def two(hass: HomeAssistant, server: AiohttpClientMocker) -> tuple[MockConfigEntry, MockConfigEntry]:
    """A second server beside the first, each with its own dashboards."""
    from homeassistant.const import CONF_TOKEN, CONF_URL

    from .conftest import INFO, SIGNED_IN, TOKEN

    server.get(f"{API2}/info", json={**INFO, "server_id": "srv0000000000002", "name": "cabin"})
    server.get(f"{API2}/auth/session", json=SIGNED_IN)
    server.get(f"{API2}/devices", json={"items": []})
    first = MockConfigEntry(
        domain=DOMAIN,
        title="mediaserver",
        unique_id="srv0000000000001",
        data={CONF_URL: "http://192.0.2.10:8080", CONF_TOKEN: TOKEN},
    )
    second = MockConfigEntry(
        domain=DOMAIN, title="cabin", unique_id="srv0000000000002", data={CONF_URL: URL2, CONF_TOKEN: TOKEN}
    )
    for e in (first, second):
        e.add_to_hass(hass)
        await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return first, second


async def test_update_tile_several_servers(hass: HomeAssistant, two, server: AiohttpClientMocker) -> None:
    """A dashboard on one server only: that one is fed, the other passed over; on neither, an error."""
    server.get(f"{API}/dashboards", json=BOARDS)
    server.get(f"{API2}/dashboards", json={"items": [{"id": "c3", "name": "Den"}, {"id": "d4", "name": "Den"}]})
    server.put(f"{API}/dashboards/sdzdw6htccu6pup6/tiles/x/data", json=TILE)
    # A one-word name is tried as an ID where no dashboard has it; the server says 404.
    server.put(f"{API2}/dashboards/Home/tiles/x/data", status=404, json={"title": "Not found"})
    await hass.services.async_call(DOMAIN, "update_tile", {"dashboard": "Home", "tile": "x", "value": 1}, blocking=True)
    assert next(u for u, _ in pushed(server)) == f"{API}/dashboards/sdzdw6htccu6pup6/tiles/x/data"
    with pytest.raises(HomeAssistantError, match="no dashboard named or with the ID Garden shed"):
        await hass.services.async_call(
            DOMAIN, "update_tile", {"dashboard": "Garden shed", "tile": "x", "value": 1}, blocking=True
        )
    # Duplicate names on one server are its error alone.
    server.put(f"{API}/dashboards/Den/tiles/x/data", status=404, json={"title": "Not found"})
    with pytest.raises(HomeAssistantError, match=r"^cabin: several dashboards are named Den"):
        await hass.services.async_call(
            DOMAIN, "update_tile", {"dashboard": "Den", "tile": "x", "value": 1}, blocking=True
        )


async def test_update_tile_one_server(hass: HomeAssistant, two, server: AiohttpClientMocker) -> None:
    """config_entry_id names the one server to feed."""
    server.get(f"{API2}/dashboards", json={"items": [{"id": "e5", "name": "Home"}]})
    server.put(f"{API2}/dashboards/e5/tiles/x/data", json=TILE)
    await hass.services.async_call(
        DOMAIN,
        "update_tile",
        {"config_entry_id": two[1].entry_id, "dashboard": "Home", "tile": "x", "value": 1},
        blocking=True,
    )
    assert [u for u, _ in pushed(server)] == [f"{API2}/dashboards/e5/tiles/x/data"]
