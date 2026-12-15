"""2D-Ansicht in der Seitenleiste: Seite ausliefern und ihre WebSocket-Befehle."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import requests
import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval

from .const import CONF_SECTIONS, CONF_WLED, DOMAIN, FORM_OPTIONS, FORM_RANGES, LEGACY_OPTIONS, OPTIONS
from .core import PERIMETER, legacy_sections, wled_info

URL = "ambilight-wled"
SCRIPT = Path(__file__).parent / "frontend" / "panel.js"
SCRIPT_URL = "/ambilight_wled_static/panel.js"
MAX_LEDS = 4096
PANEL_LOCK = "ambilight_wled_panel_lock"
PUSH_INTERVAL = timedelta(milliseconds=100)


def _check_section(s: dict[str, Any]) -> dict[str, Any]:
    if (s["start"] is None) != (s["end"] is None):
        raise vol.Invalid("start und end gehören zusammen")
    if s["start"] is not None and abs(s["end"] - s["start"]) > PERIMETER + 1e-6:  # Rundung beim Ziehen
        raise vol.Invalid("Abschnitt ist länger als der Bildrand")
    return s


def _check_total(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if sum(s["leds"] for s in sections) > MAX_LEDS:
        raise vol.Invalid("zu viele LEDs")
    return sections


SECTIONS = vol.All(
    [vol.All({
        vol.Required("leds"): vol.All(int, vol.Range(1, MAX_LEDS)),
        vol.Required("start"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(0, PERIMETER))),
        vol.Required("end"): vol.Any(
            None, vol.All(vol.Coerce(float), vol.Range(-PERIMETER, 2 * PERIMETER))),
    }, _check_section)],
    vol.Length(1, 64), _check_total,
)


def _number(kind: type):
    def check(v: Any) -> int | float:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            raise vol.Invalid("Zahl erwartet")
        if kind is int and v != int(v):
            raise vol.Invalid("ganze Zahl erwartet")
        return kind(v)
    return check


# Dieselben Grenzen wie im Zahnrad-Menü.
SETTINGS = vol.Schema({
    vol.Required(k): vol.All(_number(kind), vol.Range(low, high))
    for k, (kind, low, high) in FORM_RANGES.items()
})


@callback
def async_setup_commands(hass: HomeAssistant) -> None:
    for command in (ws_entries, ws_layout, ws_subscribe, ws_save, ws_settings, ws_identify):
        websocket_api.async_register_command(hass, command)


async def async_serve_script(hass: HomeAssistant) -> None:
    await hass.http.async_register_static_paths([StaticPathConfig(SCRIPT_URL, str(SCRIPT), False)])


async def async_add_panel(hass: HomeAssistant) -> None:
    # Mehrere Einträge können gleichzeitig eingerichtet werden, aber nur einer darf die Seite anlegen.
    async with hass.data.setdefault(PANEL_LOCK, asyncio.Lock()):
        if URL not in hass.data.get(frontend.DATA_PANELS, {}):
            await _register_panel(hass)


async def _register_panel(hass: HomeAssistant) -> None:
    # Der Hash sorgt dafür, dass Browser nach einem Update die neue Datei laden.
    script = await hass.async_add_executor_job(SCRIPT.read_bytes)
    await panel_custom.async_register_panel(
        hass, frontend_url_path=URL, webcomponent_name="ambilight-wled-panel",
        module_url=f"{SCRIPT_URL}?v={sha256(script).hexdigest()[:12]}",
        sidebar_title="Ambilight WLED", sidebar_icon="mdi:television-ambient-light",
        require_admin=True,
    )


@callback
def async_remove_panel(hass: HomeAssistant) -> None:
    if URL in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, URL)


def _entry(hass: HomeAssistant, connection, msg: dict[str, Any], loaded: bool) -> ConfigEntry | None:
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Eintrag nicht gefunden")
        return None
    if loaded and entry.state is not ConfigEntryState.LOADED:
        connection.send_error(msg["id"], "not_loaded", "Integration ist nicht geladen")
        return None
    return entry


@websocket_api.websocket_command({vol.Required("type"): "ambilight_wled/entries"})
@websocket_api.require_admin
@callback
def ws_entries(hass, connection, msg) -> None:
    connection.send_result(msg["id"], [
        {"entry_id": e.entry_id, "title": f"{e.title} ({e.data[CONF_WLED]})"}
        for e in hass.config_entries.async_entries(DOMAIN)
    ])


@websocket_api.websocket_command(
    {vol.Required("type"): "ambilight_wled/layout", vol.Required("entry_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_layout(hass, connection, msg) -> None:
    """LED-Anzahl aus WLED (null = nicht erreichbar) und die gespeicherte Zuordnung."""
    if (entry := _entry(hass, connection, msg, loaded=False)) is None:
        return
    try:
        count = (await hass.async_add_executor_job(wled_info, entry.data[CONF_WLED]))["count"]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        count = None
    opts = {**OPTIONS, **entry.options}
    registry = er.async_get(hass)
    switch = registry.async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_sync")
    if switch and (reg := registry.async_get(switch)) and reg.disabled:
        switch = None  # deaktiviert: die Seite kann nicht darüber schalten
    connection.send_result(msg["id"], {
        "count": count,
        "switch": switch,
        "settings": {k: opts[k] for k in FORM_OPTIONS},
        "ranges": {k: [low, high, kind is float] for k, (kind, low, high) in FORM_RANGES.items()},
        "saved": bool(opts[CONF_SECTIONS]),
        "sections": opts[CONF_SECTIONS] or legacy_sections(opts, count or 0),
    })


@websocket_api.websocket_command(
    {vol.Required("type"): "ambilight_wled/subscribe", vol.Required("entry_id"): str})
@websocket_api.require_admin
@callback
def ws_subscribe(hass, connection, msg) -> None:
    """Schickt der Seite Farben und Zustand, sobald sich etwas ändert (höchstens alle 100 ms).

    Die Farben kommen aus dem Speicher der Synchronisation; der TV wird dafür nicht abgefragt.
    """
    if (entry := _entry(hass, connection, msg, loaded=False)) is None:
        return
    last: dict | None = None

    @callback
    def push(_now=None) -> None:
        nonlocal last
        # Nach dem Speichern lädt die Integration neu; dann gilt die neue Synchronisation.
        if entry.state is not ConfigEntryState.LOADED:
            state: dict[str, Any] = {"loaded": False}
        else:
            sync = entry.runtime_data
            state = {"loaded": True, "running": sync.running, "tv_online": sync.tv_online,
                     "fps": sync.fps, "zones": sync.colors}
        if state != last:
            last = state
            connection.send_message(websocket_api.event_message(msg["id"], state))

    connection.subscriptions[msg["id"]] = async_track_time_interval(hass, push, PUSH_INTERVAL)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command({
    vol.Required("type"): "ambilight_wled/save",
    vol.Required("entry_id"): str,
    vol.Required("sections"): SECTIONS,
})
@websocket_api.require_admin
@callback
def ws_save(hass, connection, msg) -> None:
    if entry := _entry(hass, connection, msg, loaded=False):
        options = {k: v for k, v in entry.options.items() if k not in LEGACY_OPTIONS}
        # Der Update-Listener lädt die Integration danach neu.
        hass.config_entries.async_update_entry(
            entry, options={**options, CONF_SECTIONS: msg["sections"]})
        connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): "ambilight_wled/settings",
    vol.Required("entry_id"): str,
    vol.Required("settings"): SETTINGS,
})
@websocket_api.require_admin
@callback
def ws_settings(hass, connection, msg) -> None:
    """Werte aus dem Zahnrad-Menü; der Update-Listener lädt die Integration danach neu."""
    if entry := _entry(hass, connection, msg, loaded=False):
        hass.config_entries.async_update_entry(entry, options={**entry.options, **msg["settings"]})
        connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): "ambilight_wled/identify",
    vol.Required("entry_id"): str,
    vol.Required("led"): vol.All(int, vol.Range(0, MAX_LEDS - 1)),
    vol.Required("count"): vol.All(int, vol.Range(1, MAX_LEDS)),
})
@websocket_api.require_admin
@callback
def ws_identify(hass, connection, msg) -> None:
    if entry := _entry(hass, connection, msg, loaded=True):
        entry.runtime_data.identify(msg["led"], msg["count"])
        connection.send_result(msg["id"])
