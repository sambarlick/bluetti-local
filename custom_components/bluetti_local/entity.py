"""Base entity for Bluetti Local."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BluettiCoordinator


class BluettiEntity(CoordinatorEntity[BluettiCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: BluettiCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            manufacturer="BLUETTI",
            model="Elite 300",
            name=entry.title,
            serial_number=entry.title.removeprefix("EL300").removeprefix("AORA300") or None,
        )
