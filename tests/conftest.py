"""Home Assistant mit HTTP und WebSocket, aber ohne das große Frontend-Paket."""
import pytest
from homeassistant.setup import async_setup_component


@pytest.fixture
async def hass(hass):
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.update({"frontend", "panel_custom"})
    return hass
