"""Child lock on the unit's screen and buttons (P08). Register 2072: 16 locked, 32 unlocked."""

from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity

CHILD_LOCK_ADDRESS = 2072
LOCKED, UNLOCKED = 16, 32


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ChildLock(entry.runtime_data)])


class ChildLock(BluettiEntity, LockEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "child_lock")

    @property
    def is_locked(self) -> bool | None:
        value = (self.coordinator.data or {}).get("child_lock")
        if value == LOCKED:
            return True
        if value == UNLOCKED:
            return False
        return None

    @property
    def available(self) -> bool:
        return super().available and "child_lock" in (self.coordinator.data or {})

    async def async_lock(self, **kwargs: Any) -> None:
        await self._write(CHILD_LOCK_ADDRESS, LOCKED, "child lock", "child_lock")

    async def async_unlock(self, **kwargs: Any) -> None:
        await self._write(CHILD_LOCK_ADDRESS, UNLOCKED, "child lock", "child_lock")
