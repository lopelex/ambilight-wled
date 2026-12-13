"""Adressen nachträglich ändern."""
from unittest.mock import patch

import pytest
import requests
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ambilight_wled import core

FLOW = "custom_components.ambilight_wled.config_flow."
OLD = {"tv_ip": "1.1.1.1", "wled_ip": "1.1.1.2"}
OFFLINE = requests.ConnectionError()


@pytest.fixture
async def entry(hass, enable_custom_integrations):
    entry = MockConfigEntry(
        domain="ambilight_wled", unique_id="aa", data={**OLD, "user": "u", "key": "k"},
        options={"leds_total": 42})
    entry.add_to_hass(hass)
    with patch.object(core.Sync, "start"):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry
        await hass.config_entries.async_unload(entry.entry_id)


async def submit(hass, entry, new, wled=None, tv=None):
    with patch(FLOW + "wled_info", side_effect=[wled]) as info, patch(
        FLOW + "check_tv", side_effect=[tv]
    ) as check:
        form = await entry.start_reconfigure_flow(hass)
        assert form["step_id"] == "reconfigure"
        assert form["data_schema"]({}) == OLD  # bisherige Adressen sind vorausgefüllt
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {**OLD, **new})
        await hass.async_block_till_done()
    return result, info, check


async def test_both_addresses(hass, entry):
    new = {"tv_ip": "2.2.2.1", "wled_ip": " 2.2.2.2 "}
    result, _, check = await submit(hass, entry, new, wled={"mac": "aa"})
    assert result["reason"] == "reconfigure_successful"
    check.assert_called_once_with("2.2.2.1", "u", "k")
    assert entry.data == {"tv_ip": "2.2.2.1", "wled_ip": "2.2.2.2", "user": "u", "key": "k"}
    assert entry.options == {"leds_total": 42}
    # Die Integration wurde mit den neuen Adressen neu geladen.
    assert (entry.runtime_data.tv, entry.runtime_data.wled) == ("2.2.2.1", "2.2.2.2")


async def test_wled_only_does_not_need_tv(hass, entry):
    result, _, check = await submit(hass, entry, {"wled_ip": "2.2.2.2"}, wled={"mac": "aa"})
    assert result["reason"] == "reconfigure_successful"
    check.assert_not_called()


@pytest.mark.parametrize(("new", "answers", "errors"), [
    ({"wled_ip": "x"}, {"wled": OFFLINE}, {"wled_ip": "wled_connect"}),
    ({"wled_ip": "x"}, {"wled": {"mac": "bb"}}, {"wled_ip": "wled_other"}),
    ({"tv_ip": "x"}, {"tv": OFFLINE}, {"tv_ip": "tv_connect"}),
    ({"tv_ip": "x"}, {"tv": core.PairError("HTTP 401")}, {"tv_ip": "tv_denied"}),
])
async def test_errors_keep_old_addresses(hass, entry, new, answers, errors):
    result, _, _ = await submit(hass, entry, new, **answers)
    assert result["errors"] == errors
    assert {k: entry.data[k] for k in OLD} == OLD


@pytest.mark.parametrize(("status", "error"), [
    (200, None), (401, core.PairError), (403, core.PairError), (500, requests.HTTPError),
])
def test_check_tv(status, error):
    response = requests.Response()
    response.status_code = status
    with patch.object(requests.Session, "get", return_value=response):
        if error is None:
            core.check_tv("tv", "u", "k")
        else:
            with pytest.raises(error):
                core.check_tv("tv", "u", "k")
