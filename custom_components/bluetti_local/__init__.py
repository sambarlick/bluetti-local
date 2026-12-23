"""Bluetti Local: read an Elite 300 over Bluetooth, without the cloud."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .cloud import async_setup_cloud, is_cloud_entry
from .coordinator import BluettiConfigEntry, BluettiCoordinator

REPLACED_SENSORS = (
    "_charging_mode",
    "_time_remaining",
    "_working_mode",
    "_charge_window_lower",
    "_charge_window_upper",
)
HIDDEN_BY_DEFAULT = ("_battery_health",)
# ECO controls stay greyed out until their registers are found, so they start turned off.
ECO_ENTITIES = ("_ac_eco", "_dc_eco", "_ac_eco_hours", "_ac_eco_watts")

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.LOCK,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]
CLOUD_PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> bool:
    if is_cloud_entry(entry):
        entry.runtime_data = await async_setup_cloud(hass, entry)
        await hass.config_entries.async_forward_entry_setups(entry, CLOUD_PLATFORMS)
        return True

    # Every entity is on by default. Turn back on any that earlier versions
    # left disabled; ones the user turned off stay off.
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if ent.domain == "sensor" and ent.unique_id.endswith(REPLACED_SENSORS):
            # Charging mode: the Charge speed select shows the same value.
            # Time remaining: split into Time to empty and Time to full.
            # Working mode: now a select that also sets it.
            # Charge window limits: now number boxes that also set them.
            registry.async_remove(ent.entity_id)
            continue
        if ent.domain == "switch" and ent.unique_id.endswith(("_wifi", "_child_lock")):
            # Wi-Fi: the unit ignores writes, so it's a read-only sensor now.
            # Child lock: now a lock entity.
            registry.async_remove(ent.entity_id)
            continue
        if (
            ent.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            and not ent.unique_id.endswith(HIDDEN_BY_DEFAULT + ECO_ENTITIES)
        ):
            registry.async_update_entity(ent.entity_id, disabled_by=None)

    coordinator = BluettiCoordinator(hass, entry)
    # Don't block setup on the first read: the unit may be refusing connections.
    entry.runtime_data = coordinator
    await coordinator.async_load_sweep()
    coordinator.start_scans()
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), "bluetti_local first refresh"
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> bool:
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # Battery health reads 100 every time and its meaning isn't known yet:
        # turn it off once. It can be turned back on, and stays as the user sets it.
        registry = er.async_get(hass)
        for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
            if ent.unique_id.endswith(HIDDEN_BY_DEFAULT) and ent.disabled_by is None:
                registry.async_update_entity(
                    ent.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
                )
        hass.config_entries.async_update_entry(entry, minor_version=2)
    if entry.minor_version < 3:
        # Turn the ECO controls off once, until ECO works. They can be turned back on.
        registry = er.async_get(hass)
        for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
            if ent.unique_id.endswith(ECO_ENTITIES) and ent.disabled_by is None:
                registry.async_update_entity(
                    ent.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
                )
        hass.config_entries.async_update_entry(entry, minor_version=3)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BluettiConfigEntry) -> bool:
    platforms = CLOUD_PLATFORMS if is_cloud_entry(entry) else PLATFORMS
    unloaded = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unloaded:
        await entry.runtime_data.async_shutdown()
    return unloaded
