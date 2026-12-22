"""Bluetti Local: read an Elite 300 over Bluetooth, without the cloud."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import BluettiConfigEntry, BluettiCoordinator

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> bool:
    coordinator = BluettiCoordinator(hass, entry)
    # Don't block setup on the first read: the unit may be refusing connections.
    entry.runtime_data = coordinator
    coordinator.start_scans()
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), "bluetti_local first refresh"
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_shutdown()
    return unloaded
