"""A small client for the Yasss server's API.

The server is trusted only as far as the home network is: every answer is
checked for its shape, its size is bounded, redirects are refused, and an
address it gives (a poster) is used only when it stays on the server.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

from .const import API_PATH

TIMEOUT = aiohttp.ClientTimeout(total=10)

# The most an answer may be. The largest, a title with its cast and files, is
# well under 1 MB.
MAX_BODY = 2 * 1024 * 1024

# The most a poster may be.
MAX_IMAGE = 5 * 1024 * 1024


class YasssError(Exception):
    """The server could not be reached, refused the request, or answered nonsense."""


class YasssAuthError(YasssError):
    """The server refused the token: missing, wrong or revoked."""


class YasssNotFound(YasssError):
    """The server has no such thing (404)."""


class YasssInvalid(YasssError):
    """The server refused the request's fields (400 or 422): fields names those it gave reasons for."""

    def __init__(self, message: str, fields: set[str]) -> None:
        """Keep the names of the fields refused."""
        super().__init__(message)
        self.fields = fields


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _positive(value: Any) -> int | None:
    value = _int(value)
    return value if value is not None and value > 0 else None


def valid_id(value: Any) -> str | None:
    """A server ID: ASCII letters and digits only."""
    value = _str(value)
    return value if value and value.isascii() and value.isalnum() and len(value) <= 64 else None


PROFILE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z", re.ASCII)


def valid_profile(value: Any) -> str | None:
    """A profile's ID, as the server makes them."""
    value = _str(value)
    return value if value and PROFILE_ID.match(value) else None


def parse_device(raw: Any) -> dict[str, Any] | None:
    """One TV, with only the fields used and of the right type; None when it has no ID."""
    if not isinstance(raw, dict) or not (device_id := valid_id(raw.get("id"))):
        return None
    device: dict[str, Any] = {
        "id": device_id,
        "name": _str(raw.get("name")),
        "model": _str(raw.get("model")),
        "app_version": _str(raw.get("app_version")),
        "online": raw.get("online") is True,
        # Newer servers' fields; absent from older ones.
        "area_id": area if (area := _str(raw.get("area_id"))) and len(area) <= 100 else None,
        "profile": valid_profile(raw.get("profile")),
        "screenshot_at": _str(raw.get("screenshot_at")),
        "playing": None,
    }
    playing = raw.get("playing")
    if isinstance(playing, dict) and (item_id := valid_id(playing.get("item_id"))):
        position = _int(playing.get("position_ms"))
        artwork = playing.get("artwork")
        video = playing.get("video") if isinstance(playing.get("video"), dict) else {}
        audio = playing.get("audio") if isinstance(playing.get("audio"), dict) else {}
        device["playing"] = {
            "item_id": item_id,
            "title": _str(playing.get("title")),
            "show_title": _str(playing.get("show_title")),
            "poster": _str(artwork.get("poster")) if isinstance(artwork, dict) else None,
            "position_ms": max(position, 0) if position is not None else None,
            "duration_ms": _positive(playing.get("duration_ms")),
            "paused": playing.get("paused") is True,
            "at": _str(playing.get("at")),
            "method": _str(playing.get("method")),
            "preset": _str(playing.get("preset")),
            "video_width": _positive(video.get("width")),
            "video_height": _positive(video.get("height")),
            "video_codec": _str(video.get("codec")),
            "hdr": _str(video.get("hdr")),
            "audio_codec": _str(audio.get("codec")),
            "audio_channels": _positive(audio.get("channels")),
            "subtitle": _str(playing.get("subtitle")),
        }
    return device


def parse_item(raw: Any) -> dict[str, Any]:
    """A title's fields the media player shows."""
    if not isinstance(raw, dict):
        return {}
    artwork = raw.get("artwork")
    runtime = _int(raw.get("runtime"))
    return {
        "type": _str(raw.get("type")),
        "title": _str(raw.get("title")),
        "show_title": _str(raw.get("show_title")),
        "season_number": _int(raw.get("season_number")),
        "episode_number": _int(raw.get("episode_number")),
        "runtime": runtime if runtime and runtime > 0 else None,
        "poster": _str(artwork.get("poster")) if isinstance(artwork, dict) else None,
    }


