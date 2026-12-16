"""Constants for the Yasss integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "yasss"

# The server's API, under its base address.
API_PATH: Final = "/api/v1"

# How often the TVs are read: what each plays, and whether it is on.
SCAN_INTERVAL: Final = timedelta(seconds=5)

# The notify action and its fields.
SERVICE_NOTIFY: Final = "notify"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_TITLE: Final = "title"
ATTR_MESSAGE: Final = "message"
ATTR_CAMERA: Final = "camera"
ATTR_IMAGE_URL: Final = "image_url"
ATTR_DURATION: Final = "duration"
ATTR_POSITION: Final = "position"

POSITIONS: Final = ["top_right", "top_left", "bottom_right", "bottom_left"]
DEFAULT_DURATION: Final = 20

# The update_tile action and its fields (the server's DASH-19).
SERVICE_UPDATE_TILE: Final = "update_tile"
ATTR_DASHBOARD: Final = "dashboard"
ATTR_TILE: Final = "tile"
ATTR_VALUE: Final = "value"
ATTR_UNIT: Final = "unit"
ATTR_LABEL: Final = "label"
ATTR_HEADLINE: Final = "headline"
ATTR_LINES: Final = "lines"
ATTR_ENTRIES: Final = "entries"

# The keys of a TV's remote the server presses in the app (DeviceCommand.key).
KEYS: Final = ["up", "down", "left", "right", "ok", "back", "home", "play_pause", "rewind", "fast_forward"]

# The TV actions and their fields.
SERVICE_PRESS_KEY: Final = "press_key"
SERVICE_QUEUE: Final = "queue"
SERVICE_PLAY_PLAYLIST: Final = "play_playlist"
ATTR_KEY: Final = "key"
ATTR_ITEM_ID: Final = "item_id"
ATTR_PROFILE: Final = "profile"
ATTR_AT: Final = "at"
ATTR_PLAY: Final = "play"
ATTR_PLAYLIST_ID: Final = "playlist_id"

QUEUE_AT: Final = ["end", "next"]

# The profile a TV plays as when it has not said: the owner's.
OWNER_PROFILE: Final = "owner"

# How long a TV has to send a picture of its screen, and how often the server is asked for it.
SCREENSHOT_WAIT: Final = 6.0
SCREENSHOT_LOOK: Final = 0.3
