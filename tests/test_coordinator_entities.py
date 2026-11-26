"""Smoke tests for the reload, freshness and via_device_id fixes."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.growatt_shiner.const import DOMAIN

SERIAL = "PPLEE3K00N"
ONLINE = f"binary_sensor.inverter_{SERIAL.lower()}_online"
PV = f"sensor.inverter_{SERIAL.lower()}_pv_power"
LAST = f"sensor.inverter_{SERIAL.lower()}_last_report"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class FakeClient:
    """Stands in for ShinerClient; tests mutate pv/token between polls."""

    def __init__(self, *args, **kwargs) -> None:
        self.token = "Bearer t0"
        self.pv = 100.0
        # The stale morning timestamp seen in the field.
        self.update_time = "2026-11-25T23:22:11+08:00"
        FakeClient.instance = self

    async def async_get_overview(self):
        return {}

    async def async_get_plant_list(self, per_page=50):
        return {"list": [{"id": 42}]}

    async def async_get_site(self, plant_id):
        return {"site": {"name": "Home"}, "device": [{"inverter_sn": SERIAL}]}

    async def async_get_diagram(self, serial):
        return {
            "is_online": True,
            "pvPower": self.pv,
            "pv1Power": self.pv,
            "pv1Voltage": 300,
            "phaseRVoltage": 245.7,
        }

    async def async_get_device(self, serial):
        return [
            {
                "children": [
                    {"name": "Data Update Time", "value": self.update_time},
                    {"name": "Inverter Status", "value": "On-Grid"},
                    {"name": "PV1 Production Total", "value": 11792},
                ]
            }
        ]


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"username": "u", "password": "p", "base_url": "https://x", "token": "Bearer t0"},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.growatt_shiner.ShinerClient", FakeClient):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_via_device_id_no_deprecation(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = await _setup(hass)
    reg = dr.async_get(hass)
    inverter = reg.async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    site = reg.async_get_device_by_identifier((DOMAIN, "site_42"), entry.entry_id)
    assert inverter is not None and site is not None
    assert inverter.via_device_id == site.id
    assert "via_device" not in caplog.text


async def test_token_rotation_does_not_reload(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass)
    client = FakeClient.instance
    seen: list[str] = []
    hass.bus.async_listen(
        "state_changed",
        lambda e: seen.append(e.data["new_state"].state)
        if e.data["entity_id"] == PV and e.data["new_state"]
        else None,
    )

    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        client.token = "Bearer t1"  # Growatt rotates the token
        client.pv = 200.0
        await _poll(hass, freezer)
        assert entry.data["token"] == "Bearer t1"  # still persisted
        reload.assert_not_called()

    assert "unavailable" not in seen
    assert hass.states.get(PV).state == "200.0"


async def test_options_change_applies_interval(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    hass.config_entries.async_update_entry(entry, options={"scan_interval": 120})
    await hass.async_block_till_done()
    assert entry.runtime_data.update_interval == timedelta(seconds=120)


async def test_online_follows_live_readings(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-11-25T17:00:00+00:00")  # midday, timestamp 1h40m old
    await _setup(hass)
    client = FakeClient.instance

    # Readings keep moving while Growatt's timestamp stays put: stays online
    # well past the 2h mark that used to flip it off.
    for step in range(30):
        client.pv = 1000.0 + step
        await _poll(hass, freezer)
    assert hass.states.get(ONLINE).state == "on"
    last = dt_util.parse_datetime(hass.states.get(LAST).state)
    assert dt_util.utcnow() - last < timedelta(minutes=1)
    assert (
        hass.states.get(ONLINE).attributes["cloud_data_update_time"]
        == client.update_time
    )

    # Night: everything freezes, so after 2h it reads as offline.
    for _ in range(25):
        await _poll(hass, freezer)
    assert hass.states.get(ONLINE).state == "off"
