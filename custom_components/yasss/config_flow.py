"""Set up a Yasss server: found on the network, or by its address."""

from __future__ import annotations

from collections.abc import Mapping
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import voluptuous as vol

from .api import YasssAuthError, YasssClient, YasssError, valid_id
from .const import DOMAIN

# A token is typed or pasted, never shown back.
TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def normalize(url: str) -> str | None:
    """An http(s) address with a host and no path, query or credentials; None when it is not one."""
    url = url.strip()
    if "://" not in url:
        url = f"http://{url}"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        return None
    if parts.path.rstrip("/") not in ("", "/api/v1") or parts.query or parts.fragment:
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def follows_announcements(url: str) -> bool:
    """Whether a stored address may move to where the server announces itself: plain http to an IP."""
    parts = urlsplit(url)
    try:
        ip_address((parts.hostname or "").strip("[]"))
    except ValueError:
        return False
    return parts.scheme == "http"


class YasssConfigFlow(ConfigFlow, domain=DOMAIN):
    """Find the server, check it answers, keep its address."""

    VERSION = 1

    def __init__(self) -> None:
        """Nothing found yet."""
        self._url: str | None = None
        self._name: str | None = None
        self._moving: ConfigEntry | None = None

    async def _info(self, url: str) -> dict[str, Any]:
        return await YasssClient(async_get_clientsession(self.hass), url).info()

    async def _token_error(self, url: str, token: str) -> str | None:
        """None when the server takes the token; otherwise the form's error."""
        token = token.strip()
        if not token:
            return "invalid_auth"
        try:
            ok = await YasssClient(async_get_clientsession(self.hass), url, token).signed_in()
        except YasssAuthError:
            return "invalid_auth"
        except YasssError:
            return "cannot_connect"
        return None if ok else "invalid_auth"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the address and a token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = normalize(user_input[CONF_URL])
            if url is None:
                errors[CONF_URL] = "invalid_url"
            else:
                try:
                    info = await self._info(url)
                except YasssError:
                    errors["base"] = "cannot_connect"
                else:
                    if not info.get("server_id"):
                        errors["base"] = "too_old"
                    elif error := await self._token_error(url, user_input[CONF_TOKEN]):
                        errors[CONF_TOKEN if error == "invalid_auth" else "base"] = error
                    else:
                        await self.async_set_unique_id(info["server_id"])
                        token = user_input[CONF_TOKEN].strip()
                        self._abort_if_unique_id_configured(updates={CONF_URL: url, CONF_TOKEN: token})
                        return self.async_create_entry(
                            title=info.get("name") or "Yasss", data={CONF_URL: url, CONF_TOKEN: token}
                        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_URL): str, vol.Required(CONF_TOKEN): TOKEN_SELECTOR}),
                {CONF_URL: (user_input or {}).get(CONF_URL, "")},
            ),
            errors=errors,
        )

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """A server announced itself on the network."""
        server_id = valid_id(discovery_info.properties.get("id"))
        if not server_id:
            return self.async_abort(reason="too_old")
        await self.async_set_unique_id(server_id)
        host = discovery_info.host
        if ":" in host:
            host = f"[{host}]"
        url = f"http://{host}:{discovery_info.port}"
        known = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, server_id)
        if known is not None:
            stored = known.data.get(CONF_URL)
            # Ignored (no address), set up by name or over https, or unchanged:
            # an announcement never replaces any of those.
            if not stored or not follows_announcements(stored) or stored == url:
                return self.async_abort(reason="already_configured")
        # Anyone on the network can announce any ID: the address must answer as
        # that server before it is kept.
        try:
            info = await self._info(url)
        except YasssError:
            return self.async_abort(reason="cannot_connect")
        if info.get("server_id") != server_id:
            return self.async_abort(reason="cannot_connect")
        self._url = url
        if known is not None:
            # Anyone can answer /info with the server's public ID; the token goes to
            # an announced address only once the owner confirms the move (AUTH-14).
            self._moving = known
            self.context["title_placeholders"] = {"name": known.title}
            return await self.async_step_moved_confirm()
        self._name = discovery_info.name.removesuffix(f".{discovery_info.type}") or info.get("name") or "Yasss"
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_zeroconf_confirm()

    async def async_step_moved_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The server was announced at a new address: move there once the owner says so."""
        entry, url = self._moving, self._url
        if entry is None or url is None:
            return self.async_abort(reason="cannot_connect")
        errors: dict[str, str] = {}
        if user_input is not None:
            token = entry.data.get(CONF_TOKEN, "")
            if error := await self._token_error(url, token):
                errors["base"] = "moved_refused" if error == "invalid_auth" else error
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_URL: url}, reason="moved")
        return self.async_show_form(
            step_id="moved_confirm",
            description_placeholders={"name": entry.title, "old": entry.data.get(CONF_URL, ""), "url": url},
            errors=errors,
        )

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a token before adding the server found."""
        if self._url is None or self._name is None:
            return self.async_abort(reason="cannot_connect")
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := await self._token_error(self._url, user_input[CONF_TOKEN]):
                errors[CONF_TOKEN if error == "invalid_auth" else "base"] = error
            else:
                return self.async_create_entry(
                    title=self._name, data={CONF_URL: self._url, CONF_TOKEN: user_input[CONF_TOKEN].strip()}
                )
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): TOKEN_SELECTOR}),
            description_placeholders={"name": self._name, "url": self._url},
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The server refused the token: ask for a new one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A new token for the same server."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            if error := await self._token_error(entry.data[CONF_URL], user_input[CONF_TOKEN]):
                errors[CONF_TOKEN if error == "invalid_auth" else "base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: user_input[CONF_TOKEN].strip()}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): TOKEN_SELECTOR}),
            description_placeholders={"name": entry.title, "url": entry.data[CONF_URL]},
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the address of a server already set up, and its token if given."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            url = normalize(user_input[CONF_URL])
            token = (user_input.get(CONF_TOKEN) or "").strip() or entry.data.get(CONF_TOKEN, "")
            if url is None:
                errors[CONF_URL] = "invalid_url"
            else:
                try:
                    info = await self._info(url)
                except YasssError:
                    errors["base"] = "cannot_connect"
                else:
                    if not info.get("server_id"):
                        return self.async_abort(reason="too_old")
                    await self.async_set_unique_id(info["server_id"])
                    self._abort_if_unique_id_mismatch(reason="wrong_server")
                    if error := await self._token_error(url, token):
                        errors[CONF_TOKEN if error == "invalid_auth" else "base"] = error
                    else:
                        return self.async_update_reload_and_abort(
                            entry, data_updates={CONF_URL: url, CONF_TOKEN: token}
                        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_URL): str, vol.Optional(CONF_TOKEN): TOKEN_SELECTOR}),
                {CONF_URL: (user_input or entry.data).get(CONF_URL, "")},
            ),
            errors=errors,
        )
