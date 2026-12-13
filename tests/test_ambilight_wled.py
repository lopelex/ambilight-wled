
from unittest.mock import patch
import pytest
from homeassistant.config_entries import SOURCE_USER
from pytest_homeassistant_custom_component.common import MockConfigEntry
from custom_components.ambilight_wled import core
D="ambilight_wled"
@pytest.fixture(autouse=True)
def en(enable_custom_integrations):
    yield
def test_math():
    tv={"layer1":{s:{str(i):{"r":b+i*10,"g":0,"b":0} for i in range(n)} for s,n,b in(("left",4,0),("top",8,100),("right",4,200),("bottom",0,0))}}
    z=core.zones_from_tv(tv)
    for p,c in z: assert abs(core.sample(z,p)[0]-c[0])<1e-9
    for p in range(51): assert 0<=core.sample(z,p)[0]<=230
    o={"leds_left":0,"leds_top":0,"leds_right":0,"leds_bottom":0,"reverse":False,"offset":0}
    a=core.led_positions(o,35); assert len(a)==35 and a==sorted(a)
    assert core.led_positions({**o,"reverse":True},35)==a[::-1]
    assert len(core.led_positions({**o,"leds_top":20,"offset":3},0))==20
async def test_flow(hass):
    M="custom_components.ambilight_wled.config_flow."
    with patch(M+"wled_info",return_value={"name":"w","mac":"aa","count":35}),patch(M+"pair_request",side_effect=[{"x":1},core.PairError("CONCURRENT_PAIRING"),{"x":2}]),patch(M+"pair_grant",side_effect=[core.PairError("401"),("u","k")]),patch.object(core.Sync,"start"):
        i={"tv_ip":"1.2.3.4","wled_ip":"1.2.3.5"}; F=hass.config_entries.flow
        r=await F.async_init(D,context={"source":SOURCE_USER}); r=await F.async_configure(r["flow_id"],i); assert r["step_id"]=="pin"
        r=await F.async_configure(r["flow_id"],{"pin":"1"}); assert r["errors"]=={"base":"pair_failed"}
        r=await F.async_configure(r["flow_id"],i); assert r["errors"]=={"base":"pair_busy"}
        r=await F.async_configure(r["flow_id"],i); r=await F.async_configure(r["flow_id"],{"pin":"2"}); assert r["type"]=="create_entry",r
        await hass.async_block_till_done()
        e=hass.config_entries.async_entries(D)[0]
        r=await hass.config_entries.options.async_init(e.entry_id); r=await hass.config_entries.options.async_configure(r["flow_id"],{"leds_left":0,"leds_top":35,"leds_right":0,"leds_bottom":0,"reverse":True,"offset":0,"brightness":80,"saturation":100,"gamma":1.0,"smoothing_ms":150}); assert r["type"]=="create_entry"
        await hass.async_block_till_done(); assert e.runtime_data.opts["leds_top"]==35
        assert await hass.config_entries.async_unload(e.entry_id)
