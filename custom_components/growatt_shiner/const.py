"""Constants for the Growatt Shiner integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "growatt_shiner"

CONF_BASE_URL = "base_url"
CONF_TOKEN = "token"
CONF_SCAN_INTERVAL = "scan_interval"

# Shiner regional portals.  The account only exists on one of them.
SERVERS = {
    "https://shiner-us.growatt.com": "United States (shiner-us)",
    "https://shiner.growatt.com": "International (shiner)",
}
DEFAULT_BASE_URL = "https://shiner-us.growatt.com"

# Dataloggers upload roughly every five minutes, and Growatt has been observed
# temporarily banning accounts that poll hard, so stay well clear of that.
DEFAULT_SCAN_INTERVAL = timedelta(minutes=5)
MIN_SCAN_INTERVAL_SECONDS = 60
