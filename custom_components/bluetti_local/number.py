"""AC ECO thresholds. Each writes to the unit only when set by the user."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import EntityCategory, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity
from .protocol import WRITABLE


@dataclass(frozen=True, kw_only=True)
class BluettiNumberDescription(NumberEntityDescription):
    address: int


NUMBERS = (
    BluettiNumberDescription(
        key="ac_eco_hours", address=2018, native_min_value=1, native_max_value=4,
        native_step=1, native_unit_of_measurement=UnitOfTime.HOURS,
        mode=NumberMode.BOX, entity_category=EntityCategory.CONFIG,
    ),
    BluettiNumberDescription(
        key="ac_eco_watts", address=2019, native_min_value=10, native_max_value=40,
        native_step=1, native_unit_of_measurement=UnitOfPower.WATT,
        mode=NumberMode.BOX, entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(BluettiNumber(entry.runtime_data, d) for d in NUMBERS)


class BluettiNumber(BluettiEntity, NumberEntity):
    entity_description: BluettiNumberDescription

    def __init__(self, coordinator, description: BluettiNumberDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        return self._value(self.entity_description.key)

    @property
    def available(self) -> bool:
        # Settings whose register isn't confirmed yet stay unavailable and never write.
        if self.entity_description.address not in WRITABLE:
            return False
        return super().available and self.native_value is not None

    async def async_set_native_value(self, value: float) -> None:
        await self._write(
            self.entity_description.address, int(value), self.name or self.entity_description.key, self.entity_description.key
        )
