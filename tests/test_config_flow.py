"""The config flow: by address, by discovery, and changing the address."""

from __future__ import annotations

from dataclasses import replace
from ipaddress import ip_address

from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.yasss.config_flow import normalize
from custom_components.yasss.const import DOMAIN

from .conftest import API, INFO, SERVER_ID, SIGNED_IN, TOKEN, URL

DISCOVERY = ZeroconfServiceInfo(
    ip_address=ip_address("192.0.2.10"),
    ip_addresses=[ip_address("192.0.2.10")],
    hostname="yasss-host.local.",
    name="Yasss on yasss-host._mediaserver._tcp.local.",
    port=8080,
    type="_mediaserver._tcp.local.",
    properties={"version": "1.0", "path": "/api/v1", "id": SERVER_ID},
)


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("192.0.2.10:8080", "http://192.0.2.10:8080"),
        ("http://192.0.2.10:8080/", "http://192.0.2.10:8080"),
        ("https://yasss.example.org", "https://yasss.example.org"),
        ("http://192.0.2.10:8080/api/v1", "http://192.0.2.10:8080"),
        ("http://[fe80::1]:8080", "http://[fe80::1]:8080"),
        ("ftp://192.0.2.10", None),
        ("http://user:pass@192.0.2.10", None),
        ("http://192.0.2.10/elsewhere", None),
        ("http://192.0.2.10:99999", None),
        ("http://", None),
    ],
)
def test_normalize(given: str, expected: str | None) -> None:
    """Only a plain http(s) address with a host is kept."""
    assert normalize(given) == expected


async def test_user_creates_entry(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """An address that answers is kept, under the server's identity."""
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/auth/session", json=SIGNED_IN)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: "192.0.2.10:8080/", CONF_TOKEN: f" {TOKEN} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: URL, CONF_TOKEN: TOKEN}
    # The token was checked with the server, in its header.
    checked = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/auth/session")]
    assert checked[0][3]["Authorization"] == f"Bearer {TOKEN}"
    assert result["result"].unique_id == SERVER_ID


async def test_user_errors(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A bad address, a server that does not answer, then one too old to have an identity."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "ftp://x", CONF_TOKEN: TOKEN})
    assert result["errors"] == {CONF_URL: "invalid_url"}

    aioclient_mock.get(f"{API}/info", status=500)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN})
    assert result["errors"] == {"base": "cannot_connect"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/info", json={"name": "old"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN})
    assert result["errors"] == {"base": "too_old"}

    # A token the server does not take, or refuses outright.
    for answer in ({"json": {**SIGNED_IN, "signed_in": False}}, {"status": 401}):
        aioclient_mock.clear_requests()
        aioclient_mock.get(f"{API}/info", json=INFO)
        aioclient_mock.get(f"{API}/auth/session", **answer)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL, CONF_TOKEN: "x"})
        assert result["errors"] == {CONF_TOKEN: "invalid_auth"}


async def test_user_already_configured(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry
) -> None:
    """The same server at a new address updates the entry instead of adding another."""
    entry.add_to_hass(hass)
    aioclient_mock.get("http://192.0.2.5:8080/api/v1/info", json=INFO)
    aioclient_mock.get("http://192.0.2.5:8080/api/v1/auth/session", json=SIGNED_IN)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: "192.0.2.5:8080", CONF_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_URL] == "http://192.0.2.5:8080"


