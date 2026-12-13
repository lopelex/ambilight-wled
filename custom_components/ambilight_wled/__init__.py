"""Ambilight WLED."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_KEY, CONF_TV, CONF_USER, CONF_WLED, OPTIONS
from .core import Sync


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    d = entry.data
    entry.runtime_data = Sync(
        d[CONF_TV], d[CONF_WLED], d[CONF_USER], d[CONF_KEY], {**OPTIONS, **entry.options}
    )
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.SWITCH])
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, [Platform.SWITCH])
    if ok:
        await hass.async_add_executor_job(entry.runtime_data.stop)
    return ok
