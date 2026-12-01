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
