"""Einrichtung mit PIN-Kopplung."""
from __future__ import annotations

import logging
from typing import Any

import requests
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback

from .const import CONF_KEY, CONF_TV, CONF_USER, CONF_WLED, DOMAIN, FORM_OPTIONS
from .core import PairError, check_tv, pair_grant, pair_request, wled_info

_LOGGER = logging.getLogger(__name__)
ERRORS = (requests.RequestException, ValueError, KeyError)


class AmbilightConfigFlow(ConfigFlow, domain=DOMAIN):
    """IP-Adressen abfragen, dann PIN."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._pair: dict[str, Any] = {}

    def _user_form(self, errors: dict[str, str], step_id: str = "user"):
        return self.async_show_form(step_id=step_id, errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_TV, default=self._data.get(CONF_TV, vol.UNDEFINED)): str,
            vol.Required(CONF_WLED, default=self._data.get(CONF_WLED, vol.UNDEFINED)): str,
        }))

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if user_input is None:
            return self._user_form({})
        self._data = {k: v.strip() for k, v in user_input.items()}
        try:
            info = await self.hass.async_add_executor_job(wled_info, self._data[CONF_WLED])
        except ERRORS:
            return self._user_form({CONF_WLED: "wled_connect"})
        await self.async_set_unique_id(info["mac"])
        self._abort_if_unique_id_configured()
        try:
            self._pair = await self.hass.async_add_executor_job(pair_request, self._data[CONF_TV])
        except PairError as err:
            _LOGGER.warning("TV lehnt die Kopplungsanfrage ab: %s", err)
            return self._user_form({"base": "pair_busy"})
        except ERRORS:
            return self._user_form({CONF_TV: "tv_connect"})
        return await self.async_step_pin()

    async def async_step_pin(self, user_input: dict[str, Any] | None = None):
        if user_input is None:
            return self.async_show_form(step_id="pin", data_schema=vol.Schema({vol.Required("pin"): str}))
        try:
            user, key = await self.hass.async_add_executor_job(
                pair_grant, self._data[CONF_TV], self._pair, user_input["pin"].strip())
        except (PairError, *ERRORS) as err:
            # Eine PIN gilt nur einmal, deshalb zurück zum Anfang.
            _LOGGER.warning("Kopplung fehlgeschlagen: %s", err)
            return self._user_form({"base": "pair_failed"})
        return self.async_create_entry(
            title="Ambilight WLED", data={**self._data, CONF_USER: user, CONF_KEY: key})

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None):
        """Adressen ändern; Kopplung und Streifeneinstellungen bleiben erhalten."""
        entry = self._get_reconfigure_entry()
        if user_input is None:
            self._data = dict(entry.data)
            return self._user_form({}, "reconfigure")
        self._data = {k: v.strip() for k, v in user_input.items()}
        errors: dict[str, str] = {}
        # Nur geänderte Adressen prüfen: Für eine neue WLED-Adresse muss der TV nicht an sein.
        if self._data[CONF_WLED] != entry.data[CONF_WLED]:
            try:
                info = await self.hass.async_add_executor_job(wled_info, self._data[CONF_WLED])
                if info["mac"] != entry.unique_id:
                    errors[CONF_WLED] = "wled_other"
            except ERRORS:
                errors[CONF_WLED] = "wled_connect"
        if self._data[CONF_TV] != entry.data[CONF_TV]:
            try:
                await self.hass.async_add_executor_job(
                    check_tv, self._data[CONF_TV], entry.data[CONF_USER], entry.data[CONF_KEY])
            except PairError:
                errors[CONF_TV] = "tv_denied"
            except ERRORS:
                errors[CONF_TV] = "tv_connect"
        if errors:
            return self._user_form(errors, "reconfigure")
        # Der Update-Listener lädt die Integration danach neu.
        self.hass.config_entries.async_update_entry(entry, data={**entry.data, **self._data})
        return self.async_abort(reason="reconfigure_successful")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return AmbilightOptionsFlow()


class AmbilightOptionsFlow(OptionsFlow):
    """Farben und Bildraten; die LED-Zuordnung steckt in der 2D-Ansicht."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        o = {**FORM_OPTIONS, **self.config_entry.options}
        kinds = {
            "brightness": vol.All(vol.Coerce(int), vol.Range(1, 200)),
            "saturation": vol.All(vol.Coerce(int), vol.Range(0, 200)),
            "gamma": vol.All(vol.Coerce(float), vol.Range(0.5, 3.0)),
            "smoothing_ms": vol.All(vol.Coerce(int), vol.Range(0, 2000)),
            "tv_fps": vol.All(vol.Coerce(int), vol.Range(1, 60)),
            "tv_requests": vol.All(vol.Coerce(int), vol.Range(1, 4)),
            "led_fps": vol.All(vol.Coerce(int), vol.Range(10, 100)),
        }
        return self.async_show_form(step_id="init", data_schema=vol.Schema(
            {vol.Required(k, default=o[k]): kind for k, kind in kinds.items()}))
