"""Diagnostics: the raw register blocks from the last poll, for mapping."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import BluettiConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BluettiConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "connected": coordinator.device.connected,
        "encrypted": coordinator.device.encrypted,
        "last_update_success": coordinator.last_update_success,
        "last_error": str(coordinator.last_exception) if coordinator.last_exception else None,
        "decoded": coordinator.data,
        "raw_blocks": {str(k): v for k, v in coordinator.device.raw.items()},
    }
