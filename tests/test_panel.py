"""2D-Ansicht: Zuordnung, WebSocket-Befehle und Gleichlauf von Python und JavaScript."""
import json
import shutil
import struct
import subprocess
import time
from itertools import product
from unittest.mock import patch

import pytest
import requests
from homeassistant.components.frontend import DATA_PANELS
from homeassistant.helpers import entity_registry as er
from homeassistant.config_entries import ConfigEntryState
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ambilight_wled import core, panel
from custom_components.ambilight_wled.const import FORM_OPTIONS, FORM_RANGES, OPTIONS

U_SHAPE = [  # erste LED oben links, links runter, unten, rechts hoch
    {"leds": 10, "start": 9.0, "end": 0.0},
    {"leds": 16, "start": 0.0, "end": -16.0},
    {"leds": 10, "start": 34.0, "end": 25.0},
]
ZONES = [(1.0, (200, 0, 0)), (17.0, (0, 200, 0)), (30.0, (0, 0, 200)), (45.0, (90, 90, 90))]


def test_expand_matches_old_u_shape_settings():
    old = {**OPTIONS, "leds_left": 10, "leds_bottom": 16, "leds_right": 10, "reverse": True, "offset": 26}
    assert core.expand(U_SHAPE) == pytest.approx(core.led_positions(old, 0))


@pytest.mark.parametrize(("sides", "reverse", "offset", "total"), product(
    [(0, 0, 0, 0), (12, 11, 12, 0), (10, 0, 10, 16), (0, 35, 0, 0)], [False, True], [0, 5, 12, 40], [0, 20]))
def test_legacy_settings_keep_their_positions(sides, reverse, offset, total):
    opts = {**OPTIONS, "reverse": reverse, "offset": offset, "leds_total": total,
            **dict(zip(("leds_left", "leds_top", "leds_right", "leds_bottom"), sides))}
    expected = core.led_positions(opts, total or 35)
    assert core.expand(core.legacy_sections(opts, 35)) == pytest.approx(expected)


def test_legacy_without_known_count():
    assert core.legacy_sections({**OPTIONS, "offset": 3}, 0) == []


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js fehlt")
def test_javascript_matches_python():
    sections = [*U_SHAPE, {"leds": 3, "start": None, "end": None}, {"leds": 7, "start": 40.0, "end": 60.0}]
    positions = [p / 4 for p in range(200)]
    script = f"""
      import * as p from {json.dumps(panel.SCRIPT.as_uri())};
      const range = [...Array(400).keys()].map((i) => i / 8);
      console.log(JSON.stringify({{
        expand: p.expand({json.dumps(sections)}),
        sample: {json.dumps(positions)}.map((x) => p.sample({json.dumps(ZONES)}, x)),
        roundTrip: Math.max(...range.map((x) => Math.abs(p.nearest(...p.point(x, 40)) - x))),
        sums: Object.values(p.PRESETS).map((r) => [1, 2, 35, 144].map((n) => p.distribute(r, n).reduce((a, s) => a + s.leds, 0))),
        reversed: p.expand(p.reverse({json.dumps(sections)})),
        seam: p.move({{leds: 5, start: 0, end: 9}}, "start", 49),
      }}));"""
    out = json.loads(subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True).stdout)
    expected = core.expand(sections)
    for got, want in ((out["expand"], expected), (out["reversed"], expected[::-1])):
        assert [g is None for g in got] == [w is None for w in want]
        assert [g for g in got if g is not None] == pytest.approx([w for w in want if w is not None])
    for got, pos in zip(out["sample"], positions):
        assert got == pytest.approx(core.sample(ZONES, pos))
    assert out["roundTrip"] < 1e-9
    assert out["sums"] == [[1, 2, 35, 144]] * 4
    assert out["seam"] == {"leds": 5, "start": 49, "end": 59}


class FakeSocket:
    def __init__(self, *_args):
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def sendto(self, packet, _addr):
        self.sent.append(packet)


def make_sync(**opts):
    return core.Sync("tv", "wled", "u", "k", {**OPTIONS, **opts})


def run_write(sync, sock, until, wled):
    """Lässt _write laufen, bis until(gesendet) zutrifft."""
    stop = core.threading.Event()
    with patch.object(core.socket, "socket", return_value=sock), patch.object(
        core, "wled_info", side_effect=wled
    ):
        t = core.threading.Thread(target=sync._write, args=(stop,))
        t.start()
        end = time.monotonic() + 5
        while not until({p[10:] for p in sock.sent}) and time.monotonic() < end:
            time.sleep(0.01)
        stop.set()
        t.join(5)


