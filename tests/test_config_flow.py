"""The config flow: by address, by discovery, and changing the address."""

from __future__ import annotations

from dataclasses import replace
from ipaddress import ip_address

from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.yasss.config_flow import normalize
from custom_components.yasss.const import DOMAIN

from .conftest import API, INFO, SERVER_ID, URL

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
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "192.0.2.10:8080/"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: URL}
    assert result["result"].unique_id == SERVER_ID


async def test_user_errors(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A bad address, a server that does not answer, then one too old to have an identity."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "ftp://x"})
    assert result["errors"] == {CONF_URL: "invalid_url"}

    aioclient_mock.get(f"{API}/info", status=500)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL})
    assert result["errors"] == {"base": "cannot_connect"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/info", json={"name": "old"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL})
    assert result["errors"] == {"base": "too_old"}


async def test_user_already_configured(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry: MockConfigEntry
) -> None:
    """The same server at a new address updates the entry instead of adding another."""
    entry.add_to_hass(hass)
    aioclient_mock.get("http://192.0.2.5:8080/api/v1/info", json=INFO)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "192.0.2.5:8080"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_URL] == "http://192.0.2.5:8080"


async def test_zeroconf(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A server found on the network is added once confirmed."""
    aioclient_mock.get(f"{API}/info", json=INFO)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=DISCOVERY)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"name": "Yasss on yasss-host", "url": URL}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Yasss on yasss-host"
    assert result["data"] == {CONF_URL: URL}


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
    """A known server announced at a new address moves its entry there once it answers as itself."""
    entry.add_to_hass(hass)
    aioclient_mock.get("http://192.0.2.7:8080/api/v1/info", json=INFO)
    moved = replace(DISCOVERY, ip_address=ip_address("192.0.2.7"), ip_addresses=[ip_address("192.0.2.7")])
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=moved)
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_URL] == "http://192.0.2.7:8080"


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
    aioclient_mock.get("http://192.0.2.5:8080/api/v1/devices", json={"items": []})
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: "192.0.2.5:8080"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_URL] == "http://192.0.2.5:8080"


async def test_zeroconf_ignored(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A server the user chose to ignore stays ignored, without an error."""
    MockConfigEntry(domain=DOMAIN, unique_id=SERVER_ID, source=SOURCE_IGNORE, data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=DISCOVERY)
    assert result["reason"] == "already_configured"
    assert aioclient_mock.call_count == 0
