"""Sensors for the Growatt Shiner integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DeviceData, ShinerCoordinator

# Growatt reports currency as a word rather than an ISO code.
_CURRENCIES = {"DOLLAR": "USD", "EURO": "EUR", "POUND": "GBP", "RMB": "CNY"}


def _num(value: Any) -> StateType:
    """Coerce an API value to a number, or None if it is not one."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


@dataclass(frozen=True, kw_only=True)
class ShinerSensorDescription(SensorEntityDescription):
    """A sensor read from one inverter."""

    value_fn: Callable[[DeviceData], StateType | datetime]
    exists_fn: Callable[[DeviceData], bool] = lambda _device: True


@dataclass(frozen=True, kw_only=True)
class ShinerSiteSensorDescription(SensorEntityDescription):
    """A sensor read from a plant/site record."""

    value_fn: Callable[[dict[str, Any]], StateType]


def _diagram(key: str) -> Callable[[DeviceData], StateType]:
    return lambda device: _num(device.diagram.get(key))


def _detail(label: str) -> Callable[[DeviceData], StateType]:
    return lambda device: _num(device.detail.get(label))


POWER = {
    "device_class": SensorDeviceClass.POWER,
    "native_unit_of_measurement": UnitOfPower.WATT,
    "state_class": SensorStateClass.MEASUREMENT,
}
ENERGY_TOTAL = {
    "device_class": SensorDeviceClass.ENERGY,
    "native_unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR,
    "state_class": SensorStateClass.TOTAL_INCREASING,
}

# --- Inverter-level sensors ------------------------------------------------

DEVICE_SENSORS: tuple[ShinerSensorDescription, ...] = (
    ShinerSensorDescription(
        key="pv_power", name="PV power", **POWER, value_fn=_diagram("pvPower")
    ),
    ShinerSensorDescription(
        key="ac_output_power",
        name="AC output power",
        **POWER,
        value_fn=lambda d: _num(d.diagram.get("invOutPower") or d.diagram.get("pac")),
    ),
    ShinerSensorDescription(
        key="pv_energy_today",
        name="PV production today",
        **ENERGY_TOTAL,
        value_fn=lambda d: _num(d.diagram.get("intraDayPvEnergy")),
    ),
    ShinerSensorDescription(
        key="grid_voltage",
        name="Grid voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_diagram("phaseRVoltage"),
    ),
    ShinerSensorDescription(
        key="grid_current",
        name="Grid current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_diagram("phaseRCurrent"),
    ),
    ShinerSensorDescription(
        key="grid_frequency",
        name="Grid frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_diagram("gridFreq"),
    ),
    ShinerSensorDescription(
        key="status",
        name="Status",
        value_fn=lambda d: d.detail.get("Inverter Status"),
    ),
    ShinerSensorDescription(
        key="output_power_ratio",
        name="Output power ratio",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_detail("Output Power Ratio"),
    ),
    ShinerSensorDescription(
        key="last_report",
        name="Last report",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.last_report,
    ),
    # --- diagnostics -------------------------------------------------
    ShinerSensorDescription(
        key="temperature",
        name="Temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_detail("Inverter Temp"),
    ),
    ShinerSensorDescription(
        key="ipm_temperature",
        name="IPM temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_detail("Inverter IPM Temp"),
    ),
    ShinerSensorDescription(
        key="boost_temperature",
        name="Boost temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_detail("Inverter Boost Temp"),
    ),
    ShinerSensorDescription(
        key="total_inverting_time",
        name="Total inverting time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_detail("Total Inverting Time"),
    ),
    # --- battery, only when one is actually connected ----------------
    ShinerSensorDescription(
        key="battery_soc",
        name="Battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_diagram("socBdc1"),
        exists_fn=lambda d: d.has_battery,
    ),
    ShinerSensorDescription(
        key="battery_charge_power",
        name="Battery charge power",
        **POWER,
        value_fn=_diagram("chargePower"),
        exists_fn=lambda d: d.has_battery,
    ),
    ShinerSensorDescription(
        key="battery_discharge_power",
        name="Battery discharge power",
        **POWER,
        value_fn=_diagram("dischargePower"),
        exists_fn=lambda d: d.has_battery,
    ),
    ShinerSensorDescription(
        key="battery_charged_today",
        name="Battery charged today",
        **ENERGY_TOTAL,
        value_fn=_diagram("etodayToBattery"),
        exists_fn=lambda d: d.has_battery,
    ),
    ShinerSensorDescription(
        key="battery_discharged_today",
        name="Battery discharged today",
        **ENERGY_TOTAL,
        value_fn=_diagram("etodayFromBattery"),
        exists_fn=lambda d: d.has_battery,
    ),
    # --- grid and load, only when a meter is present ------------------
    ShinerSensorDescription(
        key="load_power",
        name="Load power",
        **POWER,
        value_fn=_diagram("loadPower"),
        exists_fn=lambda d: d.has_meter,
    ),
    ShinerSensorDescription(
        key="power_to_grid",
        name="Export power",
        **POWER,
        value_fn=_diagram("powerToGrid"),
        exists_fn=lambda d: d.has_meter,
    ),
    ShinerSensorDescription(
        key="power_to_user",
        name="Import power",
        **POWER,
        value_fn=_diagram("powerToUser"),
        exists_fn=lambda d: d.has_meter,
    ),
    ShinerSensorDescription(
        key="energy_to_grid_total",
        name="Total exported",
        **ENERGY_TOTAL,
        value_fn=_diagram("etotalToGrid"),
        exists_fn=lambda d: d.has_meter,
    ),
    ShinerSensorDescription(
        key="energy_from_grid_total",
        name="Total imported",
        **ENERGY_TOTAL,
        value_fn=_diagram("etotalFromGrid"),
        exists_fn=lambda d: d.has_meter,
    ),
    ShinerSensorDescription(
        key="load_energy_today",
        name="Load today",
        **ENERGY_TOTAL,
        value_fn=_diagram("intraDayLoadEnergy"),
        exists_fn=lambda d: d.has_meter,
    ),
)


