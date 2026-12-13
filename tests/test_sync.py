"""Leseschleife und Start/Stopp, ohne echten TV."""
import importlib.util
import json
import logging
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ambilight_wled import core
from custom_components.ambilight_wled.const import OPTIONS

GOOD = {"layer1": {"left": {str(i): {"r": 200, "g": 0, "b": 0} for i in range(4)}}}
BAD = [None, [], {"layer1": None}, {"layer1": []}, {"layer1": {"left": {"0": None}}}]


def response(body, status=200):
    r = requests.Response()
    r.status_code, r._content = status, json.dumps(body).encode()
    return r


def make_sync():
    return core.Sync("tv", "127.0.0.1", "u", "k", {**OPTIONS, "leds_top": 5})


def read(sync, answers):
    """Lässt die Leseschleife die Antworten nacheinander verarbeiten, ohne Wartezeiten."""
    stop, left = threading.Event(), list(answers)

    def get(*_args, **_kwargs):
        answer = left.pop(0)
        if not left:
            stop.set()
        if isinstance(answer, Exception):
            raise answer
        return answer

    with patch.object(requests.Session, "get", side_effect=get), patch.object(stop, "wait"):
        sync._read(stop)
    assert not left


@pytest.mark.parametrize("body", BAD)
def test_read_survives_bad_answer(body):
    sync = make_sync()
    read(sync, [response(body), response(GOOD)])
    assert sync.tv_online and len(sync._zones) == 4


@pytest.mark.parametrize("body", BAD)
def test_standalone_survives_bad_answer(body, tmp_path, monkeypatch):
    path = Path(__file__).parents[1] / "standalone" / "ambilight_wled.py"
    spec = importlib.util.spec_from_file_location("ambilight_standalone", path)
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    creds = tmp_path / "credentials.json"
    creds.write_text('{"user": "u", "key": "k"}')
    monkeypatch.setattr(app, "CREDS", creds)
    monkeypatch.setattr(app.time, "sleep", lambda _s: None)
    sync = app.Sync({**app.DEFAULTS, "tv_ip": "tv"})
    # SystemExit beendet die sonst endlose Schleife.
    with patch.object(requests.Session, "get", side_effect=[response(body), response(GOOD), SystemExit]):
        with pytest.raises(SystemExit):
            sync.read_tv()
    assert len(sync.zones) == 4


def warnings(caplog):
    return [r for r in caplog.records if r.name == core.__name__ and r.levelno == logging.WARNING]


@pytest.mark.parametrize("status", [401, 403])
def test_denied_access_warns_once(status, caplog):
    # Auch dann, wenn der TV vorher länger nicht erreichbar war.
    read(make_sync(), [requests.ConnectionError()] * 4 + [response({}, status)] * 5)
    assert len(warnings(caplog)) == 1


def test_denied_access_warns_again_after_success(caplog):
    denied = [response({}, 401)] * 3
    read(make_sync(), [*denied, response(GOOD), *denied])
    assert len(warnings(caplog)) == 2


def test_offline_tv_does_not_warn(caplog):
    read(make_sync(), [requests.ConnectionError()] * 5)
    assert not warnings(caplog)


def test_start_during_stop_is_not_lost():
    sync = make_sync()
    stopping, release = threading.Event(), threading.Event()

    def hanging_read(_self, stop):
        stop.wait()
        stopping.set()
        release.wait(5)

    with patch.object(core.Sync, "_read", hanging_read), patch.object(
        core.Sync, "_write", lambda _self, stop: stop.wait()
    ):
        sync.start()
        off = threading.Thread(target=sync.stop)
        off.start()
        assert stopping.wait(5)
        on = threading.Thread(target=sync.start)
        on.start()
        on.join(0.1)  # Zeit geben, um auf das laufende stop() zu treffen
        release.set()
        off.join(5)
        on.join(5)
        assert sync.running
        sync.stop()
        assert not sync.running


@pytest.mark.parametrize(("opts", "expected", "asks_wled"), [
    ({}, 35, True),  # automatisch
    ({"leds_total": 20}, 20, False),
    ({"leds_total": 20, "leds_top": 5, "leds_left": 3}, 8, False),  # Seiten haben Vorrang
])
def test_led_count(opts, expected, asks_wled):
    sync = core.Sync("tv", "wled", "u", "k", {**OPTIONS, **opts})
    with patch.object(core, "wled_info", return_value={"count": 35}) as info:
        assert len(sync._positions(threading.Event())) == expected
    assert info.called == asks_wled


async def test_options_form_offers_total(hass, enable_custom_integrations):
    entry = MockConfigEntry(domain="ambilight_wled", data={
        "tv_ip": "tv", "wled_ip": "wled", "user": "u", "key": "k"})
    entry.add_to_hass(hass)
    flow = hass.config_entries.options
    form = await flow.async_init(entry.entry_id)
    values = form["data_schema"]({"leds_total": 42})
    result = await flow.async_configure(form["flow_id"], values)
    assert result["type"] == "create_entry" and entry.options["leds_total"] == 42
