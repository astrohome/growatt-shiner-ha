"""Polling coordinator for the Growatt Shiner integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ShinerAuthError, ShinerClient, ShinerError
from .const import CONF_TOKEN, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Readings that move whenever the datalogger uploads while the inverter is
# awake.  Used to tell fresh data from a repeat of the last upload.
_LIVE_DIAGRAM_KEYS = (
    "pvPower",
    "pac",
    "invOutPower",
    "intraDayPvEnergy",
    "phaseRVoltage",
    "phaseRCurrent",
    "gridFreq",
    *(f"pv{i}{what}" for i in (1, 2, 3, 4) for what in ("Power", "Voltage", "Current")),
)
_LIVE_DETAIL_KEYS = (
    "Inverter Temp",
    *(f"PV{i} Production {when}" for i in (1, 2, 3, 4) for when in ("Today", "Total")),
)


@dataclass
class DeviceData:
    """Everything known about one inverter."""

    serial: str
    site_id: str
    # From /v1/inverter/{sn}/diagram -- the live power-flow numbers.
    diagram: dict[str, Any] = field(default_factory=dict)
    # From /v1/inverter/{sn}, flattened to {label: value}.
    detail: dict[str, Any] = field(default_factory=dict)
    # Units that came alongside the detail labels, {label: unit}.
    units: dict[str, str] = field(default_factory=dict)
    # When a poll last brought readings that differed from the poll before.
    last_change: datetime | None = None

    @property
    def cloud_update_time(self) -> datetime | None:
        """The detail view's "Data Update Time".

        Not a reliable freshness signal on its own: it has been seen sitting on
        one morning timestamp all day while the live readings kept moving.
        """
        return dt_util.parse_datetime(str(self.detail.get("Data Update Time") or ""))

    @property
    def last_report(self) -> datetime | None:
        """Best estimate of when the datalogger last uploaded."""
        times = [t for t in (self.cloud_update_time, self.last_change) if t]
        return max(times) if times else None

    def live_fingerprint(self) -> tuple[Any, ...]:
        return tuple(self.diagram.get(k) for k in _LIVE_DIAGRAM_KEYS) + tuple(
            self.detail.get(k) for k in _LIVE_DETAIL_KEYS
        )

    @property
    def has_battery(self) -> bool:
        return bool(self.diagram.get("bdcConnStatus"))

    @property
    def has_meter(self) -> bool:
        return bool(self.diagram.get("bMeterConnectFlag"))

    @property
    def model(self) -> str | None:
        return self.diagram.get("inverterModel") or self.detail.get("Inverter Model")

    @property
    def sw_version(self) -> str | None:
        return self.diagram.get("controlSoftwareVersion") or self.detail.get(
            "Control Firmware Version(DSP)"
        )

    def active_strings(self) -> list[int]:
        """Which PV inputs are actually wired up.

        An unused MPPT input reports a flat zero volts, so anything that has ever
        shown a voltage or a power is treated as connected.
        """
        active = []
        for index in (1, 2, 3, 4):
            voltage = self.diagram.get(f"pv{index}Voltage") or 0
            power = self.diagram.get(f"pv{index}Power") or 0
            total = self.detail.get(f"PV{index} Production Total") or 0
            if voltage or power or total:
                active.append(index)
        return active


@dataclass
class ShinerData:
    """One poll's worth of data."""

    account: dict[str, Any] = field(default_factory=dict)
    sites: dict[str, dict[str, Any]] = field(default_factory=dict)
    devices: dict[str, DeviceData] = field(default_factory=dict)


class ShinerCoordinator(DataUpdateCoordinator[ShinerData]):
    """Fetches the whole account on each cycle.

    One pass is a handful of requests (account, plant list, then a site call and
    two device calls per inverter), which at the default five-minute interval
    stays comfortably below anything Growatt is likely to object to.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: ShinerClient,
        update_interval: timedelta,
    ) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=update_interval)
        # Cores from 2024.11 accept config_entry as a constructor argument and
        # warn when it is unset; older ones reject it outright.  Assigning after
        # construction keeps both happy.
        self.config_entry = entry
        self.client = client
        self._entry = entry
        # Per serial: the previous poll's live readings, and when they last moved.
        self._fingerprints: dict[str, tuple[Any, ...]] = {}
        self._last_change: dict[str, datetime] = {}

    async def _async_update_data(self) -> ShinerData:
        try:
            data = await self._async_fetch()
        except ShinerAuthError as err:
            # Surfaces the re-auth card in the UI rather than retrying forever.
            raise ConfigEntryAuthFailed(str(err)) from err
        except ShinerError as err:
            raise UpdateFailed(str(err)) from err

        self._persist_token()
        return data

    async def _async_fetch(self) -> ShinerData:
        data = ShinerData()

        account = await self.client.async_get_overview()
        if isinstance(account, dict):
            data.account = account

        plants = await self.client.async_get_plant_list(per_page=50)
        plant_ids = [
            str(plant["id"])
            for plant in (plants or {}).get("list", [])
            if plant.get("id") is not None
        ]

        for plant_id in plant_ids:
            payload = await self.client.async_get_site(plant_id)
            if not isinstance(payload, dict):
                continue

            site = dict(payload.get("site") or {})
            site["bef"] = payload.get("bef") or {}
            data.sites[plant_id] = site

            for device in payload.get("device") or []:
                serial = device.get("inverter_sn")
                if not serial:
                    continue
                data.devices[serial] = await self._async_fetch_device(serial, plant_id)

        return data

    async def _async_fetch_device(self, serial: str, site_id: str) -> DeviceData:
        device = DeviceData(serial=serial, site_id=site_id)

        diagram = await self.client.async_get_diagram(serial)
        if isinstance(diagram, dict):
            device.diagram = diagram

        detail, units = _flatten_detail(await self.client.async_get_device(serial))
        device.detail = detail
        device.units = units

        # The first poll after startup has nothing to compare against, so it
        # leaves last_change unset rather than guessing the data is fresh.
        fingerprint = device.live_fingerprint()
        previous = self._fingerprints.get(serial)
        if previous is not None and fingerprint != previous:
            self._last_change[serial] = dt_util.utcnow()
        self._fingerprints[serial] = fingerprint
        device.last_change = self._last_change.get(serial)

        return device

    def _persist_token(self) -> None:
        """Save a renewed token so a restart does not need a fresh login."""
        token = self.client.token
        if token and token != self._entry.data.get(CONF_TOKEN):
            self.hass.config_entries.async_update_entry(
                self._entry, data={**self._entry.data, CONF_TOKEN: token}
            )


def _flatten_detail(payload: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """Flatten the inverter detail view into {label: value} and {label: unit}.

    The endpoint returns the screen the web UI draws: a list of sections, each
    with a list of ``{name, value, unit}`` rows read out of Modbus registers.
    Rows the firmware does not implement come back with a null or literally
    undefined name, so those are dropped.
    """
    values: dict[str, Any] = {}
    units: dict[str, str] = {}

    if not isinstance(payload, list):
        return values, units

    for section in payload:
        if not isinstance(section, dict):
            continue
        for row in section.get("children") or []:
            if not isinstance(row, dict):
                continue
            name = row.get("name")
            if not isinstance(name, str) or name in ("", "undefined"):
                continue
            # Several labels carry a stray trailing space in the API.
            label = name.strip()
            values[label] = row.get("value")
            unit = row.get("unit")
            if isinstance(unit, str) and unit:
                units[label] = unit

    return values, units
