"""Charge speed and working mode pickers. Write to the unit only when an option is picked."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity
from .registers import (
    CHARGE_SPEED_ADDRESS,
    CHARGE_SPEEDS,
    WORKING_MODE_ADDRESS,
    WORKING_MODES,
)

_VALUES = {name: value for value, name in CHARGE_SPEEDS.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ChargeSpeedSelect(entry.runtime_data), WorkingModeSelect(entry.runtime_data)])


class ChargeSpeedSelect(BluettiEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(CHARGE_SPEEDS.values())

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "charge_speed")

    @property
    def current_option(self) -> str | None:
        return CHARGE_SPEEDS.get((self.coordinator.data or {}).get("charging_mode"))

    @property
    def available(self) -> bool:
        return super().available and self.current_option is not None

    async def async_select_option(self, option: str) -> None:
        if option == self.current_option or option not in _VALUES:
            return
        await self._write(CHARGE_SPEED_ADDRESS, _VALUES[option], "charge speed", "charging_mode")



_MODE_VALUES = {name: value for value, name in WORKING_MODES.items()}


class WorkingModeSelect(BluettiEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(WORKING_MODES.values())

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "working_mode")

    @property
    def _raw(self):
        return (self.coordinator.data or {}).get("working_mode")

    @property
    def current_option(self) -> str | None:
        return WORKING_MODES.get(self._raw)  # an unknown value shows as unknown

    @property
    def extra_state_attributes(self):
        return {"raw_value": self._raw}

    @property
    def available(self) -> bool:
        return super().available and self._raw is not None

    async def async_select_option(self, option: str) -> None:
        if option == self.current_option or option not in _MODE_VALUES:
            return
        await self._write(WORKING_MODE_ADDRESS, _MODE_VALUES[option], "working mode", "working_mode")