@pytest.mark.parametrize(("wled", "dark"), [
    ([{"count": 5}], 3),  # dunkler Abschnitt plus 2 LEDs ohne Zuordnung
    ([{"count": 2}], 1),  # WLED meldet weniger: nichts abschneiden
])
def test_write_uses_sections_and_keeps_dark_leds_dark(wled, dark):
    sync = make_sync(sections=[{"leds": 2, "start": 0, "end": 1}, {"leds": 1, "start": None, "end": None}])
    sync._zones, sync._stamp = [(0.0, (9, 9, 9)), (25.0, (9, 9, 9))], time.monotonic()
    sync._lit = sync._stamp
    sock, frame = FakeSocket(), bytes([9] * 6 + [0] * 3 * dark)
    run_write(sync, sock, lambda sent: frame in sent, wled)
    assert frame in {p[10:] for p in sock.sent}


def test_write_does_not_wait_for_wled():
    """WLED antwortet nicht: zugeordnete LEDs leuchten trotzdem, die Anzahl wird später geholt."""
    sync = make_sync(sections=[{"leds": 2, "start": 0, "end": 1}])
    sync._zones, sync._stamp = [(0.0, (9, 9, 9)), (25.0, (9, 9, 9))], time.monotonic()
    sync._lit = sync._stamp
    sock, gate = FakeSocket(), core.threading.Event()

    def slow_info(_host):
        gate.wait(5)
        raise requests.ConnectionError()

    run_write(sync, sock, lambda sent: bytes([9] * 6) in sent, slow_info)
    gate.set()
    assert bytes([9] * 6) in {p[10:] for p in sock.sent}


def test_identify_while_wled_is_slow(monkeypatch):
    """Ein Testbild kommt sofort, auch wenn die LED-Anzahl noch aussteht."""
    sync, sock, gate = make_sync(sections=[{"leds": 4, "start": 0, "end": 9}]), FakeSocket(), core.threading.Event()
    sync._stop = core.threading.Event()  # gilt als laufende Synchronisation, _write sendet
    sync.identify(1, 4)

    def slow_info(_host):
        gate.wait(5)
        return {"count": 4}

    run_write(sync, sock, lambda sent: bool(sent), slow_info)
    gate.set()
    assert bytes([0] * 3 + [255] * 3 + [0] * 6) in {p[10:] for p in sock.sent}


@pytest.mark.parametrize("running", [False, True])
def test_identify_lights_only_one_led(running, monkeypatch):
    monkeypatch.setattr(core, "IDENTIFY_SECONDS", 0.15)
    sync, sock = make_sync(sections=[{"leds": 4, "start": 0, "end": 9}]), FakeSocket()
    with patch.object(core.socket, "socket", return_value=sock), patch.object(
        core.Sync, "_read", lambda _self, stop: stop.wait()
    ), patch.object(core, "wled_info", return_value={"count": 4}):
        if running:
            sync.start()
        sync.identify(2, 4)
        time.sleep(0.4)
        sent = len(sock.sent)
        time.sleep(0.15)
        sync.stop()
    assert sent and sent == len(sock.sent)  # hört nach Ablauf auf
    assert {p[10:] for p in sock.sent} == {bytes([0] * 6 + [255] * 3 + [0] * 3)}


def test_identify_while_stopping_is_not_lost(monkeypatch):
    monkeypatch.setattr(core, "IDENTIFY_SECONDS", 0.3)
    sync, sock = make_sync(sections=[{"leds": 4, "start": 0, "end": 9}]), FakeSocket()
    stopping, release = core.threading.Event(), core.threading.Event()

    def slow_read(_self, stop):
        stop.wait()
        stopping.set()
        release.wait(5)

    with patch.object(core.socket, "socket", return_value=sock), patch.object(
        core.Sync, "_read", slow_read
    ), patch.object(core, "wled_info", return_value={"count": 4}):
        sync.start()
        off = core.threading.Thread(target=sync.stop)
        off.start()
        assert stopping.wait(5)
        sync.identify(1, 4)  # stop() wartet noch auf den Lese-Thread
        time.sleep(0.15)
        release.set()
        off.join(5)
        time.sleep(0.3)
    assert bytes([0] * 3 + [255] * 3 + [0] * 6) in {p[10:] for p in sock.sent}


def test_ddp_packets_split_and_push():
    packets, seq = core.ddp_packets(bytes(3000), 14)
    heads = [struct.unpack("!BBBBIH", p[:10]) for p in packets]
    assert heads == [(0x40, 15, 11, 1, 0, 1440), (0x40, 1, 11, 1, 1440, 1440), (0x41, 2, 11, 1, 2880, 120)]
    assert seq == 2


