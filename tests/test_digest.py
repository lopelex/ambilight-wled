"""Gemeinsame Digest-Anmeldung gegen einen Server, der sich wie der TV verhält."""
import hashlib
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import pytest_socket
import requests
from requests.auth import HTTPDigestAuth
from requests.utils import parse_dict_header

from custom_components.ambilight_wled import core

USER, KEY, REALM = "u", "k", "XTV"


def md5(text):
    return hashlib.md5(text.encode()).hexdigest()


class FakeTv(BaseHTTPRequestHandler):
    """Eine Nonce für alle Verbindungen. Kommt ein Zählerstand doppelt, gilt das als Wiederholung:
    neue Nonce und 401. So hat sich der echte TV bei zwei Verbindungen verhalten."""

    lock = threading.Lock()
    nonce, seen, counter, rejected, refuse = "n0", set(), 0, 0, 0

    def log_message(self, *_args):
        pass

    def challenge(self):
        cls = type(self)
        cls.rejected += 1
        self.send_response(401)
        self.send_header("WWW-Authenticate", f'Digest realm="{REALM}", nonce="{cls.nonce}", qop="auth"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        cls = type(self)
        header = self.headers.get("Authorization", "")
        with cls.lock:
            if not header.startswith("Digest "):
                return self.challenge()
            a = parse_dict_header(header[len("Digest "):])
            if a.get("nonce") != cls.nonce:
                return self.challenge()
            if cls.refuse:  # lehnt einfach mal ab, ohne die Nonce zu wechseln
                cls.refuse -= 1
                cls.seen.add(a["nc"])
                return self.challenge()
            if a["nc"] in cls.seen:  # Wiederholung: neue Nonce
                cls.counter += 1
                cls.nonce, cls.seen = f"n{cls.counter}", set()
                return self.challenge()
            ha1, ha2 = md5(f"{USER}:{REALM}:{KEY}"), md5(f"GET:{a['uri']}")
            if a["response"] != md5(f"{ha1}:{a['nonce']}:{a['nc']}:{a['cnonce']}:auth:{ha2}"):
                return self.challenge()
            cls.seen.add(a["nc"])
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def tv():
    # Home Assistants Testumgebung sperrt Sockets; hier läuft nur ein Server auf 127.0.0.1.
    pytest_socket.enable_socket()
    FakeTv.nonce, FakeTv.seen, FakeTv.counter, FakeTv.rejected, FakeTv.refuse = "n0", set(), 0, 0, 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeTv)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/6/ambilight/processed"
    server.shutdown()
    server.server_close()
    pytest_socket.disable_socket(allow_unix_socket=True)


def hammer(url, make_auth, connections=3, each=40):
    """Mehrere Verbindungen fragen gleichzeitig ab; zählt die Antworten, die nicht 200 sind."""
    shared, bad, lock = make_auth(), [], threading.Lock()
    start = threading.Barrier(connections)

    def run():
        s = requests.Session()
        s.auth = shared
        start.wait()
        for _ in range(each):
            code = s.get(url, timeout=5).status_code
            if code != 200:
                with lock:
                    bad.append(code)

    threads = [threading.Thread(target=run) for _ in range(connections)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return bad


def test_separate_counters_get_rejected(tv):
    """So war es bisher: Jede Verbindung zählt selbst, der TV lehnt ab."""
    assert hammer(tv, lambda: HTTPDigestAuth(USER, KEY))


def test_shared_counter_is_accepted(tv):
    assert hammer(tv, lambda: core.SharedDigest(USER, KEY)) == []
    assert FakeTv.counter == 0  # der TV musste seine Nonce nie wechseln


def test_shared_digest_follows_new_nonce(tv):
    auth = core.SharedDigest(USER, KEY)
    s = requests.Session()
    s.auth = auth
    assert s.get(tv, timeout=5).status_code == 200
    FakeTv.nonce, FakeTv.seen = "anders", set()  # der TV wechselt von sich aus
    assert s.get(tv, timeout=5).status_code == 200
    assert "nc=1" in auth.note(requests.Response()) and "fehlt" in auth.note(requests.Response())


def test_401_retry_keeps_counting(tv):
    """Nach einem 401 mit gleicher Nonce geht der Zähler weiter, statt wieder bei 1 zu beginnen."""
    s = requests.Session()
    s.auth = core.SharedDigest(USER, KEY)
    for _ in range(5):
        assert s.get(tv, timeout=5).status_code == 200
    FakeTv.refuse = 1
    assert s.get(tv, timeout=5).status_code == 200  # die Wiederholung klappt
    assert FakeTv.counter == 0  # kein doppelter Zählerstand, die Nonce blieb
    assert s.get(tv, timeout=5).status_code == 200


def test_wrong_key_stays_401_without_loop(tv):
    s = requests.Session()
    s.auth = core.SharedDigest(USER, "falsch")
    before = FakeTv.rejected
    assert s.get(tv, timeout=5).status_code == 401
    assert FakeTv.rejected - before == 2  # ohne Anmeldung, dann einmal mit: kein Endlos-Wiederholen


def test_standalone_shared_counter_is_accepted(tv, tmp_path, monkeypatch):
    path = Path(__file__).parents[1] / "standalone" / "ambilight_wled.py"
    spec = importlib.util.spec_from_file_location("ambilight_standalone", path)
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    assert hammer(tv, lambda: app.SharedDigest(USER, KEY)) == []
