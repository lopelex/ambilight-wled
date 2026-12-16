"""Leseschleife und Start/Stopp, ohne echten TV."""
import importlib.util
import json
import logging
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from custom_components.ambilight_wled import core
from custom_components.ambilight_wled.const import OPTIONS

GOOD = {"layer1": {"left": {str(i): {"r": 200, "g": 0, "b": 0} for i in range(4)}}}
BAD = [None, [], {"layer1": None}, {"layer1": []}, {"layer1": {"left": {"0": None}}}]


def response(body, status=200):
    r = requests.Response()
    r.status_code, r._content = status, json.dumps(body).encode()
    return r


def make_sync():
    return core.Sync("tv", "127.0.0.1", "u", "k", {**OPTIONS, "leds_top": 5, "tv_requests": 1})


def read(sync, answers):
    """Lässt die Leseschleife die Antworten nacheinander verarbeiten, ohne Wartezeiten."""
    stop, left = threading.Event(), list(answers)

    def get(*_args, **_kwargs):
        if not left:  # alle Antworten verarbeitet
            stop.set()
            raise requests.ConnectionError()
        answer = left.pop(0)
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
    sync = app.Sync({**app.DEFAULTS, "tv_ip": "tv", "tv_requests": 1})
    # SystemExit beendet die sonst endlose Schleife.
    with patch.object(requests.Session, "get", side_effect=[response(body), response(GOOD), SystemExit]):
        with pytest.raises(SystemExit):
            sync.read_tv()
    assert len(sync.zones) == 4


def test_standalone_slows_down_on_503(tmp_path, monkeypatch):
    path = Path(__file__).parents[1] / "standalone" / "ambilight_wled.py"
    spec = importlib.util.spec_from_file_location("ambilight_standalone", path)
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    creds = tmp_path / "credentials.json"
    creds.write_text('{"user": "u", "key": "k"}')
    monkeypatch.setattr(app, "CREDS", creds)
    monkeypatch.setattr(app.time, "sleep", lambda _s: None)
    sync = app.Sync({**app.DEFAULTS, "tv_ip": "tv", "tv_requests": 1})
    answers = [response({}, 503), response({}, 503), response(GOOD), SystemExit]
    with patch.object(requests.Session, "get", side_effect=answers):
        with pytest.raises(SystemExit):
            sync.read_tv()
    assert sync.throttle == 2 and len(sync.zones) == 4  # zwei 503 kurz hintereinander zählen einmal


def test_late_answer_does_not_replace_newer_frame():
    """Bei mehreren Verbindungen kann eine ältere Abfrage später ankommen; sie wird verworfen."""
    sync = core.Sync("tv", "127.0.0.1", "u", "k", {**OPTIONS, "tv_requests": 2, "tv_fps": 10})
    old = {"layer1": {"left": {str(i): {"r": 1, "g": 0, "b": 0} for i in range(4)}}}
    new = {"layer1": {"left": {str(i): {"r": 0, "g": 0, "b": 9} for i in range(4)}}}
    stop, first_sent, second_done = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def get(*_args, **_kwargs):
        with lock:
            calls.append(None)
            n = len(calls)
        if n == 1:  # erste Abfrage hängt, bis die zweite fertig ist
            first_sent.set()
            second_done.wait(5)
            stop.set()
            return response(old)
        first_sent.wait(5)
        if n == 2:
            return response(new)
        second_done.set()
        stop.wait(5)
        raise requests.ConnectionError()

    lock = threading.Lock()
    with patch.object(requests.Session, "get", side_effect=get):
        sync._read(stop)
    assert sync._zones[0][1] == (0, 0, 9)


