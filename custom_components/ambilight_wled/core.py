"""Liest Ambilight-Farben vom TV (JointSPACE v6) und sendet sie per DDP an WLED."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import secrets
import socket
import struct
import threading
import time

import requests
from requests.auth import HTTPDigestAuth
import urllib3

_LOGGER = logging.getLogger(__name__)
# Öffentlich bekannter JointSPACE-Schlüssel (auch in ha-philipsjs), kein persönliches Geheimnis.
SHARED_KEY = base64.b64decode(
    "ZmVay1EQVFOaZhwQ4Kv81ypLAZNczV9sG4KkseXWn1NEk6cXmPKO/MCa9sryslvLCFMnNe4Z4CPXzToowvhHvA=="
)
# Bildrand im Uhrzeigersinn ab unten links: (Startpunkt, Länge) bei 16:9.
SIDES = {"left": (0, 9), "top": (9, 16), "right": (25, 9), "bottom": (34, 16)}
PERIMETER = 50
TV_FPS, LED_FPS, BLACK_TIMEOUT = 20, 40, 60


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


class Sync:
    """Zwei Threads: TV lesen und LEDs senden."""

    def __init__(self, tv: str, wled: str, user: str, key: str, opts: dict) -> None:
        self.tv, self.wled, self.user, self.key, self.opts = tv, wled, user, key, opts
        self.tv_online = False
        self.fps = 0.0
        self._zones: list | None = None
        self._stamp = self._lit = 0.0
        self._stop: threading.Event | None = None
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()  # start() wartet auf ein noch laufendes stop()

    @property
    def running(self) -> bool:
        return self._stop is not None

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            _quiet()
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
                return
            self._stop.set()
            for t in self._threads:
                t.join(6)
            self._stop, self.tv_online, self.fps = None, False, 0.0

    def _read(self, stop: threading.Event) -> None:
        s = _session()
        s.auth = HTTPDigestAuth(self.user, self.key)
        url = f"https://{self.tv}:1926/6/ambilight/processed"
        fails = frames = 0
        denied = False
        since = time.monotonic()
        while not stop.is_set():
            t = time.monotonic()
            try:
                r = s.get(url, timeout=(2, 2))
                if r.status_code in (401, 403) and not denied:
                    denied = True
                    _LOGGER.warning(
                        "TV lehnt den Zugang ab (HTTP %s). Falls das so bleibt, die Integration "
                        "löschen und neu koppeln", r.status_code)
                r.raise_for_status()
                zones = zones_from_tv(r.json())
                if len(zones) < 2:
                    raise ValueError("keine Ambilight-Zonen")
                now = time.monotonic()
                if not self.tv_online or any(max(c) > 3 for _, c in zones):
                    self._lit = now
                self._zones, self._stamp, self.tv_online = zones, now, True
                fails, frames, denied = 0, frames + 1, False
            except (
                requests.RequestException, ValueError, KeyError, TypeError, AttributeError
            ) as err:
                fails += 1
                if fails == 3:
                    _LOGGER.info("TV liefert keine Farben, versuche es weiter: %s", err)
                    self.tv_online = False
                stop.wait(5 if fails >= 3 else 0.1)
            if t - since >= 10:
                self.fps, frames, since = round(frames / (t - since), 1), 0, t
            stop.wait(max(0.001, 1 / TV_FPS - (time.monotonic() - t)))

    def _positions(self, stop: threading.Event) -> list[float]:
        total = int(self.opts["leds_total"])
        if total or any(self.opts[f"leds_{s}"] for s in SIDES):
            return led_positions(self.opts, total)
        while not stop.is_set():
            try:
                return led_positions(self.opts, wled_info(self.wled)["count"])
            except (requests.RequestException, ValueError, KeyError):
                stop.wait(10)
        return []

    def _write(self, stop: threading.Event) -> None:
        pos = self._positions(stop)
        seq, cur, last = 0, None, time.monotonic()
        tau = self.opts["smoothing_ms"] / 1000
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            while not stop.is_set():
                now = time.monotonic()
                zones = self._zones
                # Ohne frische Farben senden wir nichts; WLED kehrt dann zum normalen Licht zurück.
                if zones and now - self._stamp < 1.5 and now - self._lit < BLACK_TIMEOUT:
                    goal = [adjust(sample(zones, p), self.opts) for p in pos]
                    a = 1 - math.exp(-(now - last) / tau) if tau > 0 else 1
                    cur = goal if cur is None else [
                        [x + (y - x) * a for x, y in zip(c, g)] for c, g in zip(cur, goal)
                    ]
                    data = bytes(round(v) for c in cur for v in c)
                    for off in range(0, len(data), 1440):
                        part = data[off:off + 1440]
                        seq = seq % 15 + 1
                        flags = 0x41 if off + 1440 >= len(data) else 0x40
                        try:
                            sock.sendto(
                                struct.pack("!BBBBIH", flags, seq, 0x0B, 1, off, len(part)) + part,
                                (self.wled, 4048),
                            )
                        except OSError:
                            break  # Netz kurz weg, nächstes Bild versuchen
                else:
                    cur = None
                last = now
                stop.wait(max(0.001, 1 / LED_FPS - (time.monotonic() - now)))
