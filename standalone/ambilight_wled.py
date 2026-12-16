#!/usr/bin/env python3
"""Überträgt Philips-Ambilight-Farben (JointSPACE v6) per DDP direkt an WLED.

  python3 ambilight_wled.py pair    TV koppeln (PIN erscheint am TV, 30 s gültig)
  python3 ambilight_wled.py test    Testfarben: links rot, oben grün, rechts blau, unten weiß,
                                    die erste LED des Streifens blinkt gelb
  python3 ambilight_wled.py run     Synchronisation starten
"""
import base64, hashlib, hmac, json, os, re, secrets, signal, socket, struct, sys, threading, time, types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
import urllib3
from requests.auth import AuthBase, HTTPDigestAuth
from requests.cookies import extract_cookies_to_jar
from requests.utils import parse_dict_header

urllib3.disable_warnings()  # Der TV nutzt ein selbstsigniertes Zertifikat.

DIR = Path(os.environ.get("AMBILIGHT_DIR", Path(__file__).resolve().parent))
CONFIG, CREDS = DIR / "config.json", DIR / "credentials.json"
# Öffentlich bekannter JointSPACE-Schlüssel (auch in ha-philipsjs), kein persönliches Geheimnis.
SHARED_KEY = base64.b64decode(
    "ZmVay1EQVFOaZhwQ4Kv81ypLAZNczV9sG4KkseXWn1NEk6cXmPKO/MCa9sryslvLCFMnNe4Z4CPXzToowvhHvA==")

DEFAULTS = {
    "layout": [{"side": "all", "leds": 0}],
    "tv_fps": 30, "tv_requests": 2, "led_fps": 40, "smoothing_ms": 80,
    "brightness": 1.0, "saturation": 1.0, "gamma": 1.0,
    "black_timeout_s": 60, "control_port": 0,
}
# Rand des Bildes im Uhrzeigersinn ab unten links: (Startpunkt, Länge) bei 16:9.
SIDES = {"left": (0, 9), "top": (9, 16), "right": (25, 9), "bottom": (34, 16), "all": (0, 34)}
PERIMETER = 50


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def load_config():
    cfg = {**DEFAULTS, **json.loads(CONFIG.read_text(encoding="utf-8"))}
    for part in cfg["layout"]:
        if part["side"] not in SIDES:
            sys.exit(f"Unbekannte Seite in config.json: {part['side']} (erlaubt: {', '.join(SIDES)})")
    return cfg


# ---------------------------------------------------------------- Fernseher
def pair(cfg):
    base = f"https://{cfg['tv_ip']}:1926/6/pair/"
    dev = {"device_name": "Ambilight WLED", "device_os": "Linux", "type": "native",
           "id": secrets.token_hex(8), "app_id": "ambilight_wled", "app_name": "Ambilight WLED"}
    r = requests.post(base + "request", verify=False, timeout=8, json={
        "access": {"scope": ["read", "write", "control"]}, "device": dev}).json()
    if r.get("error_id") != "SUCCESS":
        sys.exit(f"TV lehnt die Anfrage ab: {r.get('error_id')} - 30 Sekunden warten und erneut versuchen.")
    pin = input("PIN vom Fernseher (30 s gültig): ").strip()
    sig = hmac.new(SHARED_KEY, f"{r['timestamp']}{pin}".encode(), hashlib.sha1).digest()
    g = requests.post(base + "grant", verify=False, timeout=8, auth=HTTPDigestAuth(dev["id"], r["auth_key"]), json={
        "device": dev, "auth": {"auth_appId": "1", "pin": pin, "auth_timestamp": r["timestamp"],
                                "auth_signature": base64.b64encode(sig).decode()}})
    if g.status_code != 200 or g.json().get("error_id") != "SUCCESS":
        sys.exit(f"Kopplung fehlgeschlagen (HTTP {g.status_code} {g.text.strip()}). Bitte neu starten.")
    fd = os.open(CREDS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"user": dev["id"], "key": r["auth_key"]}, f)
    print("Gekoppelt.")