def _string_sensors(index: int) -> tuple[ShinerSensorDescription, ...]:
    """Per-MPPT-string sensors, built only for inputs that are wired up."""
    return (
        ShinerSensorDescription(
            key=f"pv{index}_power",
            name=f"String {index} power",
            **POWER,
            value_fn=_diagram(f"pv{index}Power"),
        ),
        ShinerSensorDescription(
            key=f"pv{index}_voltage",
            name=f"String {index} voltage",
            device_class=SensorDeviceClass.VOLTAGE,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=_diagram(f"pv{index}Voltage"),
        ),
        ShinerSensorDescription(
            key=f"pv{index}_current",
            name=f"String {index} current",
            device_class=SensorDeviceClass.CURRENT,
            native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            state_class=SensorStateClass.MEASUREMENT,
            entity_registry_enabled_default=False,
            value_fn=_diagram(f"pv{index}Current"),
        ),
        ShinerSensorDescription(
            key=f"pv{index}_energy_today",
            name=f"String {index} production today",
            **ENERGY_TOTAL,
            value_fn=_detail(f"PV{index} Production Today"),
        ),
        ShinerSensorDescription(
            key=f"pv{index}_energy_total",
            name=f"String {index} production total",
            **ENERGY_TOTAL,
            value_fn=_detail(f"PV{index} Production Total"),
        ),
    )


# --- Site-level sensors ----------------------------------------------------

