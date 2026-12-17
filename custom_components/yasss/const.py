"""Constants for the Yasss integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "yasss"

# The server's API, under its base address.
API_PATH: Final = "/api/v1"

# How often the TVs are read: what each plays, and whether it is on.
SCAN_INTERVAL: Final = timedelta(seconds=5)

# After a command the TVs are read again this soon: a TV reports as soon as it has carried
# one out, well before the next poll.
COMMAND_FOLLOW_UP: Final = 1.0

# What a pause, resume, seek or stop is expected to have done is shown at once, and kept over
# polls that still have the TV's report from before it, until the TV's own report agrees or
# this long has passed.
EXPECT_FOR: Final = timedelta(seconds=6)

# How far a reported position may be from the expected one and still agree, in ms.
EXPECT_POSITION_MS: Final = 3000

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
