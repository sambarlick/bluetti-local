"""Base entity for Bluetti Local."""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BluettiCoordinator
from .protocol import ProtocolError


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

    def _value(self, key: str):
        return (self.coordinator.data or {}).get(key)

    async def _write(self, address: int, value: int, what: str, key: str) -> None:
        """Write one setting the user picked. The device reads it back to check."""
        device = self.coordinator.device
        try:
            await device.write(address, value)
        except ProtocolError as err:
            raise HomeAssistantError(f"Couldn't set {what}: {err}") from err
        except Exception as err:  # Bleak and timeout errors vary by backend
            raise HomeAssistantError(f"Couldn't set {what}: {type(err).__name__}: {err}") from err
        finally:
            # Show what the unit reads back, never the value we asked for.
            res = (device.last_write or {}).get("read_back")
            if isinstance(res, list) and (device.last_write or {}).get("address") == address:
                self.coordinator.async_set_updated_data(
                    {**(self.coordinator.data or {}), key: res[0]}
                )
            if device.last_write is not None and not device.last_write["ok"]:
                # The setting may still land later: read the unit again now
                # rather than showing the failed read-back until the next poll.
                self.hass.async_create_task(self.coordinator.async_request_refresh())
