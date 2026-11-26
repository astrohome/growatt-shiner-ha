"""The Growatt Shiner integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ShinerClient
from .const import (
    CONF_BASE_URL,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    DEFAULT_BASE_URL,
    DEFAULT_SCAN_INTERVAL,
)
from .coordinator import ShinerCoordinator

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]

type ShinerConfigEntry = ConfigEntry[ShinerCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ShinerConfigEntry) -> bool:
    """Set up Growatt Shiner from a config entry."""
    client = ShinerClient(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        base_url=entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
        token=entry.data.get(CONF_TOKEN),
    )

    coordinator = ShinerCoordinator(hass, entry, client, _update_interval(entry))
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


def _update_interval(entry: ShinerConfigEntry) -> timedelta:
    interval = entry.options.get(CONF_SCAN_INTERVAL)
    return timedelta(seconds=int(interval)) if interval else DEFAULT_SCAN_INTERVAL


async def async_unload_entry(hass: HomeAssistant, entry: ShinerConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_entry_updated(hass: HomeAssistant, entry: ShinerConfigEntry) -> None:
    """Pick up a changed poll interval without reloading.

    This listener fires on every entry update, including the coordinator saving
    a token Growatt rotated, which happens every few polls.  Reloading here used
    to tear every entity down to unavailable each time, so only the interval is
    applied.  Reauth reloads on its own via async_update_reload_and_abort.
    """
    entry.runtime_data.update_interval = _update_interval(entry)
