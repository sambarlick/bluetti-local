"""Bluetti Local: read an Elite 300 over Bluetooth, without the cloud."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .coordinator import BluettiConfigEntry, BluettiCoordinator

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> bool:
    # Every entity is on by default. Turn back on any that earlier versions
    # left disabled; ones the user turned off stay off.
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if ent.domain == "sensor" and ent.unique_id.endswith("_charging_mode"):
            # Replaced by the Charge speed select, which shows the same value.
            registry.async_remove(ent.entity_id)
            continue
        if ent.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(ent.entity_id, disabled_by=None)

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