async def _read(resp: aiohttp.ClientResponse, limit: int, what: str) -> bytearray:
    """The body, refused once it passes the limit."""
    length = resp.headers.get("Content-Length", "")
    if length.isdigit() and int(length) > limit:
        raise YasssError(f"{what}: the answer is too large")
    data = bytearray()
    async for chunk in resp.content.iter_chunked(64 * 1024):
        data += chunk
        if len(data) > limit:
            raise YasssError(f"{what}: the answer is too large")
    return data


def _problem(data: bytes | bytearray) -> str:
    """A refusal's reasons, from its problem document."""
    return _problem_fields(data)[0]


def _problem_fields(data: bytes | bytearray) -> tuple[str, set[str]]:
    """A refusal's reasons, and the fields they are about."""
    try:
        problem = json.loads(data)
    except (ValueError, RecursionError):
        return "", set()
    if not isinstance(problem, dict):
        return "", set()
    errors = [e for e in problem.get("errors") or [] if isinstance(e, dict) and isinstance(e.get("reason"), str)]
    if errors:
        names = {e["field"] for e in errors if isinstance(e.get("field"), str)}
        return "; ".join(f"{e.get('field')}: {e['reason']}" for e in errors)[:500], names
    detail = problem.get("detail") or problem.get("title")
    return (detail[:500] if isinstance(detail, str) else ""), set()


