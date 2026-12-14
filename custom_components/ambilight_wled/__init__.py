"""Ambilight WLED."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONF_KEY, CONF_TV, CONF_USER, CONF_WLED, DOMAIN, OPTIONS
from .core import Sync
from .panel import async_add_panel, async_remove_panel, async_serve_script, async_setup_commands

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_commands(hass)
    await async_serve_script(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    d = entry.data
    entry.runtime_data = Sync(
        d[CONF_TV], d[CONF_WLED], d[CONF_USER], d[CONF_KEY], {**OPTIONS, **entry.options}
    )
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.SWITCH])
    await async_add_panel(hass)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, [Platform.SWITCH])
    if ok:
        await hass.async_add_executor_job(entry.runtime_data.stop)
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    # Je nach Version von Home Assistant steht der gelöschte Eintrag hier noch in der Liste.
    if all(e.entry_id == entry.entry_id for e in hass.config_entries.async_entries(DOMAIN)):
        async_remove_panel(hass)