@pytest.fixture
async def entry(hass, enable_custom_integrations):
    entry = MockConfigEntry(
        domain="ambilight_wled", title="Ambilight WLED", unique_id="aa",
        data={"tv_ip": "tv", "wled_ip": "wled", "user": "u", "key": "k"},
        options={"leds_top": 5, "reverse": True, "brightness": 70})
    entry.add_to_hass(hass)
    with patch.object(core.Sync, "start"), patch.object(panel, "wled_info", return_value={"count": 35}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry


def switch_id(hass, entry):
    return er.async_get(hass).async_get_entity_id("switch", "ambilight_wled", f"{entry.entry_id}_sync")


async def call(client, command, **data):
    await client.send_json_auto_id({"type": f"ambilight_wled/{command}", **data})
    return await client.receive_json()


async def test_layout_and_save(hass, entry, hass_ws_client):
    client = await hass_ws_client(hass)
    entry_id = entry.entry_id
    assert (await call(client, "entries"))["result"] == [{"entry_id": entry_id, "title": "Ambilight WLED (wled)"}]
    layout = (await call(client, "layout", entry_id=entry_id))["result"]
    assert {k: layout.pop(k) for k in ("switch", "settings", "ranges")} == {
        "switch": switch_id(hass, entry),
        "settings": {**FORM_OPTIONS, "brightness": 70},
        "ranges": {k: [low, high, kind is float] for k, (kind, low, high) in FORM_RANGES.items()},
    }
    assert layout == {"count": 35, "saved": False, "sections": [{"leds": 5, "start": 25, "end": 9}]}

    assert (await call(client, "save", entry_id=entry_id, sections=U_SHAPE))["success"]
    await hass.async_block_till_done()
    assert entry.options == {"brightness": 70, "sections": U_SHAPE}
    assert entry.runtime_data.opts["sections"] == U_SHAPE  # neu geladen
    assert "ambilight-wled" in hass.data[DATA_PANELS]
    layout = (await call(client, "layout", entry_id=entry_id))["result"]
    assert layout["saved"] and layout["sections"] == U_SHAPE

    # Das Zahnrad ändert die Zuordnung nicht.
    form = await hass.config_entries.options.async_init(entry_id)
    await hass.config_entries.options.async_configure(form["flow_id"], form["data_schema"]({"gamma": 2.0}))
    await hass.async_block_till_done()
    assert entry.options["sections"] == U_SHAPE and entry.options["gamma"] == 2.0


async def test_settings_from_panel(hass, entry, hass_ws_client):
    client = await hass_ws_client(hass)
    settings = {**FORM_OPTIONS, "brightness": 120, "gamma": 1.4, "tv_requests": 3}
    assert (await call(client, "settings", entry_id=entry.entry_id, settings=settings))["success"]
    await hass.async_block_till_done()
    assert entry.options == {"leds_top": 5, "reverse": True, **settings}  # Zuordnung bleibt
    assert entry.runtime_data.opts["tv_requests"] == 3  # neu geladen


@pytest.mark.parametrize("bad", [
    {"brightness": 0}, {"tv_requests": 5}, {"tv_fps": 2.5}, {"led_fps": True}, {"gamma": "1"},
    {"gamma": 4.0}, {"smoothing_ms": None},
])
async def test_settings_reject_invalid(hass, entry, hass_ws_client, bad):
    client = await hass_ws_client(hass)
    answer = await call(client, "settings", entry_id=entry.entry_id, settings={**FORM_OPTIONS, **bad})
    assert answer["error"]["code"] == "invalid_format"
    assert entry.options["brightness"] == 70


async def test_panel_switch_uses_the_entity(hass, entry):
    """Die Seite schaltet über die Entität, damit ihr Zustand einen Neustart übersteht."""
    sync = entry.runtime_data
    with patch.object(core.Sync, "stop") as stop:
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": switch_id(hass, entry)}, blocking=True)
    stop.assert_called_once()
    assert sync is entry.runtime_data


async def test_disabled_switch_is_not_offered(hass, enable_custom_integrations, hass_ws_client):
    entry = MockConfigEntry(
        domain="ambilight_wled", unique_id="aa", data={"tv_ip": "tv", "wled_ip": "wled", "user": "u", "key": "k"})
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "switch", "ambilight_wled", f"{entry.entry_id}_sync", config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER)
    with patch.object(core.Sync, "start"), patch.object(panel, "wled_info", return_value={"count": 35}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        client = await hass_ws_client(hass)
        assert (await call(client, "layout", entry_id=entry.entry_id))["result"]["switch"] is None


async def test_layout_with_wled_offline(hass, entry, hass_ws_client):
    client = await hass_ws_client(hass)
    with patch.object(panel, "wled_info", side_effect=requests.ConnectionError()):
        layout = (await call(client, "layout", entry_id=entry.entry_id))["result"]
    assert layout["count"] is None and layout["sections"]


@pytest.mark.parametrize("sections", [
    [], [{"leds": 0, "start": 0, "end": 9}], [{"leds": 5, "start": None, "end": 9}],
    [{"leds": 5, "start": 0, "end": 51}], [{"leds": 5, "start": 60, "end": 61}],
    [{"leds": 3000, "start": 0, "end": 9}] * 2, [{"leds": 5, "start": 10.3, "end": 60.31}],
])
async def test_save_rejects_invalid(hass, entry, hass_ws_client, sections):
    client = await hass_ws_client(hass)
    answer = await call(client, "save", entry_id=entry.entry_id, sections=sections)
    assert answer["error"]["code"] == "invalid_format"
    assert "sections" not in entry.options


async def test_full_length_with_rounding_is_accepted(hass, entry, hass_ws_client):
    client = await hass_ws_client(hass)
    # So lieferte die Oberfläche einen auf volle Länge gezogenen Abschnitt (Länge 50 + 7e-15).
    sections = [{"leds": 5, "start": 42.901392910514055, "end": 92.90139291051406}]
    assert (await call(client, "save", entry_id=entry.entry_id, sections=sections))["success"]


async def test_two_entries_start_together(hass, enable_custom_integrations):
    entries = [MockConfigEntry(
        domain="ambilight_wled", unique_id=mac, data={"tv_ip": "tv", "wled_ip": mac, "user": "u", "key": "k"})
        for mac in ("aa", "bb")]
    for e in entries:
        e.add_to_hass(hass)
    with patch.object(core.Sync, "start"):
        # So startet Home Assistant: alle Einträge der Integration gleichzeitig.
        assert await async_setup_component(hass, "ambilight_wled", {})
        await hass.async_block_till_done()
    assert [e.state for e in entries] == [ConfigEntryState.LOADED] * 2
    await hass.config_entries.async_remove(entries[0].entry_id)
    await hass.async_block_till_done()
    assert "ambilight-wled" in hass.data[DATA_PANELS]  # das zweite Gerät braucht die Seite noch
    await hass.config_entries.async_remove(entries[1].entry_id)
    await hass.async_block_till_done()
    assert "ambilight-wled" not in hass.data[DATA_PANELS]


async def test_subscribe_pushes_changes(hass, entry, hass_ws_client, freezer):
    """Die Integration schickt neue Farben von selbst; ohne Änderung kommt nichts."""
    client = await hass_ws_client(hass)
    sync = entry.runtime_data
    await client.send_json_auto_id({"type": "ambilight_wled/subscribe", "entry_id": entry.entry_id})
    sub = (await client.receive_json())["id"]
    first = await client.receive_json()
    assert first["id"] == sub and first["event"] == {
        "loaded": True, "running": False, "tv_online": False, "fps": 0.0, "zones": []}

    async def tick():
        freezer.tick(0.1)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    sync.tv_online, sync.fps = True, 28.5
    with patch.object(core.Sync, "colors", ZONES), patch.object(core.Sync, "running", True):
        await tick()
        event = (await client.receive_json())["event"]
        assert event == {"loaded": True, "running": True, "tv_online": True, "fps": 28.5,
                         "zones": json.loads(json.dumps(ZONES))}
        await tick()  # nichts geändert: keine Nachricht
        await client.send_json_auto_id({"type": "ping"})
        assert (await client.receive_json())["type"] == "pong"

    # Während die Integration neu lädt
    await hass.config_entries.async_unload(entry.entry_id)
    await tick()
    assert (await client.receive_json())["event"] == {"loaded": False}

    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": sub})
    assert (await client.receive_json())["success"]
    await tick()
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"  # nach dem Abmelden kommt nichts mehr


async def test_identify(hass, entry, hass_ws_client):
    client = await hass_ws_client(hass)
    with patch.object(entry.runtime_data, "identify") as identify:
        assert (await call(client, "identify", entry_id=entry.entry_id, led=3, count=35))["success"]
    identify.assert_called_once_with(3, 35)
    assert (await call(client, "subscribe", entry_id="x"))["error"]["code"] == "not_found"


async def test_commands_need_admin(hass, entry, hass_ws_client, hass_read_only_access_token):
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for command, data in (("entries", {}), ("layout", {"entry_id": entry.entry_id}),
                          ("subscribe", {"entry_id": entry.entry_id}),
                          ("save", {"entry_id": entry.entry_id, "sections": U_SHAPE}),
                          ("settings", {"entry_id": entry.entry_id, "settings": FORM_OPTIONS}),
                          ("identify", {"entry_id": entry.entry_id, "led": 0, "count": 1})):
        assert (await call(client, command, **data))["error"]["code"] == "unauthorized"


async def test_script_is_served_and_panel_removed(hass, entry, hass_client):
    config = hass.data[DATA_PANELS]["ambilight-wled"]
    assert config.require_admin
    client = await hass_client()
    response = await client.get(config.config["_panel_custom"]["module_url"])
    assert response.status == 200 and "ambilight-wled-panel" in await response.text()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert "ambilight-wled" not in hass.data[DATA_PANELS]
