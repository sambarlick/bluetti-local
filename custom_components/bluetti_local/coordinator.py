"""Polls the Elite 300 and keeps the Bluetooth link open."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, SCAN_MINUTES, UPDATE_SECONDS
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

        self._scan_task = None
        self._sweep_task = None
        self._unsub_scan = None

    def start_scans(self) -> None:
        """Read every register now and then, for the diagnostics."""
        self._unsub_scan = async_track_time_interval(
            self.hass, self._scan_soon, timedelta(minutes=SCAN_MINUTES)
        )

    @callback
    def _scan_soon(self, _now=None) -> None:
        if self._scan_task and not self._scan_task.done():
            return
        if not self.device.connected or self.config_entry is None:
            return
        self._scan_task = self.config_entry.async_create_background_task(
            self.hass, self.device.full_scan(), "bluetti_local register scan"
        )

    @callback
    def start_sweep(self) -> None:
        """Start the one-off register sweep, unless one is already running."""
        if self._sweep_task and not self._sweep_task.done():
            return
        self._sweep_task = self.config_entry.async_create_background_task(
            self.hass, self.device.run_sweep(), "bluetti_local register sweep"
        )

    async def async_fresh_scan(self, timeout: float = 240) -> bool:
        """Read every register now (for a diagnostics download). True if it finished."""
        before = self.device.scan_count
        if self._scan_task and not self._scan_task.done():
            task = self._scan_task
        elif self.device.connected:
            task = self._scan_task = self.config_entry.async_create_background_task(
                self.hass, self.device.full_scan(), "bluetti_local register scan"
            )
        else:
            return False
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout)
        except TimeoutError:
            return False
        return self.device.scan_count != before

    async def _async_update_data(self) -> dict[str, float | int]:
        try:
            data = await self.device.poll()
            if not self.device.scan:
                self._scan_soon()
            return data
        except ProtocolError as err:
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # Bleak and timeout errors vary by backend
            await self.device.disconnect()
            raise UpdateFailed(f"{type(err).__name__}: {err}") from err

    async def async_shutdown(self) -> None:
        if self._unsub_scan:
            self._unsub_scan()
        for task in (self._scan_task, self._sweep_task):
            if task and not task.done():
                task.cancel()
        await super().async_shutdown()
        await self.device.disconnect()
