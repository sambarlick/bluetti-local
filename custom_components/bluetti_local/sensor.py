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
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.icon import icon_for_battery_level
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .cloud import CLOUD_UNIQUE_ID, CloudAccount
from .const import DOMAIN
from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity
from .registers import FIELDS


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
    "battery_health": _percent(
        "battery_health",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        # Reads 100 every time and its meaning isn't known yet.
        entity_registry_enabled_default=False,
    ),
    "battery_state": BluettiSensorDescription(
        key="battery_state",
        device_class=SensorDeviceClass.ENUM,
        options=["idle", "charging", "discharging"],
    ),
}

BATTERY_STATES = {0: "idle", 1: "charging", 2: "discharging"}


def _charging(data: dict) -> bool | None:
    """True charging, False discharging, None idle or unknown."""
    state = data.get("battery_state")
    if state in (1, 2):
        return state == 1
    if state == 0:
        return None
    power = data.get("battery_power")
    if not power:
        return None
    return power < 0


def _duration(key: str) -> BluettiSensorDescription:
    return BluettiSensorDescription(
        key=key,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
    )


# The unit reports one remaining-time figure (register 104): time to full while
# charging, time to empty while discharging. Shown as two sensors.
SPLIT_TIME = (_duration("time_to_empty"), _duration("time_to_full"))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    if isinstance(coordinator, CloudAccount):
        async_add_entities([CloudAccountSensor(coordinator)])
        return
    async_add_entities(
        [
            *(
                BluettiSensor(coordinator, DESCRIPTIONS[f.key], f.confirmed)
                for f in FIELDS
                if f.key in DESCRIPTIONS
            ),
            *(BluettiSensor(coordinator, d, True) for d in SPLIT_TIME),
        ]
    )


class BluettiSensor(BluettiEntity, SensorEntity):
    def __init__(self, coordinator, description: BluettiSensorDescription, confirmed: bool) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        data = self.coordinator.data or {}
        value = data.get(self.entity_description.key)
        key = self.entity_description.key
        if key in ("time_to_empty", "time_to_full"):
            remaining = data.get("time_remaining")
            charging = _charging(data)
            if remaining is None or charging is None:
                return None  # idle: the unit isn't charging or discharging
            return remaining if charging == (key == "time_to_full") else None
        if key == "battery_state":
            return BATTERY_STATES.get(value)
        if key == "ac_input_current" and not data.get("ac_input_voltage"):
            # With no mains voltage the unit still reports a small idle figure.
            return 0.0
        return value

    @property
    def icon(self) -> str | None:
        if self.entity_description.key != "battery_level":
            return None  # icons.json
        data = self.coordinator.data or {}
        level = data.get("battery_level")
        if level is None:
            return None
        return icon_for_battery_level(int(level), bool(_charging(data)))

    @property
    def available(self) -> bool:
        key = self.entity_description.key
        if key in ("time_to_empty", "time_to_full"):
            key = "time_remaining"
        return super().available and key in (self.coordinator.data or {})


class CloudAccountSensor(CoordinatorEntity[CloudAccount], SensorEntity):
    """How many devices the Bluetti cloud account holds, and which."""

    _attr_has_entity_name = True
    _attr_translation_key = "cloud_account"
    _attr_native_unit_of_measurement = "devices"
    _unrecorded_attributes = frozenset({"devices"})

    def __init__(self, account: CloudAccount) -> None:
        super().__init__(account)
        self._attr_unique_id = f"{CLOUD_UNIQUE_ID}_account"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, CLOUD_UNIQUE_ID)},
            manufacturer="BLUETTI",
            name="Bluetti Cloud",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        # Stay available so a failed check shows its reason.
        return True

    @property
    def native_value(self) -> int | None:
        if not self.coordinator.last_update_success:
            return None
        return len(self.coordinator.data or [])

    @property
    def icon(self) -> str:
        if self.coordinator.last_update_success:
            return "mdi:cloud-check-outline"
        return "mdi:cloud-alert-outline"

    @property
    def extra_state_attributes(self) -> dict:
        devices = [
            {
                "serial": d.get("sn"),
                "model": d.get("model"),
                "name": d.get("name"),
                "online": d.get("online"),
                "readings": len(d.get("stateList") or []),
            }
            for d in (self.coordinator.data or [])
        ]
        error = self.coordinator.last_exception
        return {
            "devices": devices,
            "last_error": str(error) if error and not self.coordinator.last_update_success else None,
        }
