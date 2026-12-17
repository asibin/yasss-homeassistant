"""Each TV as a media player: what it plays, play, pause, stop and seek, and the TV actions:
press a key, queue titles and play a playlist."""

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
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    area_registry as ar,
    config_validation as cv,
    device_registry as dr,
    entity_platform,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
import voluptuous as vol

from . import YasssConfigEntry
from .api import YasssError, valid_id, valid_profile
from .const import (
    ATTR_AT,
    ATTR_ITEM_ID,
    ATTR_KEY,
    ATTR_PLAY,
    ATTR_PLAYLIST_ID,
    ATTR_PROFILE,
    KEYS,
    QUEUE_AT,
    SERVICE_PLAY_PLAYLIST,
    SERVICE_PRESS_KEY,
    SERVICE_QUEUE,
)
from .coordinator import YasssCoordinator
from .entity import YasssEntity, add_per_tv

PARALLEL_UPDATES = 0

FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.SEEK
    | MediaPlayerEntityFeature.PLAY_MEDIA
)


def server_id(what: str) -> Any:
    """A server ID given to an action: letters and digits only."""

    def check(value: Any) -> str:
        if not (checked := valid_id(cv.string(value).strip())):
            raise vol.Invalid(f"a Yasss {what} ID, letters and digits")
        return checked

    return check


def profile_id(value: Any) -> str:
    """A profile's ID, as the Yasss admin page shows it (owner for the owner's)."""
    if not (checked := valid_profile(cv.string(value).strip())):
        raise vol.Invalid("a Yasss profile ID, such as owner")
    return checked


