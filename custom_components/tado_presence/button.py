"""Buttons to set tado by hand or push the real presence."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TadoPresenceConfigEntry
from .const import AWAY, HOME


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TadoPresenceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the buttons."""
    async_add_entities(
        [
            PresenceButton(entry, "sync", "sync now", "mdi:sync", None),
            PresenceButton(entry, "set_home", "set home", "mdi:home", HOME),
            PresenceButton(entry, "set_away", "set away", "mdi:home-export-outline", AWAY),
        ]
    )


class PresenceButton(ButtonEntity):
    """Send a presence now (one API call)."""

    def __init__(
        self,
        entry: TadoPresenceConfigEntry,
        key: str,
        name: str,
        icon: str,
        presence: str | None,
    ) -> None:
        """Initialise; presence None means the real presence."""
        self._manager = entry.runtime_data
        self._presence = presence
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_name = f"Tado presence {name}"
        self._attr_icon = icon

    async def async_press(self) -> None:
        """Send now."""
        await self._manager.async_send_now(self._presence)
