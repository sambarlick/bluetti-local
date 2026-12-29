"""On/off settings. Each writes to the unit only when switched by the user."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity
from .protocol import WRITABLE


@dataclass(frozen=True, kw_only=True)
class BluettiSwitchDescription(SwitchEntityDescription):
    address: int
    on_value: int = 1
    off_value: int = 0
    # Read any value other than on_value as off (writing off still sends off_value).
    other_is_off: bool = False


SWITCHES = (
    BluettiSwitchDescription(key="ac_output", address=2011),
    BluettiSwitchDescription(key="dc_output", address=2012),
    BluettiSwitchDescription(key="ac_eco", address=2017, entity_category=EntityCategory.CONFIG, entity_registry_enabled_default=False),
    BluettiSwitchDescription(key="dc_eco", address=2014, entity_category=EntityCategory.CONFIG, entity_registry_enabled_default=False),
    BluettiSwitchDescription(key="power_lifting", address=2021, entity_category=EntityCategory.CONFIG),
    BluettiSwitchDescription(
        # 4 asleep, 3 awake. The unit also reports 0 while awake.
        key="sleep", address=2013, on_value=4, off_value=3, other_is_off=True,
        entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(BluettiSwitch(entry.runtime_data, d) for d in SWITCHES)


class BluettiSwitch(BluettiEntity, SwitchEntity):
    entity_description: BluettiSwitchDescription

    def __init__(self, coordinator, description: BluettiSwitchDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        value = self._value(self.entity_description.key)
        if value is not None and self.entity_description.other_is_off:
            return value == self.entity_description.on_value
        if value not in (self.entity_description.on_value, self.entity_description.off_value):
            return None  # not read yet, or a value we don't understand
        return value == self.entity_description.on_value

    @property
    def available(self) -> bool:
        # Settings whose register isn't confirmed yet stay unavailable and never write.
        if self.entity_description.address not in WRITABLE:
            return False
        return super().available and self.is_on is not None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(
            self.entity_description.address, self.entity_description.on_value, self.name or self.entity_description.key, self.entity_description.key
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(
            self.entity_description.address, self.entity_description.off_value, self.name or self.entity_description.key, self.entity_description.key
        )
