"""Each TV as a media player: what it plays, and play, pause, stop and seek."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import YasssConfigEntry
from .api import YasssAuthError, YasssError, valid_id
from .const import DOMAIN
from .coordinator import YasssCoordinator

PARALLEL_UPDATES = 0

FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.SEEK
    | MediaPlayerEntityFeature.PLAY_MEDIA
)


async def async_setup_entry(
    hass: HomeAssistant, entry: YasssConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add a media player for each TV, and for each TV that appears later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = [
            YasssTV(coordinator, device_id, known.discard) for device_id in coordinator.data if device_id not in known
        ]
        known.update(tv.device_id for tv in new)
        if new:
            async_add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


def device_key(coordinator: YasssCoordinator, device_id: str) -> str:
    """A TV's identity in Home Assistant: the server's and the TV's IDs."""
    return f"{coordinator.config_entry.unique_id}_{device_id}"


class YasssTV(CoordinatorEntity[YasssCoordinator], MediaPlayerEntity):
    """One TV running Yasss."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = FEATURES
    _attr_media_image_remotely_accessible = False
    _image: tuple[str, bytes, str] | None = None

    def __init__(self, coordinator: YasssCoordinator, device_id: str, forget: Callable[[str], None]) -> None:
        """Follow one device of the coordinator's; forget is called when the entity goes, so it can come back."""
        super().__init__(coordinator)
        self.device_id = device_id
        self._forget = forget
        self._attr_unique_id = device_key(coordinator, device_id)
        self._described = self._description()
        name, model, version = self._described
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            manufacturer="Yasss",
            name=name,
            model=model,
            sw_version=version,
        )

    def _description(self) -> tuple[str, str | None, str | None]:
        """The TV's name, model and app version."""
        device = self._device
        return device.get("name") or self.device_id, device.get("model"), device.get("app_version")

    @callback
    def _handle_coordinator_update(self) -> None:
        """Keep the TV's name, model and app version as the server has them."""
        if self.device_id in (self.coordinator.data or {}) and (described := self._description()) != self._described:
            self._described = described
            name, model, version = described
            if self.registry_entry and self.registry_entry.device_id:
                dr.async_get(self.hass).async_update_device(
                    self.registry_entry.device_id, name=name, model=model, sw_version=version
                )
        super()._handle_coordinator_update()

    async def async_will_remove_from_hass(self) -> None:
        """A deleted TV is added again if the server lists it again.

        Renaming the entity ID or reloading also removes the entity, to add it again at
        once; only a deletion leaves no registry entry behind.
        """
        await super().async_will_remove_from_hass()
        if not er.async_get(self.hass).async_get_entity_id("media_player", DOMAIN, self._attr_unique_id or ""):
            self._forget(self.device_id)

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        """The poster, fetched without following redirects, bounded in size, and only if it is a picture."""
        if (url := self.media_image_url) is None:
            return None, None
        if self._image and self._image[0] == url:
            return self._image[1], self._image[2]
        try:
            data, content_type = await self.coordinator.client.image(url)
        except YasssError:
            return None, None
        self._image = (url, data, content_type)
        return data, content_type

    @property
    def _device(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self.device_id, {})

    @property
    def _playing(self) -> dict[str, Any] | None:
        return self._device.get("playing")

    @property
    def available(self) -> bool:
        """Known to the server; a TV that is off shows as off, not unavailable."""
        return super().available and self.device_id in (self.coordinator.data or {})

    @property
    def state(self) -> MediaPlayerState:
        """Off when its event stream is closed, idle when it plays nothing."""
        if not self._device.get("online"):
            return MediaPlayerState.OFF
        playing = self._playing
        if not playing:
            return MediaPlayerState.IDLE
        return MediaPlayerState.PAUSED if playing.get("paused") else MediaPlayerState.PLAYING

    @property
    def media_content_id(self) -> str | None:
        """The playing title's ID on the server."""
        playing = self._playing
        return playing["item_id"] if playing else None

    @property
    def media_content_type(self) -> MediaType | None:
        """A film or an episode."""
        playing = self._playing
        if not playing:
            return None
        kind = self.coordinator.item(playing["item_id"]).get("type")
        return MediaType.EPISODE if kind == "episode" else MediaType.MOVIE

    @property
    def media_title(self) -> str | None:
        """The title, as the TV reports it."""
        playing = self._playing
        if not playing:
            return None
        return playing.get("title") or self.coordinator.item(playing["item_id"]).get("title")

    @property
    def media_series_title(self) -> str | None:
        """The show an episode belongs to."""
        playing = self._playing
        return self.coordinator.item(playing["item_id"]).get("show_title") if playing else None

    @property
    def media_season(self) -> str | None:
        """An episode's season."""
        playing = self._playing
        season = self.coordinator.item(playing["item_id"]).get("season_number") if playing else None
        return str(season) if season is not None else None

    @property
    def media_episode(self) -> str | None:
        """An episode's number."""
        playing = self._playing
        episode = self.coordinator.item(playing["item_id"]).get("episode_number") if playing else None
        return str(episode) if episode is not None else None

    @property
    def media_duration(self) -> int | None:
        """The runtime in seconds; the server gives minutes."""
        playing = self._playing
        runtime = self.coordinator.item(playing["item_id"]).get("runtime") if playing else None
        return runtime * 60 if runtime else None

    @property
    def media_position(self) -> int | None:
        """Where it was at its last report."""
        playing = self._playing
        return playing["position_ms"] // 1000 if playing and playing["position_ms"] is not None else None

    @property
    def media_position_updated_at(self) -> datetime | None:
        """When it last reported."""
        playing = self._playing
        return dt_util.parse_datetime(playing["at"]) if playing and playing.get("at") else None

    @property
    def media_image_url(self) -> str | None:
        """The poster, fetched by Home Assistant and passed on to the browser."""
        playing = self._playing
        if not playing:
            return None
        poster = self.coordinator.item(playing["item_id"]).get("poster")
        # A card's size: the server resizes, so the full picture (several MB) is not sent.
        if not poster:
            return None
        return self.coordinator.client.url(f"{poster}{'&' if '?' in poster else '?'}w=500")

    async def _send(self, command: str, **fields: Any) -> None:
        name = self._device.get("name") or self.device_id
        try:
            reached = await self.coordinator.client.command({"devices": [self.device_id], "command": command, **fields})
        except YasssAuthError as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(f"{name}: the Yasss server refused the token; enter a new one") from err
        except YasssError as err:
            raise HomeAssistantError(f"{name}: {err}") from err
        if self.device_id not in reached:
            raise HomeAssistantError(f"{name} is not connected")
        await self.coordinator.async_request_refresh()

    async def async_media_play(self) -> None:
        """Resume."""
        await self._send("resume")

    async def async_media_pause(self) -> None:
        """Pause."""
        await self._send("pause")

    async def async_media_stop(self) -> None:
        """Stop and leave the player."""
        await self._send("stop")

    async def async_media_seek(self, position: float) -> None:
        """Go to a place, in seconds."""
        await self._send("seek", position_ms=int(position * 1000))

    async def async_play_media(self, media_type: str, media_id: str, **kwargs: Any) -> None:
        """Play a title by its ID on the server, from its saved place."""
        media_id = valid_id(media_id.strip()) or ""
        if not media_id:
            raise ServiceValidationError("media_content_id is a Yasss item ID, as in a title page's address")
        await self._send("play", item_id=media_id)
