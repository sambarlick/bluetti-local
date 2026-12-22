"""Polls the Elite 300 and keeps the Bluetooth link open."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, UPDATE_SECONDS
from .device import EliteDevice
from .protocol import ProtocolError

_LOGGER = logging.getLogger(__name__)

type BluettiConfigEntry = ConfigEntry[BluettiCoordinator]


class BluettiCoordinator(DataUpdateCoordinator[dict[str, float | int]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_SECONDS),
        )
        self.address: str = entry.data[CONF_ADDRESS]
        self.device = EliteDevice(
            entry.title,
            lambda: bluetooth.async_ble_device_from_address(
                hass, self.address, connectable=True
            ),
        )

    async def _async_update_data(self) -> dict[str, float | int]:
        try:
            return await self.device.poll()
        except ProtocolError as err:
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # Bleak and timeout errors vary by backend
            await self.device.disconnect()
            raise UpdateFailed(f"{type(err).__name__}: {err}") from err

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        await self.device.disconnect()
