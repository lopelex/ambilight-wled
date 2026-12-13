"""Start des eigenständigen Programms, ohne echtes WLED."""
import importlib.util
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import requests

PATH = Path(__file__).parents[1] / "standalone" / "ambilight_wled.py"
OFFLINE = requests.ConnectionError()


@pytest.fixture
def app():
    spec = importlib.util.spec_from_file_location("ambilight_standalone", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with patch.object(module.time, "sleep") as module.sleep:
        yield module


def config(*layout):
    return {"wled_ip": "wled", "layout": [{"side": s, "leds": n} for s, n in layout]}


def info(count):
    return Mock(json=lambda: {"leds": {"count": count}})


def test_waits_for_wled_when_count_is_needed(app, capsys):
    with patch.object(requests, "get", side_effect=[OFFLINE, OFFLINE, info(35)]):
        assert len(app.prepare(config(("all", 0)))) == 35
    assert app.sleep.call_count == 2
    assert capsys.readouterr().out.count("WLED") == 1  # nur einmal melden


def test_starts_without_wled_when_count_is_configured(app):
    with patch.object(requests, "get", side_effect=[OFFLINE]):
        assert len(app.prepare(config(("left", 5), ("top", 10)))) == 15
    app.sleep.assert_not_called()


def test_missing_count_in_several_sections_is_a_config_error(app):
    with patch.object(requests, "get") as get, pytest.raises(SystemExit):
        app.prepare(config(("left", 5), ("top", 0)))
    get.assert_not_called()
