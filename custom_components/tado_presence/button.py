"""Button to push the current presence to tado."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TadoPresenceConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TadoPresenceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the button."""
    async_add_entities([SyncButton(entry)])


class SyncButton(ButtonEntity):
    """Send the current presence now (one API call)."""

    _attr_name = "Tado presence sync now"
    _attr_icon = "mdi:home-export-outline"

    def __init__(self, entry: TadoPresenceConfigEntry) -> None:
        """Initialise."""
        self._manager = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_sync"

    async def async_press(self) -> None:
        """Send now."""
        await self._manager.async_sync_now()