async def async_setup_entry(
    hass: HomeAssistant, entry: YasssConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add a media player for each TV, and for each TV that appears later; register the TV actions."""
    entry.async_on_unload(add_per_tv(entry.runtime_data, async_add_entities, YasssTV))
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(SERVICE_PRESS_KEY, {vol.Required(ATTR_KEY): vol.In(KEYS)}, "async_press_key")
    platform.async_register_entity_service(
        SERVICE_QUEUE,
        {
            vol.Required(ATTR_ITEM_ID): vol.All(cv.ensure_list, vol.Length(min=1, max=200), [server_id("item")]),
            vol.Optional(ATTR_PROFILE): profile_id,
            vol.Optional(ATTR_AT, default="end"): vol.In(QUEUE_AT),
            vol.Optional(ATTR_PLAY, default=False): cv.boolean,
        },
        "async_queue",
    )
    platform.async_register_entity_service(
        SERVICE_PLAY_PLAYLIST,
        {vol.Required(ATTR_PLAYLIST_ID): server_id("playlist"), vol.Optional(ATTR_PROFILE): profile_id},
        "async_play_playlist",
    )


class YasssTV(YasssEntity, MediaPlayerEntity):
    """One TV running Yasss."""

    _attr_name = None
    _attr_supported_features = FEATURES
    _attr_media_image_remotely_accessible = False
    _image: tuple[str, bytes, str] | None = None
    # The server's room for the TV when last looked at, once looked at.
    _area: str | None = None
    _area_seen = False

    def __init__(self, coordinator: YasssCoordinator, device_id: str, forget: Callable[[str], None]) -> None:
        """Follow one device of the coordinator's; forget is called when the entity goes, so it can come back."""
        super().__init__(coordinator, device_id, forget)
        self._described = self._description()

    async def async_added_to_hass(self) -> None:
        """Put the TV in its room, now that it has a device."""
        await super().async_added_to_hass()
        self._suggest_area()

    @callback
    def _suggest_area(self) -> None:
        """Put the TV's device in the room the server gives it, when it is in none in Home Assistant.

        Looked at when the TV first shows and whenever the server's room changes, so an area
        set or cleared in Home Assistant stays as it is meanwhile.
        """
        area_id = self._device.get("area_id")
        if (self._area_seen and area_id == self._area) or self.device_id not in (self.coordinator.data or {}):
            return
        self._area, self._area_seen = area_id, True
        if not area_id or not self.registry_entry or not self.registry_entry.device_id:
            return
        registry = dr.async_get(self.hass)
        device = registry.async_get(self.registry_entry.device_id)
        if device is None or device.area_id or ar.async_get(self.hass).async_get_area(area_id) is None:
            return
        registry.async_update_device(device.id, area_id=area_id)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Keep the TV's name, model and app version as the server has them, and its room."""
        if self.device_id in (self.coordinator.data or {}) and (described := self._description()) != self._described:
            self._described = described
            name, model, version = described
            if self.registry_entry and self.registry_entry.device_id:
                dr.async_get(self.hass).async_update_device(
                    self.registry_entry.device_id, name=name, model=model, sw_version=version
                )
        self._suggest_area()
        super()._handle_coordinator_update()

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
    def _playing(self) -> dict[str, Any] | None:
        return self._device.get("playing")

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
        if not playing:
            return None
        return playing.get("show_title") or self.coordinator.item(playing["item_id"]).get("show_title")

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
        """The length the TV reports, else the title's runtime; in seconds."""
        playing = self._playing
        if playing and playing.get("duration_ms"):
            return playing["duration_ms"] // 1000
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
    def extra_state_attributes(self) -> dict[str, Any]:
        """The profile it watches as, and how what it plays is played, as far as the server says."""
        attributes: dict[str, Any] = {}
        if profile := self._device.get("profile"):
            attributes["profile"] = profile
        playing = self._playing or {}
        if playing.get("video_width") and playing.get("video_height"):
            attributes["video_resolution"] = f"{playing['video_width']}x{playing['video_height']}"
        for key, name in (
            ("method", "playback_method"),
            ("preset", "quality_preset"),
            ("video_codec", "video_codec"),
            ("hdr", "hdr"),
            ("audio_codec", "audio_codec"),
            ("audio_channels", "audio_channels"),
            ("subtitle", "subtitle_language"),
        ):
            if playing.get(key) is not None:
                attributes[name] = playing[key]
        return attributes

    @property
    def media_image_url(self) -> str | None:
        """The poster, fetched by Home Assistant and passed on to the browser."""
        playing = self._playing
        if not playing:
            return None
        poster = playing.get("poster") or self.coordinator.item(playing["item_id"]).get("poster")
        # A card's size: the server resizes, so the full picture (several MB) is not sent.
        if not poster:
            return None
        return self.coordinator.client.url(f"{poster}{'&' if '?' in poster else '?'}w=500")

    async def _send(self, command: str, **fields: Any) -> None:
        # The coordinator shows what it did and reads the TV again in a moment.
        await self.coordinator.command(self.device_id, command, **fields)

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
        """Play a title by its ID on the server, from its saved place; or a playlist, as the TV's profile."""
        playlist = media_type in (MediaType.PLAYLIST, "playlist")
        media_id = valid_id(media_id.strip()) or ""
        if not media_id:
            raise ServiceValidationError(
                "media_content_id is a Yasss playlist ID"
                if playlist
                else "media_content_id is a Yasss item ID, as in a title page's address"
            )
        if playlist:
            await self.async_play_playlist(media_id)
            return
        await self._send("play", item_id=media_id)

    async def async_press_key(self, key: str) -> None:
        """Press a key of the TV's remote, in the Yasss app (yasss.press_key)."""
        await self.coordinator.command(self.device_id, "key", key=key)

    async def async_queue(
        self, item_id: list[str], at: str = "end", play: bool = False, profile: str | None = None
    ) -> None:
        """Add titles to the play queue of the profile the TV watches as, and play it if asked (yasss.queue)."""
        profile = profile or self.coordinator.profile(self.device_id)
        await self.coordinator.add_to_queue(self.device_id, profile, item_id, at)
        if play:
            await self._send("queue", profile=profile)

    async def async_play_playlist(self, playlist_id: str, profile: str | None = None) -> None:
        """Play a playlist or mix from its start as a profile, the TV's own by default (yasss.play_playlist).

        The server puts it into the profile's play queue in place of what was there.
        """
        await self._send("queue", profile=profile or self.coordinator.profile(self.device_id), playlist_id=playlist_id)
