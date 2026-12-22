"""Sensors read from the Elite 300."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity
from .registers import CHARGE_SPEEDS, FIELDS


@dataclass(frozen=True, kw_only=True)
class BluettiSensorDescription(SensorEntityDescription):
    pass


def _power(key: str) -> BluettiSensorDescription:
    return BluettiSensorDescription(
        key=key,
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
    )


def _volt(key: str) -> BluettiSensorDescription:
    return BluettiSensorDescription(
        key=key,
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    )


def _percent(key: str, **kw) -> BluettiSensorDescription:
    return BluettiSensorDescription(
        key=key, native_unit_of_measurement=PERCENTAGE, **kw
    )


DESCRIPTIONS: dict[str, BluettiSensorDescription] = {
    "battery_level": _percent(
        "battery_level",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    "time_remaining": BluettiSensorDescription(
        key="time_remaining",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
    ),
    "battery_power": _power("battery_power"),
    "ac_input_current": BluettiSensorDescription(
        key="ac_input_current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    "dc_output_power": _power("dc_output_power"),
    "ac_output_power": _power("ac_output_power"),
    "dc_input_power": _power("dc_input_power"),
    "ac_input_power": _power("ac_input_power"),
    "grid_frequency": BluettiSensorDescription(
        key="grid_frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    "ac_input_voltage": _volt("ac_input_voltage"),
    "ac_output_voltage": _volt("ac_output_voltage"),
    "charging_mode": BluettiSensorDescription(
        key="charging_mode",
        device_class=SensorDeviceClass.ENUM,
        options=list(CHARGE_SPEEDS.values()),
    ),
    "charge_window_lower": _percent("charge_window_lower", entity_category=EntityCategory.DIAGNOSTIC),
    "charge_window_upper": _percent("charge_window_upper", entity_category=EntityCategory.DIAGNOSTIC),
    "battery_health": _percent(
        "battery_health",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        BluettiSensor(coordinator, DESCRIPTIONS[f.key], f.confirmed)
        for f in FIELDS
        if f.key in DESCRIPTIONS
    )


class BluettiSensor(BluettiEntity, SensorEntity):
    def __init__(self, coordinator, description: BluettiSensorDescription, confirmed: bool) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        # Fields not yet checked against the unit start disabled.
        self._attr_entity_registry_enabled_default = confirmed

    @property
    def native_value(self):
        data = self.coordinator.data or {}
        value = data.get(self.entity_description.key)
        if self.entity_description.key == "charging_mode":
            return CHARGE_SPEEDS.get(value)
        return value

    @property
    def available(self) -> bool:
        return super().available and self.entity_description.key in (self.coordinator.data or {})
