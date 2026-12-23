"""Diagnostics: what's mapped, and every register that isn't yet."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import BluettiConfigEntry
from .registers import FIELDS, unknown


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BluettiConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    device = coordinator.device
    # Don't hold up the download: show the latest readout, and start a new one
    # in the background for the next download.
    refreshing = coordinator.start_scan()
    blocks = {**device.scan, **device.raw}  # unknown list: newest values win
    return {
        "connected": device.connected,
        "encrypted": device.encrypted,
        "last_update_success": coordinator.last_update_success,
        "last_error": (
            str(coordinator.last_exception)
            if coordinator.last_exception and not coordinator.last_update_success
            else None
        ),
        "mapped": {
            f.key: {
                "address": f.address,
                "value": (coordinator.data or {}).get(f.key),
                "confirmed": f.confirmed,
            }
            for f in FIELDS
        },
        "unknown_registers": unknown(blocks),
        "last_write": device.last_write,
        "last_poll": device.last_poll,
        "poll_blocks": {str(k): v for k, v in sorted(device.raw.items())},
        "last_full_scan": device.last_scan,
        "full_scan_refreshing": refreshing,
        "full_scan_done": bool(device.scan),
        "refused_blocks": device.scan_refused,
        "full_scan_blocks": {str(k): v for k, v in sorted(device.scan.items())},
        "register_sweep": device.sweep_status,
        "register_sweep_blocks": {str(k): v for k, v in sorted(device.sweep.items())},
    }
