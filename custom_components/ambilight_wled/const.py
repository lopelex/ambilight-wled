"""Konstanten."""
DOMAIN = "ambilight_wled"
CONF_TV, CONF_WLED, CONF_USER, CONF_KEY = "tv_ip", "wled_ip", "user", "key"
OPTIONS = {
    "leds_total": 0,
    "leds_left": 0, "leds_top": 0, "leds_right": 0, "leds_bottom": 0,
    "reverse": False, "offset": 0,
    "brightness": 100, "saturation": 100, "gamma": 1.0, "smoothing_ms": 80,
}
