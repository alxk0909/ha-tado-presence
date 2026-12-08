"""Sensor showing what was last sent to tado."""

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TadoPresenceConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TadoPresenceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor."""
    async_add_entities([SentPresenceSensor(entry)])


class SentPresenceSensor(SensorEntity):
    """Last presence that tado accepted from us."""

    _attr_has_entity_name = False
    _attr_name = "Tado presence sent"
    _attr_translation_key = "sent"
    _attr_icon = "mdi:home-account"
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["home", "away"]

    def __init__(self, entry: TadoPresenceConfigEntry) -> None:
        """Initialise."""
        self._manager = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_sent"

    async def async_added_to_hass(self) -> None:
        """Subscribe to changes."""
        self.async_on_remove(self._manager.add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> str | None:
        """Return home, away, or unknown."""
        return self._manager.last_sent.lower() if self._manager.last_sent else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return override, call count (as of the last update) and last error."""
        return {
            "manual_override": self._manager.manual,
            "api_calls_24h": self._manager.calls_24h,
            "last_error": self._manager.last_error,
        }
