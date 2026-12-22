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
    blocks = {**device.scan, **device.raw}
    return {
        "connected": device.connected,
        "encrypted": device.encrypted,
        "last_update_success": coordinator.last_update_success,
        "last_error": str(coordinator.last_exception) if coordinator.last_exception else None,
        "mapped": {
            f.key: {
                "address": f.address,
                "value": (coordinator.data or {}).get(f.key),
                "confirmed": f.confirmed,
            }
            for f in FIELDS
        },
        "unknown_registers": unknown(blocks),
        "full_scan_done": bool(device.scan),
        "refused_blocks": device.scan_refused,
        "raw_blocks": {str(k): v for k, v in sorted(blocks.items())},
    }
