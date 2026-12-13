"""Schalter für die Synchronisation."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, STATE_OFF
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN

SCAN_INTERVAL = timedelta(seconds=15)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([AmbilightSwitch(entry)])


class AmbilightSwitch(SwitchEntity, RestoreEntity):
    """Ein/Aus, der letzte Zustand überlebt einen Neustart."""

    _attr_has_entity_name = True
    _attr_translation_key = "sync"
    _attr_icon = "mdi:television-ambient-light"

    def __init__(self, entry) -> None:
        self._sync = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_sync"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Ambilight WLED"
        )

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_state()
        if last is None or last.state != STATE_OFF:
            await self.hass.async_add_executor_job(self._sync.start)

        async def _stop(_event) -> None:
            await self.hass.async_add_executor_job(self._sync.stop)

        self.async_on_remove(self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, _stop))

    async def async_update(self) -> None:
        """Nur damit HA die Attribute regelmäßig neu liest."""

    @property
    def is_on(self) -> bool:
        return self._sync.running

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"tv_online": self._sync.tv_online, "bilder_pro_sekunde": self._sync.fps}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.hass.async_add_executor_job(self._sync.start)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.hass.async_add_executor_job(self._sync.stop)
        self.async_write_ha_state()