async def test_zeroconf(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A server found on the network is added once confirmed."""
    aioclient_mock.get(f"{API}/info", json=INFO)
    aioclient_mock.get(f"{API}/auth/session", json={**SIGNED_IN, "signed_in": False})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=DISCOVERY)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"name": "Yasss on yasss-host", "url": URL}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "wrong"})
    assert result["errors"] == {CONF_TOKEN: "invalid_auth"}
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/auth/session", json=SIGNED_IN)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: TOKEN})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Yasss on yasss-host"
    assert result["data"] == {CONF_URL: URL, CONF_TOKEN: TOKEN}


async def test_zeroconf_aborts(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """No identity, another server answering at the address, or no answer."""
    old = replace(DISCOVERY, properties={"version": "0.9"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=old)
    assert result["reason"] == "too_old"

    aioclient_mock.get(f"{API}/info", json={**INFO, "server_id": "other00000000001"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=DISCOVERY)
    assert result["reason"] == "cannot_connect"


async def test_zeroconf_updates_address(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry
) -> None:
    """A known server announced at a new address moves there once the owner confirms; no token before that."""
    entry.add_to_hass(hass)
    new = "http://192.0.2.7:8080"
    aioclient_mock.get(f"{new}/api/v1/info", json=INFO)
    aioclient_mock.get(f"{new}/api/v1/auth/session", json=SIGNED_IN)
    moved = replace(DISCOVERY, ip_address=ip_address("192.0.2.7"), ip_addresses=[ip_address("192.0.2.7")])
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=moved)
    assert result["step_id"] == "moved_confirm"
    assert entry.data[CONF_URL] == URL
    assert all("Authorization" not in (c[3] or {}) for c in aioclient_mock.mock_calls)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["reason"] == "moved"
    assert entry.data[CONF_URL] == new


async def test_zeroconf_impostor_with_the_same_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry
) -> None:
    """A host copying the server's public /info gets no token unless the owner confirms, and keeps none if refused."""
    entry.add_to_hass(hass)
    fake = "http://192.0.2.66:8080"
    aioclient_mock.get(f"{fake}/api/v1/info", json=INFO)
    aioclient_mock.get(f"{fake}/api/v1/auth/session", json={**SIGNED_IN, "signed_in": False})
    impostor = replace(DISCOVERY, ip_address=ip_address("192.0.2.66"), ip_addresses=[ip_address("192.0.2.66")])
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=impostor)
    assert result["step_id"] == "moved_confirm"
    assert all("Authorization" not in (c[3] or {}) for c in aioclient_mock.mock_calls)
    assert entry.data[CONF_URL] == URL
    # Even confirmed, an address that does not take the token is not moved to.
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "moved_refused"}
    assert entry.data[CONF_URL] == URL


async def test_zeroconf_impostor(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry
) -> None:
    """Another host announcing the server's ID does not take its entry."""
    entry.add_to_hass(hass)
    aioclient_mock.get("http://192.0.2.66:8080/api/v1/info", json={**INFO, "server_id": "other00000000001"})
    impostor = replace(DISCOVERY, ip_address=ip_address("192.0.2.66"), ip_addresses=[ip_address("192.0.2.66")])
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=impostor)
    assert result["reason"] == "cannot_connect"
    assert entry.data[CONF_URL] == URL


@pytest.mark.parametrize("stored", ["https://yasss.example.org", "http://yasss.lan:8080"])
async def test_zeroconf_keeps_named_address(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, stored: str
) -> None:
    """An address set up by name or over https is never replaced by an announced IP, nor even checked."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERVER_ID, data={CONF_URL: stored})
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=DISCOVERY)
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_URL] == stored
    assert aioclient_mock.call_count == 0


async def test_reconfigure(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry) -> None:
    """A new address is kept only when the same server answers there."""
    entry.add_to_hass(hass)
    aioclient_mock.get("http://192.0.2.9:8080/api/v1/info", json={**INFO, "server_id": "other00000000001"})
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "192.0.2.9:8080"})
    assert result["reason"] == "wrong_server"
    assert entry.data[CONF_URL] == URL

    aioclient_mock.get("http://192.0.2.8:8080/api/v1/info", json={"name": "old"})
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "192.0.2.8:8080"})
    assert result["reason"] == "too_old"

    aioclient_mock.get("http://192.0.2.5:8080/api/v1/info", json=INFO)
    aioclient_mock.get("http://192.0.2.5:8080/api/v1/auth/session", json=SIGNED_IN)
    aioclient_mock.get("http://192.0.2.5:8080/api/v1/devices", json={"items": []})
    result = await entry.start_reconfigure_flow(hass)
    # The token is kept when left empty.
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "192.0.2.5:8080"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_URL: "http://192.0.2.5:8080", CONF_TOKEN: TOKEN}


async def test_zeroconf_ignored(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A server the user chose to ignore stays ignored, without an error."""
    MockConfigEntry(domain=DOMAIN, unique_id=SERVER_ID, source=SOURCE_IGNORE, data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=DISCOVERY)
    assert result["reason"] == "already_configured"
    assert aioclient_mock.call_count == 0


async def test_reauth(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry) -> None:
    """A refused token is replaced by a new one that the server takes."""
    entry.add_to_hass(hass)
    aioclient_mock.get(f"{API}/auth/session", json={**SIGNED_IN, "signed_in": False})
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "old"})
    assert result["errors"] == {CONF_TOKEN: "invalid_auth"}
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/auth/session", json=SIGNED_IN)
    aioclient_mock.get(f"{API}/devices", json={"items": []})
    new = "yasss_" + "n" * 43
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: new})
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_TOKEN] == new
    # The entry reloads in the background: let it finish, with its registry writes, before the test ends.
    await hass.async_block_till_done()
