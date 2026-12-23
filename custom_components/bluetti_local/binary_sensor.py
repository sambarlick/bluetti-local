"""Shows whether the Bluetooth link to the Elite 300 is up."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BluettiConfigEntry
from .entity import BluettiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BluettiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([LinkSensor(entry.runtime_data), WifiSensor(entry.runtime_data)])


class LinkSensor(BluettiEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Signal strengths change every poll; keep them out of the history database.
    _unrecorded_attributes = frozenset({"paths", "failed_polls"})

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "bluetooth_link")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success and self.coordinator.device.connected

    @property
    def extra_state_attributes(self):
        c = self.coordinator
        restart = c.last_restart
        return {
            "encrypted": c.device.encrypted,
            "last_error": None if c.last_update_success else str(c.last_exception),
            "proxy": (c.device.last_proxy or {}).get("name"),
            "paths": [
                f"{p['name']} ({p['rssi']} dBm, {p['failures'] or 0} failures)"
                for p in c.connection_paths()
            ],
            "failed_polls": c.failures,
            "last_proxy_restart": None
            if not restart
            else f"{restart['proxy']} at {restart['at'].isoformat()}",
        }


# Register 11018 reads 69 with the unit's Wi-Fi on and 4 with it off. The unit
# accepts writes to it but ignores them, so this is read-only.
WIFI_ON, WIFI_OFF = 69, 4


class WifiSensor(BluettiEntity, BinarySensorEntity):
    """Whether the unit's own Wi-Fi is on."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "wifi")

    @property
    def is_on(self) -> bool | None:
        value = self._value("wifi")
        if value == WIFI_ON:
            return True
        if value == WIFI_OFF:
            return False
        return None

    @property
    def available(self) -> bool:
        return super().available and self._value("wifi") is not None
