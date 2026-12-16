"""Liest Ambilight-Farben vom TV (JointSPACE v6) und sendet sie per DDP an WLED."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import re
import secrets
import socket
import struct
import threading
import time
import types

import requests
from requests.auth import AuthBase, HTTPDigestAuth
from requests.cookies import extract_cookies_to_jar
from requests.utils import parse_dict_header
import urllib3

_LOGGER = logging.getLogger(__name__)
# Öffentlich bekannter JointSPACE-Schlüssel (auch in ha-philipsjs), kein persönliches Geheimnis.
SHARED_KEY = base64.b64decode(
    "ZmVay1EQVFOaZhwQ4Kv81ypLAZNczV9sG4KkseXWn1NEk6cXmPKO/MCa9sryslvLCFMnNe4Z4CPXzToowvhHvA=="
)
# Bildrand im Uhrzeigersinn ab unten links: (Startpunkt, Länge) bei 16:9.
SIDES = {"left": (0, 9), "top": (9, 16), "right": (25, 9), "bottom": (34, 16)}
PERIMETER = 50
BLACK_TIMEOUT = 60
IDENTIFY_SECONDS = 3
# Antwortet der TV mit 503 (überlastet), wird der Abfragetakt verdoppelt, höchstens einmal je
# THROTTLE_STEP Sekunden und bis zum Faktor THROTTLE_MAX. Nach THROTTLE_RECOVER Sekunden ohne 503
# wird er wieder halbiert, bis die eingestellte Bildrate erreicht ist.
THROTTLE_MAX = 8
THROTTLE_STEP = 1.0
THROTTLE_RECOVER = 30.0


class PairError(Exception):
    """Kopplung fehlgeschlagen."""


def _session() -> requests.Session:
    s = requests.Session()
    s.verify = False  # Der TV nutzt ein selbstsigniertes Zertifikat.
    return s


def _quiet() -> None:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def pair_request(tv: str) -> dict:
    """TV zeigt eine PIN an; sie gilt 30 Sekunden."""
    _quiet()
    dev = {
        "device_name": "Home Assistant", "device_os": "Linux", "type": "native",
        "id": secrets.token_hex(8), "app_id": "ambilight_wled", "app_name": "Ambilight WLED",
    }
    r = _session().post(
        f"https://{tv}:1926/6/pair/request", timeout=8,
        json={"access": {"scope": ["read", "write", "control"]}, "device": dev},
    ).json()
    if r.get("error_id") != "SUCCESS":
        raise PairError(r.get("error_id"))
    return {"device": dev, "key": r["auth_key"], "timestamp": r["timestamp"]}


def pair_grant(tv: str, state: dict, pin: str) -> tuple[str, str]:
    """PIN bestätigen, liefert die Zugangsdaten."""
    dev, ts = state["device"], state["timestamp"]
    sig = hmac.new(SHARED_KEY, f"{ts}{pin}".encode(), hashlib.sha1).digest()
    r = _session().post(
        f"https://{tv}:1926/6/pair/grant", timeout=8,
        auth=HTTPDigestAuth(dev["id"], state["key"]),
        json={"device": dev, "auth": {
            "auth_appId": "1", "pin": pin, "auth_timestamp": ts,
            "auth_signature": base64.b64encode(sig).decode()}},
    )
    if r.status_code != 200 or r.json().get("error_id") != "SUCCESS":
        raise PairError(f"HTTP {r.status_code}")
    return dev["id"], state["key"]


def check_tv(tv: str, user: str, key: str) -> None:
    """Prüft, ob der TV unter dieser Adresse die vorhandene Kopplung annimmt."""
    _quiet()
    r = _session().get(
        f"https://{tv}:1926/6/ambilight/processed", timeout=8, auth=HTTPDigestAuth(user, key))
    if r.status_code in (401, 403):
        raise PairError(f"HTTP {r.status_code}")
    r.raise_for_status()


def wled_info(host: str) -> dict:
    """Name, MAC und LED-Anzahl von WLED."""
    r = requests.get(f"http://{host}/json/info", timeout=5).json()
    return {"name": r["name"], "mac": r["mac"], "count": r["leds"]["count"]}


class SharedDigest(AuthBase):
    """Digest-Anmeldung für alle TV-Verbindungen gemeinsam.

    Der TV führt nur eine Nonce für alle Verbindungen. Zählt jede Verbindung selbst (nc), sieht er
    dieselben Zählerstände mehrfach, hält das für Wiederholungen, wechselt die Nonce und lehnt
    mit 401 ab. Hier zählen alle Verbindungen gemeinsam fortlaufend hoch.
    """

    def __init__(self, user: str, key: str) -> None:
        self._lock = threading.Lock()
        self._digest = HTTPDigestAuth(user, key)
        self.reset()

    def reset(self) -> None:
        """Vergisst Nonce und Zähler; die nächste Abfrage holt sich eine neue Nonce."""
        with self._lock:
            # requests hält den Zustand je Thread; hier soll er für alle Threads gelten.
            self._digest._thread_local = types.SimpleNamespace()
            self._digest.init_per_thread_state()

    @property
    def _state(self) -> types.SimpleNamespace:
        return self._digest._thread_local

    def _header(self, method: str, url: str) -> str | None:
        with self._lock:
            if not self._state.chal:
                return None
            return self._digest.build_digest_header(method, url)

    def __call__(self, r: requests.PreparedRequest) -> requests.PreparedRequest:
        if header := self._header(r.method, r.url):
            r.headers["Authorization"] = header
        r.register_hook("response", self._handle_401)
        return r

    def _handle_401(self, r: requests.Response, **kwargs) -> requests.Response:
        s_auth = r.headers.get("www-authenticate", "")
        if r.status_code != 401 or "digest" not in s_auth.lower() or getattr(r.request, "retried", False):
            return r
        chal = parse_dict_header(re.sub(r"digest ", "", s_auth, count=1, flags=re.IGNORECASE))
        with self._lock:
            old, nc = self._state.chal.get("nonce"), self._state.nonce_count
            self._state.chal = chal  # neue Nonce: build_digest_header beginnt wieder bei nc=1
        if old:  # beim allerersten Mal ist das normal
            _LOGGER.debug("TV verlangt neue Anmeldung (%s, bisher nc=%s)",
                          "neue Nonce" if chal.get("nonce") != old else "gleiche Nonce", nc)
        r.content  # Antwort lesen, damit die Verbindung frei wird
        r.close()
        prep = r.request.copy()
        prep.retried = True
        extract_cookies_to_jar(prep._cookies, r.request, r.raw)
        prep.prepare_cookies(prep._cookies)
        if header := self._header(prep.method, prep.url):
            prep.headers["Authorization"] = header
        retry = r.connection.send(prep, **kwargs)
        retry.history.append(r)
        retry.request = prep
        return retry

    def note(self, r: requests.Response) -> str:
        """Für das Debug-Log: Zählerstand und ob der TV bei seiner Nonce geblieben ist."""
        with self._lock:
            sent, nc = self._state.last_nonce, self._state.nonce_count
        m = re.search(r'nonce="([^"]*)"', r.headers.get("www-authenticate", ""))
        got = m.group(1) if m else None
        return f"nc={nc}, Nonce des TV {'fehlt' if not got else 'unverändert' if got == sent else 'neu'}"


def zones_from_tv(data: dict) -> list:
    """TV-Antwort -> sortierte Liste (Randposition, (r, g, b))."""
    layer, out = data["layer1"], []
    for side, (start, length) in SIDES.items():
        pix = layer.get(side) or {}
        for i in range(len(pix)):
            c = pix[str(i)]
            out.append((start + (i + 0.5) / len(pix) * length, (c["r"], c["g"], c["b"])))
    return out


def led_positions(opts: dict, count: int) -> list[float]:
    """Randposition jeder LED; ohne Angaben links -> oben -> rechts."""
    pos = []
    for side, (start, length) in SIDES.items():
        n = int(opts[f"leds_{side}"])
        pos += [start + (i + 0.5) / n * length for i in range(n)]
    if not pos:
        pos = [(i + 0.5) / count * 34 for i in range(count)]
    if opts["reverse"]:
        pos.reverse()
    k = int(opts["offset"]) % len(pos) if pos else 0
    return pos[k:] + pos[:k]


def expand(sections: list[dict]) -> list[float | None]:
    """Abschnitte in Streifenreihenfolge -> Randposition jeder LED (None = dunkel).

    Ein Abschnitt verteilt seine LEDs gleichmäßig von start nach end. end darf unter 0 oder
    über PERIMETER liegen; end < start läuft gegen den Uhrzeigersinn.
    """
    pos: list[float | None] = []
    for s in sections:
        n, start, end = s["leds"], s["start"], s["end"]
        if start is None:
            pos += [None] * n
        else:
            pos += [(start + (i + 0.5) / n * (end - start)) % PERIMETER for i in range(n)]
    return pos


def legacy_sections(opts: dict, count: int) -> list[dict]:
    """Zahlenfelder aus Version 0.1 als Abschnitte, mit denselben LED-Positionen."""
    out = [
        {"leds": int(opts[f"leds_{side}"]), "start": start, "end": start + length}
        for side, (start, length) in SIDES.items() if opts[f"leds_{side}"]
    ]
    if not out:
        total = int(opts["leds_total"]) or count
        out = [{"leds": total, "start": 0, "end": 34}] if total else []
    if opts["reverse"]:
        out = [{"leds": s["leds"], "start": s["end"], "end": s["start"]} for s in reversed(out)]
    # Verschobener Startpunkt: den Abschnitt an dieser Stelle teilen und den Anfang hinten anfügen.
    k = int(opts["offset"]) % sum(s["leds"] for s in out) if out else 0
    head, tail = [], []
    for s in out:
        m = min(k, s["leds"])
        mid = s["start"] + (s["end"] - s["start"]) * m / s["leds"]
        if m:
            tail.append({"leds": m, "start": s["start"], "end": mid})
        if m < s["leds"]:
            head.append({"leds": s["leds"] - m, "start": mid, "end": s["end"]})
        k -= m
    return head + tail


def ddp_packets(data: bytes, seq: int) -> tuple[list[bytes], int]:
    """Ein Bild als DDP-Pakete und die letzte benutzte Sequenznummer."""
    out = []
    for off in range(0, len(data), 1440):
        part = data[off:off + 1440]
        seq = seq % 15 + 1
        flags = 0x41 if off + 1440 >= len(data) else 0x40
        out.append(struct.pack("!BBBBIH", flags, seq, 0x0B, 1, off, len(part)) + part)
    return out, seq


def sample(zones: list, pos: float) -> list[float]:
    """Farbe an einer Randposition, weich zwischen den Nachbarzonen gemischt."""
    i = next((i for i, (p, _) in enumerate(zones) if p >= pos), None)
    if i is None:
        (p, c), (q, d) = zones[0], zones[-1]
        p += PERIMETER
    else:
        (p, c), (q, d) = zones[i], zones[i - 1]
        if i == 0:
            q -= PERIMETER
    t = (pos - q) / (p - q)
    return [d[k] + (c[k] - d[k]) * t for k in range(3)]


def adjust(c: list[float], opts: dict) -> list[float]:
    """Sättigung, Gamma und Helligkeit."""
    grey = 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    sat, bri = opts["saturation"] / 100, opts["brightness"] / 100
    return [
        min(255, 255 * (min(255, max(0, grey + (v - grey) * sat)) / 255) ** opts["gamma"] * bri)
        for v in c
    ]


class _Busy(Exception):
    """Der TV ist überlastet (HTTP 503): langsamer abfragen, aber nicht als Ausfall zählen."""


class _Reads:
    """Gemeinsamer Zustand der TV-Abfragen."""

    def __init__(self, connections: int) -> None:
        self.lock = threading.Lock()
        self.sent = self.shown = self.fails = self.frames = 0
        self.connections = connections
        self.limit = 3 * connections  # so viele Fehler am Stück gelten als "TV weg"
        self.denied = 0  # abgelehnte Abfragen am Stück; der TV lehnt auch mal einzeln ab
        self.since = time.monotonic()
        self.slowed = 0.0  # letzte Verdopplung des Abfragetakts
        self.calm = 0.0  # letztes 503 oder letzte Halbierung


class Sync:
    """Threads: TV lesen (eine oder mehrere Verbindungen) und LEDs senden."""

    def __init__(self, tv: str, wled: str, user: str, key: str, opts: dict) -> None:
        self.tv, self.wled, self.user, self.key, self.opts = tv, wled, user, key, opts
        self.tv_online = False
        self.fps = 0.0
        self.throttle = 1  # 1 = volle Abfragerate, 2 = halbe usw.
        self._zones: list | None = None
        self._stamp = self._lit = 0.0
        self._stop: threading.Event | None = None
        self._threads: list[threading.Thread] = []
        self._mark: tuple[bytes, float] | None = None  # Testbild und Ablaufzeit
        self._marker: threading.Thread | None = None
        self._mark_lock = threading.Lock()
        self._lock = threading.Lock()  # start() wartet auf ein noch laufendes stop()

    @property
    def running(self) -> bool:
        return self._stop is not None

    @property
    def colors(self) -> list:
        """Aktuelle TV-Farben; leer, wenn keine frischen da sind."""
        fresh = self.running and time.monotonic() - self._stamp < 1.5
        return (self._zones or []) if fresh else []

    def _marked(self) -> bytes | None:
        mark = self._mark
        return mark[0] if mark and time.monotonic() < mark[1] else None

    @property
    def _writing(self) -> bool:
        """Läuft _write und wird nicht gerade beendet?"""
        stop = self._stop
        return stop is not None and not stop.is_set()

    def identify(self, led: int, count: int) -> None:
        """Lässt kurz nur eine LED leuchten, auch bei ausgeschalteter Synchronisation."""
        data = bytearray(3 * max(count, led + 1))
        data[3 * led:3 * led + 3] = b"\xff\xff\xff"
        _LOGGER.debug("Test-LED %s leuchtet %s s", led, IDENTIFY_SECONDS)
        with self._mark_lock:
            self._mark = (bytes(data), time.monotonic() + IDENTIFY_SECONDS)
            if not self._writing and not (self._marker and self._marker.is_alive()):
                self._marker = threading.Thread(
                    target=self._send_mark, daemon=True, name="ambilight_wled_test")
                self._marker.start()

    def _send_mark(self) -> None:
        seq = 0
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            while True:
                with self._mark_lock:
                    data = self._marked()
                    if data is None or self._writing:  # Läuft die Synchronisation, sendet _write.
                        self._marker = None
                        return
                seq = self._send(sock, data, seq)
                time.sleep(0.1)

    def _send(self, sock: socket.socket, data: bytes, seq: int) -> int:
        packets, seq = ddp_packets(data, seq)
        try:
            for packet in packets:
                sock.sendto(packet, (self.wled, 4048))
        except OSError:
            pass  # Netz kurz weg, nächstes Bild versuchen
        return seq

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            _quiet()
            _LOGGER.debug(
                "Synchronisation startet: TV %s, WLED %s, %s Verbindung(en), %s TV-Abfragen/s, "
                "%s LED-Bilder/s", self.tv, self.wled, self.opts["tv_requests"], self.opts["tv_fps"],
                self.opts["led_fps"])
            self._stop = threading.Event()
            self._zones = None
            self._threads = [
                threading.Thread(target=f, args=(self._stop,), daemon=True, name=f"ambilight_wled_{n}")
                for n, f in (("tv", self._read), ("led", self._write))
            ]
            for t in self._threads:
                t.start()

    def stop(self) -> None:
        with self._lock:
            if self._stop is None:
                self._mark = None
                return
            with self._mark_lock:
                # Ab hier sendet identify() selbst; ein älteres Testbild verwerfen.
                self._stop.set()
                self._mark = None
            for t in self._threads:
                t.join(6)
            late = [t.name for t in self._threads if t.is_alive()]
            _LOGGER.debug("Synchronisation gestoppt%s", f", noch laufend: {late}" if late else "")
            self._stop, self.tv_online, self.fps, self.throttle = None, False, 0.0, 1

    def _read(self, stop: threading.Event) -> None:
        """Fragt den TV über mehrere Verbindungen zeitversetzt ab.

        Der TV schließt jede Verbindung nach der Antwort, darum kostet jede Abfrage einen neuen
        TLS-Aufbau. Mehrere gleichzeitige Abfragen holen trotzdem mehr Bilder pro Sekunde.
        """
        n = max(1, int(self.opts["tv_requests"]))
        interval = n / max(1, float(self.opts["tv_fps"]))
        reads = _Reads(n)
        auth = SharedDigest(self.user, self.key)
        workers = [
            threading.Thread(
                target=self._poll, args=(stop, reads, auth, i * interval / n, interval),
                daemon=True, name=f"ambilight_wled_tv{i}")
            for i in range(1, n)
        ]
        for t in workers:
            t.start()
        self._poll(stop, reads, auth, 0, interval)
        # stop() wartet höchstens 6 s auf diesen Thread; danach veröffentlicht niemand mehr etwas.
        end = time.monotonic() + 5
        for t in workers:
            t.join(max(0, end - time.monotonic()))

    def _poll(self, stop: threading.Event, reads: _Reads, auth: SharedDigest, delay: float,
              interval: float) -> None:
        s = _session()
        s.auth = auth  # wiederholt bei 401 selbst einmal, mit der Nonce aus der Antwort
        url = f"https://{self.tv}:1926/6/ambilight/processed"
        due = time.monotonic() + delay
        stop.wait(delay)
        while not stop.is_set():
            t = time.monotonic()
            with reads.lock:
                reads.sent += 1
                ticket = reads.sent
            try:
                r = s.get(url, timeout=(2, 2))
                if r.status_code == 401:
                    _LOGGER.debug("HTTP 401 auch nach neuer Anmeldung (%s)", auth.note(r))
                if r.status_code in (401, 403):
                    with reads.lock:
                        reads.denied += 1
                        # 403 ist eindeutig; ein einzelnes 401 kommt bei diesem TV auch mal so vor.
                        warn = reads.denied == (1 if r.status_code == 403 else reads.limit)
                    if warn:
                        _LOGGER.warning(
                            "TV lehnt den Zugang ab (HTTP %s). Falls das so bleibt, die "
                            "Integration löschen und neu koppeln", r.status_code)
                if r.status_code == 503:
                    self._slow_down(reads, stop)
                    raise _Busy
                r.raise_for_status()
                zones = zones_from_tv(r.json())
                if len(zones) < 2:
                    raise ValueError("keine Ambilight-Zonen")
                with reads.lock:
                    if stop.is_set():  # stop() hat schon aufgeräumt
                        return
                    reads.fails = reads.denied = 0
                    self._speed_up(reads)
                    # Eine ältere Abfrage, die erst jetzt ankommt, würde das Bild zurückspringen lassen.
                    if ticket > reads.shown:
                        now = time.monotonic()
                        if not self.tv_online or any(max(c) > 3 for _, c in zones):
                            self._lit = now
                        if not self.tv_online:
                            _LOGGER.debug("TV verbunden, liefert %s Zonen", len(zones))
                        self._zones, self._stamp, self.tv_online = zones, now, True
                        reads.shown, reads.frames = ticket, reads.frames + 1
            except _Busy:
                pass  # Der TV ist erreichbar; der langsamere Takt unten reicht.
            except (
                requests.RequestException, ValueError, KeyError, TypeError, AttributeError
            ) as err:
                with reads.lock:
                    if stop.is_set():
                        return
                    reads.fails += 1
                    fails = reads.fails
                    if fails == reads.limit:
                        _LOGGER.info("TV liefert keine Farben, versuche es weiter: %s", err)
                        self.tv_online = False
                # TV weg: jede Verbindung wartet n * 5 s, zusammen also etwa ein Versuch alle 5 s.
                stop.wait(5 * reads.connections if fails >= reads.limit else 0.1)
            with reads.lock:
                if not stop.is_set() and t - reads.since >= 10:
                    self.fps = round(reads.frames / (t - reads.since), 1)
                    _LOGGER.debug("%s Bilder/s vom TV, Drosselung 1/%s, %s Fehler am Stück",
                                  self.fps, self.throttle, reads.fails)
                    reads.frames, reads.since = 0, t
            # Fester Takt je Verbindung, damit die Verbindungen gegeneinander versetzt bleiben.
            # Ist eine Abfrage länger gelaufen, geht die nächste sofort los.
            now = time.monotonic()
            due = max(due + interval * self.throttle, now)
            stop.wait(max(0.001, due - now))

    def _slow_down(self, reads: _Reads, stop: threading.Event) -> None:
        """TV überlastet (HTTP 503): seltener abfragen."""
        with reads.lock:
            if stop.is_set():  # stop() hat die Drosselung schon zurückgesetzt
                return
            now = time.monotonic()
            reads.calm = now
            # Mehrere Verbindungen bekommen oft gleichzeitig 503; das zählt nur einmal.
            if self.throttle >= THROTTLE_MAX or now - reads.slowed < THROTTLE_STEP:
                return
            self.throttle, reads.slowed = self.throttle * 2, now
            throttle = self.throttle
        _LOGGER.info("TV ist überlastet (HTTP 503), frage nur noch mit 1/%s der Bildrate ab", throttle)

    def _speed_up(self, reads: _Reads) -> None:
        """Nach einer ruhigen Zeit wieder schneller abfragen. Aufruf mit reads.lock."""
        now = time.monotonic()
        if self.throttle > 1 and now - reads.calm >= THROTTLE_RECOVER:
            self.throttle, reads.calm = self.throttle // 2, now
            if self.throttle == 1:
                _LOGGER.info("TV antwortet wieder zuverlässig, volle Bildrate")

    def _layout(self, stop: threading.Event, out: dict) -> None:
        """Legt out["pos"] fest, die Randposition jeder LED (None = dunkel).

        Läuft neben _write, damit eine langsame WLED-Abfrage weder Testbilder noch die
        Synchronisation aufhält.
        """
        if self.opts["sections"]:
            pos = expand(self.opts["sections"])
            out["pos"] = pos
            # LEDs ohne Zuordnung schwarz mitsenden, sonst behalten sie ihre letzte Farbe.
            count = self._wled_count(stop)
            out["pos"] = pos + [None] * (count - len(pos))
            _LOGGER.debug("LED-Anordnung: %s zugeordnet, WLED hat %s", len(pos), count)
            return
        total = int(self.opts["leds_total"])
        if not total and not any(self.opts[f"leds_{s}"] for s in SIDES):
            total = self._wled_count(stop)
        out["pos"] = led_positions(self.opts, total)
        _LOGGER.debug("LED-Anordnung nach Seiten: %s LEDs", len(out["pos"]))

    def _wled_count(self, stop: threading.Event) -> int:
        while not stop.is_set():
            try:
                return int(wled_info(self.wled)["count"])
            except (requests.RequestException, ValueError, KeyError, TypeError) as err:
                _LOGGER.debug("WLED %s liefert keine LED-Anzahl (%s), neuer Versuch in 10 s", self.wled, err)
                stop.wait(10)
        return 0

    def _write(self, stop: threading.Event) -> None:
        layout: dict = {}
        threading.Thread(
            target=self._layout, args=(stop, layout), daemon=True, name="ambilight_wled_layout"
        ).start()
        seq, cur, last = 0, None, time.monotonic()
        idle = "Start"  # warum gerade nichts an WLED geht; None = es wird gesendet
        tau = self.opts["smoothing_ms"] / 1000
        step = 1 / max(1, float(self.opts["led_fps"]))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            while not stop.is_set():
                now = time.monotonic()
                zones, pos = self._zones, layout.get("pos")
                # Ohne frische Farben senden wir nichts; WLED kehrt dann zum normalen Licht zurück.
                fresh = zones and now - self._stamp < 1.5
                why = ("LED-Anordnung fehlt noch" if pos is None else
                       "keine frischen Farben vom TV" if not fresh else
                       f"Bild seit {BLACK_TIMEOUT} s schwarz" if now - self._lit >= BLACK_TIMEOUT else None)
                if why != idle and not self._marked():
                    if why is None:
                        _LOGGER.debug("Sende Farben an WLED")
                    elif idle is None:
                        _LOGGER.debug("Sende nichts mehr an WLED (%s), WLED zeigt wieder sein normales Licht", why)
                    idle = why
                if mark := self._marked():
                    seq, cur = self._send(sock, mark, seq), None
                elif why is None:
                    goal = [
                        [0, 0, 0] if p is None else adjust(sample(zones, p), self.opts) for p in pos
                    ]
                    a = 1 - math.exp(-(now - last) / tau) if tau > 0 else 1
                    cur = goal if cur is None else [
                        [x + (y - x) * a for x, y in zip(c, g)] for c, g in zip(cur, goal)
                    ]
                    seq = self._send(sock, bytes(round(v) for c in cur for v in c), seq)
                else:
                    cur = None
                last = now
                stop.wait(max(0.001, step - (time.monotonic() - now)))
