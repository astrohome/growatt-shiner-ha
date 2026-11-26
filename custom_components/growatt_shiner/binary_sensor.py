"""Binary sensors for the Growatt Shiner integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import DeviceData, ShinerCoordinator

# The cloud keeps reporting is_online for a while after a datalogger goes quiet,
# so also treat a stale reading as offline.
STALE_AFTER = timedelta(hours=2)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: ShinerCoordinator = entry.runtime_data
    async_add_entities(
        ShinerOnlineSensor(coordinator, serial)
        for serial in coordinator.data.devices
    )


class ShinerOnlineSensor(CoordinatorEntity[ShinerCoordinator], BinarySensorEntity):
    """Whether the inverter is still reporting to the cloud."""

    _attr_has_entity_name = True
    _attr_name = "Online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: ShinerCoordinator, serial: str) -> None:
        super().__init__(coordinator)
        self._serial = serial
        self._attr_unique_id = f"{serial}_online"

    @property
    def _device(self) -> DeviceData | None:
        return self.coordinator.data.devices.get(self._serial)

    @property
    def device_info(self) -> DeviceInfo:
        device = self._device
        return DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            manufacturer="Growatt",
            name=f"Inverter {self._serial}",
            model=device.model if device else None,
            serial_number=self._serial,
        )

    @property
    def is_on(self) -> bool | None:
        device = self._device
        if device is None:
            return None
        if not device.diagram.get("is_online"):
            return False

        last_report = device.last_report
        if last_report is None:
            return True
        return dt_util.utcnow() - last_report < STALE_AFTER

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        device = self._device
        if device is None:
            return None
        last_report = device.last_report
        return {
            "datalogger_sn": device.detail.get("Data Logger SN"),
            "last_report": last_report.isoformat() if last_report else None,
            "cloud_data_update_time": device.detail.get("Data Update Time"),
            "inverter_status": device.detail.get("Inverter Status"),
        }