def test_requests_are_staggered():
    """Jede Verbindung fragt im eigenen, versetzten Takt; zusammen etwa tv_fps."""
    sync = core.Sync("tv", "127.0.0.1", "u", "k", {**OPTIONS, "tv_requests": 2, "tv_fps": 50})
    stop, times, lock = threading.Event(), [], threading.Lock()

    def get(*_args, **_kwargs):
        with lock:
            times.append(core.time.monotonic())
        return response(GOOD)

    with patch.object(requests.Session, "get", side_effect=get):
        threading.Timer(1.0, stop.set).start()
        sync._read(stop)
    assert 40 <= len(times) <= 55
    gaps = sorted(b - a for a, b in zip(sorted(times), sorted(times)[1:]))
    assert gaps[len(gaps) // 2] > 0.01  # nicht beide gleichzeitig


def test_slow_tv_is_polled_again_at_once():
    """Braucht der TV länger als der Takt, geht die nächste Abfrage sofort los."""
    sync = core.Sync("tv", "127.0.0.1", "u", "k", {**OPTIONS, "tv_requests": 1, "tv_fps": 20})
    stop, count = threading.Event(), []

    def get(*_args, **_kwargs):
        core.time.sleep(0.055)  # etwas länger als 50 ms
        count.append(None)
        return response(GOOD)

    with patch.object(requests.Session, "get", side_effect=get):
        threading.Timer(1.0, stop.set).start()
        sync._read(stop)
    assert len(count) >= 15  # nicht auf jeden zweiten Takt (10/s) zurückfallen


def test_answer_after_stop_is_not_published():
    """Kommt eine Antwort erst nach stop() an, bleibt der TV als getrennt markiert."""
    sync = make_sync()
    stop, inside = threading.Event(), threading.Event()

    def get(*_args, **_kwargs):
        inside.set()
        stop.wait(5)
        return response(GOOD)

    with patch.object(requests.Session, "get", side_effect=get):
        t = threading.Thread(target=sync._read, args=(stop,))
        t.start()
        assert inside.wait(5)
        stop.set()
        t.join(5)
    assert not sync.tv_online and sync._zones is None


def test_offline_tv_is_probed_rarely():
    """TV weg: mit 4 Verbindungen trotzdem nur etwa ein Versuch je 5 s."""
    sync = core.Sync("tv", "127.0.0.1", "u", "k", {**OPTIONS, "tv_requests": 4, "tv_fps": 1000})
    stop, waits, lock = threading.Event(), [], threading.Lock()
    real_wait = stop.wait

    def wait(t=None):
        with lock:
            waits.append(t)
        return real_wait(0.001 if t and t >= 1 else t)

    with patch.object(requests.Session, "get", side_effect=requests.ConnectionError()), patch.object(
        stop, "wait", wait
    ):
        threading.Timer(0.3, stop.set).start()
        sync._read(stop)
    assert 20 in waits and 5 not in waits


def test_busy_tv_slows_polling_down(monkeypatch):
    """HTTP 503: Takt verdoppeln, höchstens bis THROTTLE_MAX; gute Antworten halten ihn erst einmal."""
    monkeypatch.setattr(core, "THROTTLE_STEP", 0)
    sync = make_sync()
    read(sync, [response({}, 503)] * 2 + [response(GOOD)])
    assert sync.throttle == 4 and sync.tv_online
    read(sync, [response({}, 503)] * 6)
    assert sync.throttle == core.THROTTLE_MAX


def test_simultaneous_503_count_once():
    sync = make_sync()
    read(sync, [response({}, 503)] * 3)
    assert sync.throttle == 2


def test_quiet_tv_speeds_up_again(monkeypatch):
    sync = make_sync()
    read(sync, [response({}, 503), response(GOOD)])
    assert sync.throttle == 2
    monkeypatch.setattr(core, "THROTTLE_RECOVER", 0)
    read(sync, [response(GOOD)])
    assert sync.throttle == 1


def test_throttled_tv_is_polled_less_often():
    """Nach einem 503 doppelter Abstand bis zur nächsten Abfrage, ohne Ausfall-Wartezeit."""
    sync = core.Sync("tv", "127.0.0.1", "u", "k", {**OPTIONS, "tv_requests": 1, "tv_fps": 1})
    stop, waits, left = threading.Event(), [], [response(GOOD), response({}, 503), response(GOOD)]

    def get(*_args, **_kwargs):
        if not left:
            stop.set()
            raise requests.ConnectionError()
        return left.pop(0)

    # Die Zeit läuft kaum weiter, darum wächst die Wartezeit um den Abstand je Abfrage.
    with patch.object(requests.Session, "get", side_effect=get), patch.object(
        stop, "wait", side_effect=lambda t=None: waits.append(t)
    ):
        sync._read(stop)
    waits = [w for w in waits if w and w > 0.5]
    assert [round(b - a) for a, b in zip(waits, waits[1:])][:2] == [2, 2]
    assert sync.tv_online


def test_busy_tv_stays_online():
    """Dauerhaft 503 ist kein Ausfall: der TV bleibt verbunden, nur langsamer."""
    sync = make_sync()
    read(sync, [response(GOOD)] + [response({}, 503)] * 10)
    assert sync.tv_online


def test_late_503_after_stop_keeps_full_rate():
    sync = make_sync()
    stop = threading.Event()
    stop.set()
    sync._slow_down(core._Reads(1), stop)
    assert sync.throttle == 1


def test_stop_resets_throttle():
    sync = make_sync()
    sync.throttle = 4
    sync._stop = threading.Event()
    sync.stop()
    assert sync.throttle == 1


def test_401_retries_with_fresh_login(caplog):
    """Lehnt der TV die alte Anmeldung ab, hilft eine frische (Nonce-Zähler wieder bei 1)."""
    sync = make_sync()
    stop, seen, rejected = threading.Event(), [], set()

    def get(session, *_args, **_kwargs):
        if len(seen) >= 6:
            stop.set()
            raise requests.ConnectionError()
        seen.append(session.auth)
        if len(seen) == 3:  # die dritte Abfrage mit derselben Anmeldung wird abgelehnt
            rejected.add(id(session.auth))
        return response({}, 401) if id(session.auth) in rejected else response(GOOD)

    with patch.object(requests.Session, "get", autospec=True, side_effect=get), patch.object(stop, "wait"):
        sync._read(stop)
    assert seen[3] is not seen[2] and sync.tv_online and not warnings(caplog)


def test_login_is_renewed_regularly(monkeypatch):
    monkeypatch.setattr(core, "AUTH_RENEW", 2)
    sync = make_sync()
    stop, seen = threading.Event(), []

    def get(session, *_args, **_kwargs):
        if len(seen) >= 5:
            stop.set()
            raise requests.ConnectionError()
        seen.append(session.auth)
        return response(GOOD)

    with patch.object(requests.Session, "get", autospec=True, side_effect=get), patch.object(stop, "wait"):
        sync._read(stop)
    assert [len({id(a) for a in seen[i:i + 2]}) for i in (0, 2)] == [1, 1] and seen[1] is not seen[2]


def test_debug_log_tells_connect(caplog):
    caplog.set_level(logging.DEBUG, logger=core.__name__)
    sync = make_sync()
    read(sync, [response(GOOD)])
    assert "TV verbunden, liefert 4 Zonen" in caplog.text


def warnings(caplog):
    return [r for r in caplog.records if r.name == core.__name__ and r.levelno == logging.WARNING]


@pytest.mark.parametrize("status", [401, 403])
def test_denied_access_warns_once(status, caplog):
    # Auch dann, wenn der TV vorher länger nicht erreichbar war.
    read(make_sync(), [requests.ConnectionError()] * 4 + [response({}, status)] * 5)
    assert len(warnings(caplog)) == 1


def test_denied_access_warns_again_after_success(caplog):
    # Nach dem Erfolg wird das erste 401 einmal mit frischer Anmeldung wiederholt (4 + 1 Antworten).
    denied = [response({}, 401)] * 3
    read(make_sync(), [*denied, response(GOOD), response({}, 401), *denied])
    assert len(warnings(caplog)) == 2


def polled_auths(sync, answers):
    """Lässt die Leseschleife laufen und gibt die Anmeldung jeder Abfrage zurück."""
    stop, seen, left = threading.Event(), [], list(answers)

    def get(session, *_args, **_kwargs):
        if not left:
            stop.set()
            raise requests.ConnectionError()
        seen.append(session.auth)
        return left.pop(0)

    with patch.object(requests.Session, "get", autospec=True, side_effect=get), patch.object(stop, "wait"):
        sync._read(stop)
    return seen


def test_lasting_401_is_retried_only_once():
    """Bleibt der Zugang gesperrt, nicht bei jeder Abfrage doppelt anfragen."""
    seen = polled_auths(make_sync(), [response(GOOD)] + [response({}, 401)] * 6)
    assert len(seen) == 7 and len({id(a) for a in seen}) == 2


def test_403_is_not_retried():
    seen = polled_auths(make_sync(), [response(GOOD)] + [response({}, 403)] * 3)
    assert len({id(a) for a in seen}) == 1


def test_401_is_logged_with_nonce(caplog):
    auth = core.HTTPDigestAuth("u", "k")
    auth.init_per_thread_state()
    auth._thread_local.last_nonce, auth._thread_local.nonce_count = "abc", 70000
    r = response({}, 401)
    r.headers["WWW-Authenticate"] = 'Digest realm="x", nonce="abc", qop="auth"'
    assert core._nonce_note(auth, r) == "nc=70000, Nonce des TV unverändert"
    r.headers["WWW-Authenticate"] = 'Digest realm="x", nonce="neu", qop="auth"'
    assert core._nonce_note(auth, r).endswith("neu")
    assert core._nonce_note(core.HTTPDigestAuth("u", "k"), response({}, 401)).endswith("fehlt")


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
    out = {}
    with patch.object(core, "wled_info", return_value={"count": 35}) as info:
        sync._layout(threading.Event(), out)
    assert len(out["pos"]) == expected
    assert info.called == asks_wled
