"""Set tado home/away from Home Assistant presence."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .manager import PresenceManager, get_store

PLATFORMS = [Platform.BUTTON, Platform.SENSOR]

type TadoPresenceConfigEntry = ConfigEntry[PresenceManager]


async def async_setup_entry(
    hass: HomeAssistant, entry: TadoPresenceConfigEntry
) -> bool:
    """Set up from a config entry."""
    entry.runtime_data = PresenceManager(hass, entry)
    await entry.runtime_data.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: TadoPresenceConfigEntry
) -> bool:
    """Unload a config entry."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(
    hass: HomeAssistant, entry: TadoPresenceConfigEntry
) -> None:
    """Delete stored state."""
    await get_store(hass, entry.entry_id).async_remove()
