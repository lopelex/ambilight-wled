# Ambilight WLED

Überträgt die Ambilight-Farben eines Philips-TVs in Echtzeit auf einen adressierbaren LED-Streifen mit WLED.
Läuft lokal als Home-Assistant-Integration, ohne Cloud, Hue Bridge oder AmbiScape.

![Ambilight WLED im Einsatz: der LED-Streifen hinter dem TV-Möbel folgt den Ambilight-Farben](docs/demo.png)

    TV (JointSPACE v6, HTTPS 1926)  ->  Home Assistant  ->  WLED (DDP, UDP 4048)

Getestet mit einem Philips 55PML9308/12 (API 6.1, Linux) und WLED 16.0.1 auf einem ESP32.

## Installation in Home Assistant

Benötigt Home Assistant 2024.12 oder neuer.

### Über HACS

1. HACS öffnen, oben rechts im Drei-Punkte-Menü *Benutzerdefinierte Repositories* wählen.
2. `https://github.com/lopelex/ambilight-wled` mit dem Typ *Integration* hinzufügen.
3. **Ambilight WLED** herunterladen und Home Assistant neu starten.

### Von Hand

`custom_components/ambilight_wled` nach `/config/custom_components/` in Home Assistant kopieren und neu starten.
`./build-zip.sh` baut dafür ein ZIP aus dem letzten Commit.

### Einrichten

1. TV einschalten, dann *Einstellungen > Geräte & Dienste > Integration hinzufügen > Ambilight WLED*.
2. IP-Adressen eingeben und die PIN vom TV innerhalb von 30 Sekunden bestätigen.

Der Schalter **Synchronisation** startet und stoppt die Übertragung. Liefert der TV keine Farben,
kehrt WLED von selbst zum normalen Licht zurück.

Hat sich eine IP-Adresse geändert: bei der Integration im Drei-Punkte-Menü *Neu konfigurieren* wählen.
Kopplung und Streifeneinstellungen bleiben erhalten.

## Streifen einstellen

In der Seitenleiste unter **Ambilight WLED** (nur für Administratoren), von vorn auf den TV gesehen:

1. Vorlage wählen, zum Beispiel *Links, unten, rechts*. Die LED-Anzahl kommt aus WLED.
2. Sitzt die erste LED (eingekreist) auf der falschen Seite: *Streifenrichtung umkehren*.
3. LEDs je Abschnitt anpassen und die Griffe am Bildrand dorthin ziehen, wo der Streifen klebt.
   Eine angetippte LED leuchtet am Streifen 3 Sekunden weiß, alle anderen sind so lange aus.
4. *Übernehmen*.

Abschnitte können auch *dunkel* bleiben, etwa für LEDs hinter dem Standfuß. Solange nichts gespeichert ist,
läuft der ganze Streifen von links über oben nach rechts. Einstellungen aus Version 0.1 gelten weiter.
Unten hat der TV meist keine Zonen, dort wird zwischen rechts und links gemischt.

Oben auf der Seite lässt sich die Synchronisation ein- und ausschalten. Darunter zeigt sie, ob der TV
verbunden ist und wie viele Bilder pro Sekunde ankommen. Helligkeit, Sättigung, Gamma, Glättung und Bildraten
stehen unten auf der Seite und weiterhin unter dem Zahnrad der Integration.
Seite, Einrichtung und Schalter erscheinen auf Deutsch oder Englisch, je nach Sprache in Home Assistant.

Der TV baut für jede Abfrage eine neue verschlüsselte Verbindung auf und braucht dafür gut 50 ms.
Eine einzelne Verbindung schafft so nur etwa 18 Bilder pro Sekunde. Darum laufen standardmäßig
2 Abfragen zeitversetzt (*Gleichzeitige TV-Abfragen*), das ergibt rund 30 Bilder pro Sekunde
(*TV-Abfragen pro Sekunde*, Standard 30). Wird der TV dabei träge, 1 Abfrage und 20 pro Sekunde einstellen.
Meldet der TV, dass er überlastet ist (HTTP 503), fragt die Integration nur noch halb so oft ab, bei
weiteren 503 bis auf ein Achtel. Nach 30 Sekunden ohne 503 wird sie schrittweise wieder schneller.
An der WLED-Konfiguration wird nichts geändert.

## Fehlersuche

Ausführliche Meldungen (Start und Stopp, TV verbunden oder getrennt, Bildrate, Anmeldung, Senden an WLED)
schaltet dieser Eintrag in der `configuration.yaml` ein:

    logger:
      logs:
        custom_components.ambilight_wled: debug

## Ohne Home Assistant

`standalone/` enthält dieselbe Funktion als einzelnes Programm. Nicht gleichzeitig mit der Integration betreiben.

    cd standalone
    cp config.example.json config.json    # IP-Adressen und Streifen eintragen
    pip install -r requirements.txt
    python3 ambilight_wled.py pair
    python3 ambilight_wled.py test
    python3 ambilight_wled.py run

`credentials.json` enthält den TV-Zugang und wird wie `config.json` nicht eingecheckt.
`tv_fps`, `tv_requests` und `led_fps` entsprechen den Bildraten der Integration.
`control_port` öffnet einen Schalter ohne Passwort, daher nur im Heimnetz verwenden (0 = aus).

## Tests

    pip install -r requirements-test.txt
    pytest

## Hinweis

Inoffizielles Projekt, nicht mit Philips, TP Vision, Signify oder WLED verbunden.

## Lizenz

Copyright 2026 lopelex. Lizenziert unter der [Apache License 2.0](LICENSE).
