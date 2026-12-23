"""Find registers: a one-off, read-only sweep of the unit's register space."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FindRegistersButton(entry.runtime_data)])


class FindRegistersButton(BluettiEntity, ButtonEntity):
    """Reads every hundred registers from 0 to 13,000; never writes."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "find_registers")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.device.connected

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {"sweep": self.coordinator.device.sweep_status}

    async def async_press(self) -> None:
        self.coordinator.start_sweep()
        self.async_write_ha_state()  # show "running" straight away