def zones_from_tv(data):
    """TV-Antwort -> sortierte Liste (Position auf dem Rand, (r, g, b))."""
    layer, out = data["layer1"], []
    for side in ("left", "top", "right", "bottom"):
        pix = layer.get(side) or {}
        start, length = SIDES[side]
        for i in range(len(pix)):
            c = pix[str(i)]
            out.append((start + (i + .5) / len(pix) * length, (c["r"], c["g"], c["b"])))
    return out


# ---------------------------------------------------------------- Farben
def led_positions(layout):
    pos = []
    for part in layout:
        start, length = SIDES[part["side"]]
        n = part["leds"]
        p = [start + (i + .5) / n * length for i in range(n)]
        pos += p[::-1] if part.get("reverse") else p
    return pos


def sample(zones, pos):
    """Farbe an einer Randposition, weich zwischen den beiden Nachbarzonen gemischt."""
    for i, (p, c) in enumerate(zones):
        if p >= pos:
            break
    else:
        i, (p, c) = 0, (zones[0][0] + PERIMETER, zones[0][1])
    q, d = zones[i - 1]
    if q > p:
        q -= PERIMETER
        if pos > p:
            pos -= PERIMETER
    t = (pos - q) / (p - q) if p != q else 0
    return [d[k] + (c[k] - d[k]) * t for k in range(3)]


def adjust(c, cfg):
    grey = .299 * c[0] + .587 * c[1] + .114 * c[2]
    out = []
    for v in c:
        v = min(255, max(0, grey + (v - grey) * cfg["saturation"]))
        out.append(min(255, 255 * (v / 255) ** cfg["gamma"] * cfg["brightness"]))
    return out


# ---------------------------------------------------------------- WLED
class Wled:
    def __init__(self, host, port=4048):
        self.addr, self.seq = (host, port), 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(self, leds):
        data = bytes(round(v) for c in leds for v in c)
        for off in range(0, len(data), 1440):
            part = data[off:off + 1440]
            self.seq = self.seq % 15 + 1
            last = off + 1440 >= len(data)
            head = struct.pack("!BBBBIH", 0x41 if last else 0x40, self.seq, 0x0B, 1, off, len(part))
            try:
                self.sock.sendto(head + part, self.addr)
            except OSError:
                pass  # WLAN kurz weg: nächstes Bild versuchen


def prepare(cfg):
    layout, count, waiting = cfg["layout"], None, False
    need_count = any(not part["leds"] for part in layout)
    if need_count and len(layout) > 1:
        sys.exit("Bitte in config.json für jeden Abschnitt die LED-Anzahl (leds) eintragen.")
    while count is None:
        try:
            count = requests.get(f"http://{cfg['wled_ip']}/json/info", timeout=5).json()["leds"]["count"]
        except (requests.RequestException, ValueError, KeyError, TypeError):
            if not need_count:
                log("WLED antwortet gerade nicht, nutze die LED-Anzahl aus config.json.")
                break
            if not waiting:
                log("WLED antwortet gerade nicht, warte darauf (die LED-Anzahl wird gebraucht).")
                waiting = True
            time.sleep(5)
    if need_count:
        layout[0]["leds"] = count
    total = sum(p["leds"] for p in cfg["layout"])
    if count is not None and total != count:
        log(f"Achtung: config.json hat {total} LEDs, WLED meldet {count}.")
    return led_positions(cfg["layout"])


# ---------------------------------------------------------------- Betrieb
class SharedDigest(AuthBase):
    """Digest-Anmeldung für alle TV-Verbindungen gemeinsam.

    Der TV führt nur eine Nonce für alle Verbindungen. Zählt jede Verbindung selbst (nc), sieht er
    dieselben Zählerstände mehrfach, wechselt die Nonce und lehnt mit 401 ab. Hier zählen alle
    Verbindungen gemeinsam fortlaufend hoch.
    """

    def __init__(self, user, key):
        self.lock, self.digest = threading.Lock(), HTTPDigestAuth(user, key)
        self.reset()

    def reset(self):
        with self.lock:  # requests hält den Zustand je Thread; hier gilt er für alle
            self.digest._thread_local = types.SimpleNamespace()
            self.digest.init_per_thread_state()

    def header(self, method, url):
        with self.lock:
            if self.digest._thread_local.chal:
                return self.digest.build_digest_header(method, url)

    def __call__(self, r):
        if h := self.header(r.method, r.url):
            r.headers["Authorization"] = h
        r.register_hook("response", self.handle_401)
        return r

    def handle_401(self, r, **kwargs):
        s_auth = r.headers.get("www-authenticate", "")
        if r.status_code != 401 or "digest" not in s_auth.lower() or getattr(r.request, "retried", False):
            return r
        with self.lock:
            self.digest._thread_local.chal = parse_dict_header(
                re.sub(r"digest ", "", s_auth, count=1, flags=re.IGNORECASE))
        r.content
        r.close()
        prep = r.request.copy()
        prep.retried = True
        extract_cookies_to_jar(prep._cookies, r.request, r.raw)
        prep.prepare_cookies(prep._cookies)
        if h := self.header(prep.method, prep.url):
            prep.headers["Authorization"] = h
        retry = r.connection.send(prep, **kwargs)
        retry.history.append(r)
        retry.request = prep
        return retry