class YasssClient:
    """Talks to one Yasss server over its HTTP API."""

    def __init__(self, session: aiohttp.ClientSession, base_url: str, token: str | None = None) -> None:
        """Keep the session Home Assistant shares, the server's address and the token for it."""
        self._session = session
        self.base_url = base_url.rstrip("/")
        self._base = URL(self.base_url)
        # Sent only to this server: every request here goes to base_url.
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}

    def url(self, path: str | None) -> str | None:
        """The full address of a picture the server gives; None unless it is under the server's API."""
        if not path or not path.startswith(f"{API_PATH}/") or "\\" in path or ".." in path:
            return None
        url = self._base.join(URL(path, encoded=True))
        if url.origin() != self._base.origin() or not url.path.startswith(f"{API_PATH}/"):
            return None
        return str(url)

    async def image(self, url: str) -> tuple[bytes, str]:
        """A poster's bytes and type; the address must be one url() gave."""
        given = URL(url, encoded=True)
        if given.origin() != self._base.origin() or self.url(given.raw_path_qs) != url:
            raise YasssError("the picture is not on the server")
        return await self._picture(url)

    async def screenshot(self, device_id: str) -> tuple[bytes, str]:
        """The last picture of a TV's screen (GET /devices/{id}/screenshot); YasssNotFound when none is kept."""
        return await self._picture(f"{self.base_url}{API_PATH}/devices/{quote(device_id, safe='')}/screenshot")

    async def _picture(self, url: str) -> tuple[bytes, str]:
        try:
            async with self._session.get(url, timeout=TIMEOUT, allow_redirects=False, headers=self._headers) as resp:
                data = await _read(resp, MAX_IMAGE, "GET picture")
                if resp.status == 401:
                    raise YasssAuthError("GET picture: the server refused the token")
                if resp.status == 404:
                    raise YasssNotFound("GET picture: 404")
                content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if resp.status != 200:
                    raise YasssError(f"GET picture: {resp.status}")
                if not content_type.startswith("image/") or content_type == "image/svg+xml":
                    raise YasssError(f"GET picture: {content_type or 'no type'} is not a picture")
                return bytes(data), content_type
        except (aiohttp.ClientError, TimeoutError) as err:
            raise YasssError(f"GET picture: {err}") from err

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None, profile: str | None = None
    ) -> Any:
        headers = {**self._headers, "X-Profile": profile} if profile else self._headers
        try:
            async with self._session.request(
                method,
                f"{self.base_url}{API_PATH}{path}",
                json=body,
                timeout=TIMEOUT,
                allow_redirects=False,
                headers=headers,
            ) as resp:
                data = await _read(resp, MAX_BODY, f"{method} {path}")
                if resp.status == 401:
                    raise YasssAuthError(f"{method} {path}: the server refused the token")
                if resp.status == 404:
                    raise YasssNotFound(f"{method} {path}: 404 {_problem(data)}".strip())
                if resp.status in (400, 422):
                    reason, fields = _problem_fields(data)
                    raise YasssInvalid(f"{method} {path}: {resp.status} {reason}".strip(), fields)
                if resp.status >= 400:
                    raise YasssError(f"{method} {path}: {resp.status} {_problem(data)}".strip())
                if resp.status >= 300:
                    raise YasssError(f"{method} {path}: {resp.status}, a redirect, which is not followed")
                if resp.status == 204 or not data:
                    return None
                try:
                    return json.loads(data)
                except (ValueError, RecursionError) as err:
                    raise YasssError(f"{method} {path}: the answer is not JSON") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise YasssError(f"{method} {path}: {err}") from err

    async def _object(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = await self._request(method, path, body)
        if not isinstance(data, dict):
            raise YasssError(f"{method} {path}: the answer is not an object")
        return data

    async def info(self) -> dict[str, Any]:
        """The server's name and lasting identity."""
        data = await self._object("GET", "/info")
        return {"name": _str(data.get("name")), "server_id": valid_id(data.get("server_id"))}

    async def signed_in(self) -> bool:
        """Whether the server takes this client's token (GET /auth/session)."""
        data = await self._object("GET", "/auth/session")
        return data.get("signed_in") is True

    async def devices(self) -> list[dict[str, Any]]:
        """Every TV the server knows, with whether it is on and what it plays."""
        items = (await self._object("GET", "/devices")).get("items")
        if not isinstance(items, list):
            raise YasssError("GET /devices: the answer has no list of devices")
        return [device for raw in items if (device := parse_device(raw))]

    async def device(self, device_id: str) -> dict[str, Any]:
        """One TV (GET /devices/{id})."""
        device = parse_device(await self._object("GET", f"/devices/{quote(device_id, safe='')}"))
        if device is None:
            raise YasssError("GET /devices/{id}: the answer is not a device")
        return device

    async def item(self, item_id: str) -> dict[str, Any]:
        """One title of the library: its runtime and poster."""
        return parse_item(await self._object("GET", f"/items/{quote(item_id, safe='')}"))

    async def notify(self, body: dict[str, Any]) -> None:
        """Shows a notification on every TV, a camera in it when given."""
        await self._request("POST", "/notify", body)

    async def dashboards(self) -> list[dict[str, str]]:
        """The token's profile's dashboards: each one's ID and name."""
        items = (await self._object("GET", "/dashboards")).get("items")
        if not isinstance(items, list):
            raise YasssError("GET /dashboards: the answer has no list of dashboards")
        out = []
        for raw in items:
            if isinstance(raw, dict) and (board_id := valid_id(raw.get("id"))) and (name := _str(raw.get("name"))):
                out.append({"id": board_id, "name": name})
        return out

    async def update_tile(self, dashboard_id: str, tile: str, body: dict[str, Any]) -> None:
        """Replaces a pushed tile's data (the server's DASH-17)."""
        await self._request(
            "PUT", f"/dashboards/{quote(dashboard_id, safe='')}/tiles/{quote(tile, safe='')}/data", body
        )

    async def command(self, body: dict[str, Any]) -> list[str]:
        """Sends a command to TVs; the IDs of those it reached."""
        reached = (await self._object("POST", "/devices/commands", body)).get("reached")
        return [r for r in reached if isinstance(r, str)] if isinstance(reached, list) else []

    async def add_to_queue(self, profile: str, item_ids: list[str], at: str) -> None:
        """Adds titles to a profile's play queue (QUEUE-2), at its end or next."""
        await self._request("POST", "/queue/items", {"item_ids": item_ids, "at": at}, profile=profile)
