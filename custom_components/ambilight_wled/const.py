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
# Erlaubte Werte der Einstellungen: (Typ, Minimum, Maximum). Gilt für Zahnrad und Seitenleiste.
FORM_RANGES = {
    "brightness": (int, 1, 200), "saturation": (int, 0, 200), "gamma": (float, 0.5, 3.0),
    "smoothing_ms": (int, 0, 2000), "tv_fps": (int, 1, 60), "tv_requests": (int, 1, 4),
    "led_fps": (int, 10, 100),
}
OPTIONS = {CONF_SECTIONS: [], **LEGACY_OPTIONS, **FORM_OPTIONS}