class Busy(Exception):
    """Der TV ist überlastet (HTTP 503): langsamer abfragen, aber nicht als Ausfall zählen."""


class Sync:
    def __init__(self, cfg):
        self.cfg, self.enabled = cfg, True
        self.zones, self.stamp, self.lit = None, 0, 0
        self.frames = self.fps = 0

    def read_tv(self):
        """Mehrere Verbindungen zeitversetzt: Der TV baut für jede Abfrage TLS neu auf (~50 ms)."""
        n = max(1, int(self.cfg["tv_requests"]))
        interval = n / max(1, self.cfg["tv_fps"])
        self.lock, self.sent, self.shown, self.fails, self.online = threading.Lock(), 0, 0, 0, None
        # Drosselung bei HTTP 503: Takt verdoppeln (höchstens 1x/s, bis 8x), nach 30 s Ruhe halbieren.
        self.throttle, self.slowed, self.calm = 1, 0.0, 0.0
        self.t_log = self.t0 = time.monotonic()
        cred = json.loads(CREDS.read_text())
        self.auth = SharedDigest(cred["user"], cred["key"])
        for i in range(1, n):
            threading.Thread(target=self.poll, args=(i * interval / n, interval, n), daemon=True).start()
        self.poll(0, interval, n)

    def poll(self, delay, interval, n):
        url = f"https://{self.cfg['tv_ip']}:1926/6/ambilight/processed"
        s = requests.Session()
        s.verify, s.auth = False, self.auth  # wiederholt bei 401 selbst einmal

        def next_slot():  # nächster eigener Takt, damit die Verbindungen versetzt bleiben
            k = -((self.t0 + delay - time.monotonic()) // interval)
            return self.t0 + delay + max(0, k) * interval

        due = next_slot()
        time.sleep(max(0, due - time.monotonic()))
        while True:
            if not self.enabled:
                time.sleep(.3)
                if self.enabled:
                    due = next_slot()
                    time.sleep(max(0, due - time.monotonic()))
                continue
            t = time.monotonic()
            with self.lock:
                self.sent += 1
                ticket = self.sent
            try:
                r = s.get(url, timeout=(2, 2))
                if r.status_code == 503:
                    self.slow_down()
                    raise Busy
                r.raise_for_status()
                zones = zones_from_tv(r.json())
                if not zones:
                    raise ValueError("keine Ambilight-Zonen")
                with self.lock:
                    self.fails = 0
                    now = time.monotonic()
                    if self.throttle > 1 and now - self.calm >= 30:
                        self.throttle, self.calm = self.throttle // 2, now
                        if self.throttle == 1:
                            log("TV antwortet wieder zuverlässig, volle Bildrate.")
                    if ticket > self.shown:  # ältere, verspätete Antworten verwerfen
                        now = time.monotonic()
                        if any(max(c) > 3 for _, c in zones) or not self.online:
                            self.lit = now
                        self.zones, self.stamp, self.shown = zones, now, ticket
                        self.frames += 1
                        if not self.online:
                            log("TV verbunden, Synchronisation läuft.")
                            self.online = True
            except Busy:
                pass  # Der TV ist erreichbar; der langsamere Takt unten reicht.
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
                with self.lock:
                    self.fails += 1
                    fails = self.fails
                    if fails == 3 * n and self.online is not False:
                        log(f"TV liefert keine Farben ({type(e).__name__}: {e}). Versuche es weiter.")
                        self.online = False
                # TV weg: jede Verbindung wartet n * 5 s, zusammen etwa ein Versuch alle 5 s.
                time.sleep(5 * n if fails >= 3 * n else .1)
            with self.lock:
                if t - self.t_log >= 10:
                    self.fps, self.frames, self.t_log = self.frames / (t - self.t_log), 0, t
            now = time.monotonic()
            due = max(due + interval * self.throttle, now)  # länger gelaufen: sofort weiter
            time.sleep(max(0, due - now))

    def slow_down(self):
        """TV überlastet (HTTP 503): seltener abfragen."""
        with self.lock:
            now = self.calm = time.monotonic()
            # Mehrere Verbindungen bekommen oft gleichzeitig 503; das zählt nur einmal.
            if self.throttle >= 8 or now - self.slowed < 1:
                return
            self.throttle, self.slowed = self.throttle * 2, now
            log(f"TV ist überlastet (HTTP 503), frage nur noch mit 1/{self.throttle} der Bildrate ab.")

    def active(self):
        now = time.monotonic()
        # Ohne neue Daten senden wir nichts: WLED kehrt dann selbst zum normalen Zustand zurück.
        return (self.enabled and self.zones is not None and now - self.stamp < 1.5
                and now - self.lit < self.cfg["black_timeout_s"])

    def run(self, seconds=None):
        cfg, pos, wled = self.cfg, prepare(self.cfg), Wled(self.cfg["wled_ip"])
        threading.Thread(target=self.read_tv, daemon=True).start()
        if cfg["control_port"]:
            serve(self, cfg["control_port"])
        step, cur, last = 1 / cfg["led_fps"], None, time.monotonic()
        end = last + seconds if seconds else None
        while end is None or last < end:
            now = time.monotonic()
            if self.active():
                zones = self.zones
                goal = [adjust(sample(zones, p), cfg) for p in pos]
                tau = cfg["smoothing_ms"] / 1000
                a = 1 - 2.718281828 ** (-(now - last) / tau) if tau > 0 else 1
                cur = goal if cur is None else [
                    [x + (y - x) * a for x, y in zip(c, g)] for c, g in zip(cur, goal)]
                wled.send(cur)
            else:
                cur = None
            last = now
            time.sleep(max(0, step - (time.monotonic() - now)))


def serve(sync, port):
    """Kleiner Schalter für Home Assistant: GET /status, POST /on, POST /off (ohne Passwort, nur LAN)."""
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code=200):
            body = json.dumps({"enabled": sync.enabled, "active": sync.active(), "tv_fps": round(sync.fps, 1)}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(200 if self.path == "/status" else 404)

        def do_POST(self):
            if self.path not in ("/on", "/off"):
                return self.reply(404)
            sync.enabled = self.path == "/on"
            log("Synchronisation", "ein" if sync.enabled else "aus")
            self.reply()

        def log_message(self, *a):
            pass

    threading.Thread(target=ThreadingHTTPServer(("", port), Handler).serve_forever, daemon=True).start()
    log(f"Steuerung auf Port {port}")


def test(cfg, seconds=20):
    pos, wled = prepare(cfg), Wled(cfg["wled_ip"])
    colour = {"left": (160, 0, 0), "top": (0, 160, 0), "right": (0, 0, 160), "bottom": (90, 90, 90)}
    leds = [next(colour[s] for s in colour if SIDES[s][0] <= p < sum(SIDES[s])) for p in pos]
    print("links=rot, oben=grün, rechts=blau, unten=weiß, erste LED blinkt gelb")
    for i in range(seconds * 10):
        wled.send([(200, 160, 0) if i % 10 < 5 else (0, 0, 0)] + leds[1:])
        time.sleep(.1)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd not in ("pair", "test", "run"):
        sys.exit(__doc__)
    cfg = load_config()
    if cmd == "pair":
        return pair(cfg)
    if cmd == "test":
        return test(cfg)
    if not CREDS.exists():
        sys.exit("Noch nicht gekoppelt. Zuerst: python3 ambilight_wled.py pair")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    Sync(cfg).run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
