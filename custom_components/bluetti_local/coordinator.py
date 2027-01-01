"""Polls the Elite 300 and keeps the Bluetooth link open."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from homeassistant.util import dt as dt_util

from .const import (
    BACKOFF_AFTER_FAILURES,
    BACKOFF_SECONDS,
    CONF_RESTART_BUTTONS,
    DOMAIN,
    POLL_TIMEOUT_SECONDS,
    RESTART_AFTER_MINUTES,
    RESTART_EVERY_MINUTES,
    UPDATE_SECONDS,
)
from .device import EliteDevice
from .protocol import ProtocolError

_LOGGER = logging.getLogger(__name__)

type BluettiConfigEntry = ConfigEntry[BluettiCoordinator]


def _kept_key(entry: ConfigEntry) -> str:
    return f"recovery_{entry.entry_id}"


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
            heard=lambda: bluetooth.async_ble_device_from_address(
                hass, self.address, connectable=False
            )
            is not None,
        )

        self._scan_task = None
        self._sweep_task = None
        self._sweep_store: Store[dict] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.sweep")
        self._unsub_scan = None
        self.failures = 0
        # Counted as down from start-up until the first good poll.
        self.down_since = dt_util.utcnow()
        self.poll_started = None
        self.last_restart: dict | None = None
        # A reload keeps when the link went down, the last restart and the last
        # proxy, so the restart timer and its record carry on. A restart of Home
        # Assistant starts afresh.
        kept = hass.data.get(DOMAIN, {}).pop(_kept_key(entry), None)
        if kept:
            self.down_since = kept["down_since"] or self.down_since
            self.last_restart = kept["last_restart"]
            self.device.last_proxy = kept["last_proxy"]

    def start_scans(self) -> None:
        """The full readout only runs when diagnostics are downloaded, so it
        doesn't share the link with normal updates every 15 minutes."""

    @callback
    def _scan_soon(self, _now=None) -> None:
        self.start_scan()

    @callback
    def start_sweep(self) -> None:
        """Start the one-off register sweep, unless one is already running."""
        if self._sweep_task and not self._sweep_task.done():
            return
        self._sweep_task = self.config_entry.async_create_background_task(
            self.hass, self._sweep_and_save(), "bluetti_local register sweep"
        )

    async def _sweep_and_save(self) -> None:
        try:
            await self.device.run_sweep()
        finally:
            await self._sweep_store.async_save(
                {
                    "status": self.device.sweep_status,
                    "blocks": {str(k): v for k, v in self.device.sweep.items()},
                }
            )

    async def async_load_sweep(self) -> None:
        """Bring back the last sweep's results, kept across reloads and restarts."""
        saved = await self._sweep_store.async_load()
        if saved:
            self.device.sweep = {int(k): v for k, v in saved.get("blocks", {}).items()}
            status = saved.get("status", "not run")
            if status.startswith("running"):
                status = "interrupted (partial results kept)"
            self.device.sweep_status = status

    @callback
    def start_scan(self) -> bool:
        """Start a full readout in the background. True if one is running."""
        if self._scan_task and not self._scan_task.done():
            return True
        if not self.device.connected or self.config_entry is None:
            return False
        self._scan_task = self.config_entry.async_create_background_task(
            self.hass, self.device.full_scan(), "bluetti_local register scan"
        )
        return True

    def connection_paths(self) -> list[dict]:
        """Every adapter or proxy that can currently reach the unit."""
        paths = []
        for dev in bluetooth.async_scanner_devices_by_address(
            self.hass, self.address, connectable=True
        ):
            scanner = dev.scanner
            failures = getattr(scanner, "_connection_failures", None)
            paths.append(
                {
                    "name": scanner.name,
                    "source": scanner.source,
                    "rssi": dev.advertisement.rssi,
                    "failures": failures(self.address) if callable(failures) else None,
                }
            )
        return sorted(paths, key=lambda p: p["rssi"] or -999, reverse=True)

    def found_restart_buttons(self) -> dict[str, str]:
        """Each proxy's own restart button, found from the device it's on."""
        devices = er.async_get(self.hass)
        found = {}
        for bt_entry in self.hass.config_entries.async_entries("bluetooth"):
            device_id = bt_entry.data.get("source_device_id")
            source = bt_entry.data.get("source") or bt_entry.unique_id
            if not device_id or not source or not dr.async_get(self.hass).async_get(device_id):
                continue
            for ent in er.async_entries_for_device(devices, device_id):
                if (
                    ent.domain == "button"
                    and (ent.device_class or ent.original_device_class) == "restart"
                    and ent.disabled_by is None
                ):
                    found[source] = ent.entity_id
                    break
        return found

    def restart_buttons(self) -> dict[str, str]:
        """Buttons found automatically, with any picked in Configure taking over."""
        return {
            **self.found_restart_buttons(),
            **(self.config_entry.options.get(CONF_RESTART_BUTTONS) or {}),
        }

    async def _maybe_restart_proxy(self) -> None:
        """Restart the proxy the unit last connected through, if it's been down long."""
        now = dt_util.utcnow()
        if self.down_since is None or now - self.down_since < timedelta(minutes=RESTART_AFTER_MINUTES):
            return
        if self.last_restart and now - self.last_restart["at"] < timedelta(minutes=RESTART_EVERY_MINUTES):
            return
        proxy = self.device.last_proxy
        if not proxy:
            # Not connected since start-up: restart the one that hears the unit best.
            paths = self.connection_paths()
            proxy = {"source": paths[0]["source"], "name": paths[0]["name"]} if paths else {}
        button = self.restart_buttons().get(proxy.get("source") or "")
        if not button:
            return
        self.last_restart = {"at": now, "proxy": proxy.get("name"), "button": button}
        _LOGGER.warning(
            "%s: no Bluetooth link since %s, restarting %s",
            self.device.name, self.down_since.isoformat(), proxy.get("name"),
        )
        try:
            await self.hass.services.async_call(
                "button", "press", {"entity_id": button}, blocking=True
            )
        except Exception as err:  # noqa: BLE001 - a missing button shouldn't break polling
            self.last_restart["error"] = str(err)

    def _failed(self) -> None:
        self.failures += 1
        if self.down_since is None:
            self.down_since = dt_util.utcnow()
        if self.failures >= BACKOFF_AFTER_FAILURES:
            self.update_interval = timedelta(seconds=BACKOFF_SECONDS)

    async def _async_update_data(self) -> dict[str, float | int]:
        self.poll_started = dt_util.utcnow()
        limit = asyncio.timeout(POLL_TIMEOUT_SECONDS)
        try:
            async with limit:
                data = await self.device.poll()
        except TimeoutError as err:
            await self.device.disconnect()
            self._failed()
            await self._maybe_restart_proxy()
            if limit.expired():
                raise UpdateFailed(
                    f"no answer within {POLL_TIMEOUT_SECONDS} seconds, connecting included"
                ) from err
            raise UpdateFailed(f"TimeoutError: {err}") from err
        except ProtocolError as err:
            self._failed()
            await self._maybe_restart_proxy()
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # Bleak and timeout errors vary by backend
            await self.device.disconnect()
            self._failed()
            await self._maybe_restart_proxy()
            raise UpdateFailed(f"{type(err).__name__}: {err}") from err
        finally:
            self.poll_started = None
        self.failures = 0
        self.down_since = None
        self.update_interval = timedelta(seconds=UPDATE_SECONDS)
        if not self.device.scan:
            self._scan_soon()
        return data

    async def async_shutdown(self) -> None:
        if self.config_entry is not None:
            self.hass.data.setdefault(DOMAIN, {})[_kept_key(self.config_entry)] = {
                "down_since": None if self.device.connected else self.down_since,
                "last_restart": self.last_restart,
                "last_proxy": self.device.last_proxy,
            }
        if self._unsub_scan:
            self._unsub_scan()
        for task in (self._scan_task, self._sweep_task):
            if task and not task.done():
                task.cancel()
        await super().async_shutdown()
        await self.device.disconnect()
