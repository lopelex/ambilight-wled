"""Einrichtung mit PIN-Kopplung."""
from __future__ import annotations

import logging
from typing import Any

import requests
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback

from .const import CONF_KEY, CONF_TV, CONF_USER, CONF_WLED, DOMAIN, OPTIONS
from .core import PairError, pair_grant, pair_request, wled_info

_LOGGER = logging.getLogger(__name__)
ERRORS = (requests.RequestException, ValueError, KeyError)


class AmbilightConfigFlow(ConfigFlow, domain=DOMAIN):
    """IP-Adressen abfragen, dann PIN."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._pair: dict[str, Any] = {}

    def _user_form(self, errors: dict[str, str]):
        return self.async_show_form(step_id="user", errors=errors, data_schema=vol.Schema({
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

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return AmbilightOptionsFlow()


class AmbilightOptionsFlow(OptionsFlow):
    """Streifenverlauf und Farben."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        o = {**OPTIONS, **self.config_entry.options}
        leds = vol.All(vol.Coerce(int), vol.Range(0, 2000))
        kinds = {
            "reverse": bool, "offset": leds,
            "brightness": vol.All(vol.Coerce(int), vol.Range(1, 200)),
            "saturation": vol.All(vol.Coerce(int), vol.Range(0, 200)),
            "gamma": vol.All(vol.Coerce(float), vol.Range(0.5, 3.0)),
            "smoothing_ms": vol.All(vol.Coerce(int), vol.Range(0, 2000)),
        }
        return self.async_show_form(step_id="init", data_schema=vol.Schema(
            {vol.Required(k, default=v): kinds.get(k, leds) for k, v in o.items()}))
