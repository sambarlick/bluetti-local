"""Charge speed picker. Writes to the unit only when an option is picked."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity
from .protocol import ProtocolError
from .registers import CHARGE_SPEED_ADDRESS, CHARGE_SPEEDS

_VALUES = {name: value for value, name in CHARGE_SPEEDS.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ChargeSpeedSelect(entry.runtime_data)])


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
        if option == self.current_option:
            return
        try:
            await self.coordinator.device.write(CHARGE_SPEED_ADDRESS, _VALUES[option])
        except (ProtocolError, KeyError) as err:
            raise HomeAssistantError(f"Couldn't set charge speed: {err}") from err
        except Exception as err:  # Bleak and timeout errors vary by backend
            raise HomeAssistantError(f"Couldn't set charge speed: {type(err).__name__}: {err}") from err
        finally:
            await self.coordinator.async_request_refresh()
