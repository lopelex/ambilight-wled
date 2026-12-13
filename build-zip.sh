#!/bin/sh
# Baut ambilight_wled.zip zum Entpacken nach /config in Home Assistant (nur eingecheckter Stand).
cd "$(dirname "$0")" && git archive --format=zip -o ambilight_wled.zip HEAD custom_components && echo "ambilight_wled.zip erstellt"
