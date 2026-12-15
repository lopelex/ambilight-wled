"""Konstanten."""
DOMAIN = "ambilight_wled"
CONF_TV, CONF_WLED, CONF_USER, CONF_KEY = "tv_ip", "wled_ip", "user", "key"
# Zuordnung aus der 2D-Ansicht, siehe core.expand(). Leer = automatisch.
CONF_SECTIONS = "sections"
FORM_OPTIONS = {
    "brightness": 100, "saturation": 100, "gamma": 1.0, "smoothing_ms": 80,
    "tv_fps": 30, "tv_requests": 2, "led_fps": 40,
}
# Zuordnung aus Version 0.1; gilt, solange die 2D-Ansicht nichts gespeichert hat.
LEGACY_OPTIONS = {
    "leds_total": 0,
    "leds_left": 0, "leds_top": 0, "leds_right": 0, "leds_bottom": 0,
    "reverse": False, "offset": 0,
}
OPTIONS = {CONF_SECTIONS: [], **LEGACY_OPTIONS, **FORM_OPTIONS}