SITE_SENSORS: tuple[ShinerSiteSensorDescription, ...] = (
    ShinerSiteSensorDescription(
        key="site_energy_total",
        name="Total production",
        **ENERGY_TOTAL,
        value_fn=lambda site: _num(site.get("energy_total")),
    ),
    ShinerSiteSensorDescription(
        key="site_energy_today",
        name="Production today",
        **ENERGY_TOTAL,
        value_fn=lambda site: _num(site.get("energy_today")),
    ),
    ShinerSiteSensorDescription(
        key="site_pv_power",
        name="PV power",
        **POWER,
        value_fn=lambda site: _num(site.get("total_pv_power")),
    ),
    ShinerSiteSensorDescription(
        key="site_co2_reduced",
        name="CO2 avoided",
        native_unit_of_measurement="kg",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
        value_fn=lambda site: _num((site.get("bef") or {}).get("co2_reduced")),
    ),
    ShinerSiteSensorDescription(
        key="site_money_saved",
        name="Money saved",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        entity_registry_enabled_default=False,
        value_fn=lambda site: _num((site.get("bef") or {}).get("money_saved")),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create entities for every site and inverter found on the account."""
    coordinator: ShinerCoordinator = entry.runtime_data
    entities: list[SensorEntity] = []

    # Inverters hang off their plant via via_device_id, which must name an
    # already-registered device, so the plant devices are registered up front
    # rather than left to whichever entity happens to be added first.
    dev_reg = dr.async_get(hass)
    site_device_ids: dict[str, str] = {}
    for site_id, site in coordinator.data.sites.items():
        site_device_ids[site_id] = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id, **_site_device_info(site_id, site)
        ).id
        for description in SITE_SENSORS:
            entities.append(ShinerSiteSensor(coordinator, site_id, description))

    for serial, device in coordinator.data.devices.items():
        via_device_id = site_device_ids.get(device.site_id)
        descriptions = list(DEVICE_SENSORS)
        for index in device.active_strings():
            descriptions.extend(_string_sensors(index))
        for description in descriptions:
            if description.exists_fn(device):
                entities.append(
                    ShinerDeviceSensor(coordinator, serial, description, via_device_id)
                )

    async_add_entities(entities)


def _site_device_info(site_id: str, site: dict[str, Any]) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"site_{site_id}")},
        manufacturer="Growatt",
        name=site.get("alias") or site.get("name") or f"Plant {site_id}",
        model="Plant",
    )


class ShinerDeviceSensor(CoordinatorEntity[ShinerCoordinator], SensorEntity):
    """A reading from one inverter."""

    _attr_has_entity_name = True
    entity_description: ShinerSensorDescription

    def __init__(
        self,
        coordinator: ShinerCoordinator,
        serial: str,
        description: ShinerSensorDescription,
        via_device_id: str | None,
    ) -> None:
        super().__init__(coordinator)
        self._serial = serial
        self._via_device_id = via_device_id
        self.entity_description = description
        self._attr_unique_id = f"{serial}_{description.key}"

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
            sw_version=device.sw_version if device else None,
            serial_number=self._serial,
            via_device_id=self._via_device_id,
        )

    @property
    def available(self) -> bool:
        return super().available and self._device is not None

    @property
    def native_value(self) -> StateType | datetime:
        device = self._device
        if device is None:
            return None
        return self.entity_description.value_fn(device)


class ShinerSiteSensor(CoordinatorEntity[ShinerCoordinator], SensorEntity):
    """An aggregate reading for a whole plant."""

    _attr_has_entity_name = True
    entity_description: ShinerSiteSensorDescription

    def __init__(
        self,
        coordinator: ShinerCoordinator,
        site_id: str,
        description: ShinerSiteSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self._site_id = site_id
        self.entity_description = description
        self._attr_unique_id = f"site_{site_id}_{description.key}"

        if description.device_class is SensorDeviceClass.MONETARY:
            unit = (coordinator.data.sites.get(site_id) or {}).get("unit")
            self._attr_native_unit_of_measurement = _CURRENCIES.get(str(unit), "USD")

    @property
    def _site(self) -> dict[str, Any] | None:
        return self.coordinator.data.sites.get(self._site_id)

    @property
    def device_info(self) -> DeviceInfo:
        return _site_device_info(self._site_id, self._site or {})

    @property
    def available(self) -> bool:
        return super().available and self._site is not None

    @property
    def native_value(self) -> StateType:
        site = self._site
        if site is None:
            return None
        return self.entity_description.value_fn(site)
