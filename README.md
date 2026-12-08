# WAGO SPS (CODESYS 2.3) für Home Assistant

Benutzerdefinierte Integration (HACS) für WAGO-Controller der Reihe **750-880 / 750-881 / 750-352** (CODESYS 2.3,
Modbus TCP). Sie ersetzt die Modbus-YAML-Konfiguration: Geräte werden **in der Oberfläche** angelegt.

* **Ohne Projektdatei:** Die SPS wird nur lesend durchsucht. Gefunden werden die gesteckten Klemmen, alle digitalen
  und analogen Ein- und Ausgänge sowie ein wählbarer Merkerbereich, jeweils mit dem aktuellen Wert. Daraus wählst du
  die Datenpunkte für deine Geräte.
* **Mit Projektdatei (optional):** Lädst du den CODESYS-Export (`*.EXP`) hoch, tragen die Datenpunkte die
  Variablennamen und Kommentare aus dem Projekt. Zusätzlich schlägt die Integration Geräte vor.
* **Zugang:** Direkt zur SPS oder über einen Modbus-Proxy, zum Beispiel die in Home Assistant installierte
  Modbus-Proxy-App. Die Integration nutzt immer **eine** Verbindung pro SPS.

## Gerätetypen

| Art | HA-Entität | Datenpunkte | Einstellungen |
|---|---|---|---|
| Licht (Schalten / Dimmen) | `light` | Bit; optional Helligkeitswort 0–100 % | – |
| Schalter / Steckdose / Pumpe | `switch` | Bit | invertieren |
| Bewegungsmelder / Präsenz | `binary_sensor` (motion) | Bit | invertieren |
| Fenster- / Türkontakt | `binary_sensor` | Bit | Fenster/Tür/Tor/Öffnung, invertieren |
| Zustand (nur Anzeige) | `binary_sensor` | Bit | invertieren |
| Temperatur | `sensor` (°C) | Wort oder REAL | Faktor (z. B. 0,1) |
| Messwert / Zähler | `sensor` | Wort oder REAL | Faktor, Einheit |
| Einstellwert | `number` | Wort oder REAL | Faktor, Einheit, Min/Max |
| Heizung / Raumregler | `climate` | Sollwert; optional Isttemperatur, Freigabe-Bit, Ventil-Bit | Faktor, Min/Max |
| Jalousie / Rollladen | `cover` | Bits AUF/AB; optional STOPP, Position schreiben/lesen | Impuls oder Dauersignal, Impulsdauer, Position umkehren |
| Türöffner / Taster | `button` | Bit (wird kurz gesetzt) | Impulsdauer |

Jedes Gerät wird ein eigenes Gerät in Home Assistant, hängt unter der SPS und kann einem Bereich (Raum)
zugeordnet werden.

**Faktor:** HA zeigt Rohwert × Faktor an. Beim Schreiben wird durch den Faktor geteilt. Beispiel: Die SPS speichert
21,5 °C als `215`, dann ist der Faktor 0,1.

**Licht mit Helligkeit:** Beim Einschalten mit Helligkeit wird erst das Wort (1–100 %) und dann das Bit geschrieben.
Meldet die SPS −1 oder einen Wert außerhalb von 0–100, behält HA die letzte bekannte Helligkeit.

**Jalousie:**
* *Impuls:* AUF/AB/STOPP werden kurz gesetzt und wieder zurückgesetzt. Das passt für Bausteine, die auf Flanken
  reagieren. Ohne STOPP-Bit wird zum Anhalten die zuletzt gefahrene Richtung erneut gepulst.
* *Dauersignal:* Das Richtungsbit bleibt gesetzt, Stopp setzt beide zurück.
* *Position:* Optional ein Wort 0–100 % (100 = offen). Zählt die SPS umgekehrt, die Einstellung „Position umkehren“
  wählen.

## Was gelesen und was geschrieben werden kann

Adressen nach WAGO-Handbuch 750-881 v1.1.2, Kap. 12.2.4/12.2.5:

| IEC-Adresse | Modbus | Lesen | Schreiben |
|---|---|---|---|
| `%MX w.b` (Merkerbit) | Coil `12288 + 16·w + b` | ja | **ja** |
| `%MW n` / `%MB n` / `%MD n` | Register `12288 + n` / in `%MW n/2` / `12288 + 2n` (2 Register, unteres Wort zuerst) | ja | **ja** |
| `%IX 256.0 … 511.15` / `%IW 256 … 511` (Feldbus-Eingangsvariablen) | Coil `0x2000 + …` / Register `0x0300 + …` | ja | **ja** |
| `%IX` / `%IW 0 … 255` (physische Eingänge) | Register `0 … 255` | ja | nein |
| `%QX` / `%QW 0 … 255` (physische Ausgänge) | Register `0x0200 …` | ja | nein |
| `%QX` / `%QW 256 … 511` (Feldbus-Ausgangsvariablen) | Coil `0x1000 …` / Register `0x0100 …` | ja | nein |

**Physische Ausgänge sind absichtlich nur lesbar:** Das SPS-Programm schreibt sein Ausgangsabbild in jedem Zyklus
neu, ein Schreiben von außen würde sofort überschrieben. Zum Steuern braucht das Programm einen Merker oder eine
Feldbus-Variable, die es auswertet, etwa `xLicht_Kueche AT %MX10.0 : BOOL;`. Variablen **ohne** `AT %…`-Adresse
sind über Modbus nicht erreichbar.

Im Gerätedialog kannst du jede Adresse auch eintippen, zum Beispiel `%MX12.3`, `%MW40`, `%MD5:REAL` oder
`%MD6:DINT`. Ohne Typangabe gilt `BOOL` für `X`, `INT` für `W`, `BYTE` für `B` und `REAL` für `D`.

### So findet die Suche die Ein- und Ausgänge

Alle Abfragen sind nur lesend:
1. Register `0x1022–0x1025` liefern die Größe des Prozessabbilds: analoge Aus- und Eingangsworte sowie die Zahl
   der digitalen Aus- und Eingänge.
2. Register `0x2030` liefert die Liste der gesteckten Klemmen. Digitale Klemmen melden sich als Code mit
   Kanalzahl und Richtung, analoge mit ihrer Artikelnummer (z. B. 750-459).
3. Im Wortabbild stehen zuerst die analogen Worte, danach folgen die digitalen Kanäle bitweise. Der erste
   digitale Eingang ist also `%IX<Anzahl Analogworte>.0`.
4. Zum Schluss liest die Integration die Werte aller gefundenen Datenpunkte. Vorgabe für die Merker:
   `%MW0–127` und `%MX0.0–31.15`. Den Bereich stellst du unter „SPS neu durchsuchen“ ein.

## Vorschläge aus dem CODESYS-Projekt

Die Vorschläge sind ein Startpunkt und funktionieren mit jedem Projekt:
* **Erkannte Funktionsbausteine** werden über die Verdrahtung im CFC zugeordnet und sind **vorausgewählt**. Derzeit
  sind das die Eltako-Dimmer-Bausteine `FB_Eltako_EUD12NPN_UC…`: Licht mit Bit und, falls verdrahtet,
  Helligkeitswort. Der Raum ergibt sich aus dem Instanznamen.
* **Treffer anhand von Namen** werden nur **angeboten**. Ausgewertet werden deutsche und englische Wörter in
  Variablenname oder Kommentar:

  | Gerät | Suchwörter |
  |---|---|
  | Licht | Licht, Lampe, Leuchte, Beleuchtung, light, lamp |
  | Schalter | Steckdose, Pumpe, Lüfter, Ventilator, socket, outlet, pump, fan |
  | Bewegungsmelder | BWM, Bewegung, Präsenz, motion, PIR, occupancy |
  | Kontakt | Fenster, Kontakt, Reed, window, door_contact |
  | Türöffner | Türöffner, Summer, door_opener, buzzer |
  | Temperatur | Temp… |
  | Heizung | Heiz…Soll, Soll…Temp, setpoint |
  | Jalousie | Bit-Paare wie `Rollo_Kueche_Auf`/`_Ab` oder `Blind_Living_Up`/`_Down` |

  Zum Schreiben werden nur schreibbare Datenpunkte vorgeschlagen.

Das Projekt lässt sich jederzeit unter „Projekt (EXP) hochladen“ nachreichen oder ersetzen. Angelegte Geräte
bleiben dabei unverändert.

## Installation

### HACS (benutzerdefiniertes Repository)
1. Das Repository muss **öffentlich** sein: HACS kann private Repositories nicht installieren.
2. HACS → ⋮ → Benutzerdefinierte Repositories → Repository-URL eintragen, Typ „Integration“.
3. „WAGO SPS (CODESYS 2.3)“ installieren und Home Assistant neu starten.

### Von Hand
`custom_components/wago_sps` nach `<HA-config>/custom_components/wago_sps` kopieren und Home Assistant neu starten.
`pymodbus` installiert Home Assistant selbst.

## Einrichtung

1. Einstellungen → Geräte & Dienste → Integration hinzufügen → **„WAGO SPS“**. Wird die SPS per DHCP erkannt
   (MAC-Präfix `00:30:DE`), erscheint sie auch von selbst unter „Entdeckt“.
2. Verbindung eintragen:
   * **Host/Port:** die IP der SPS und Port 502, **oder** Host und Port der Modbus-Proxy-App. Hostnamen gehen
     auch; liefert der Name zuerst eine IPv6-Adresse, versucht die Integration auch die IPv4-Adresse.
   * **Unit-ID:** Die 750-881 ignoriert sie. Manche Proxys brauchen 1.
   * **EXP-Datei (optional):** In CODESYS 2.3 *Projekt → Exportieren*, dann hier hochladen. Alternativ einen Pfad im
     HA-Konfigurationsordner angeben (z. B. `wago/projekt.exp`).
3. Die Integration verbindet sich und durchsucht die SPS. Danach zeigt sie das Ergebnis und die Vorschläge an.
4. Weitere Geräte: **Konfigurieren → Gerät anlegen** → Art, Name und Bereich wählen → Datenpunkte aus der
   durchsuchbaren Liste wählen (mit Name, Klemme/Kanal und aktuellem Wert) oder Adresse eintippen.

**Konfigurieren**-Menü:
* **Gerät anlegen**
* **Gerät bearbeiten / löschen:** Ändert Name, Bereich, Datenpunkte und Einstellungen. Gelöschte Geräte
  verschwinden mitsamt ihren Entitäten.
* **Vorschläge aus dem Projekt:** zeigt noch nicht angelegte Vorschläge.
* **Projekt (EXP) hochladen:** liest ein neues oder geändertes Projekt ein.
* **SPS neu durchsuchen:** zum Beispiel nach dem Stecken neuer Klemmen, oder um den Merkerbereich zu ändern.
* **Verbindung und Abfrage:** Host, Port, Unit-ID, Abfrageintervall (Standard 5 s) und Wortreihenfolge für
  32-Bit-Werte.

### Umstieg von Modbus-YAML
Lichter oder Schalter, die schon in `configuration.yaml` / `modbus.yaml` stehen und dieselben Adressen nutzen,
erscheinen sonst doppelt. Lege die Geräte hier an, prüfe sie und entferne dann die YAML-Einträge.

### Update von Version 0.1
Bestehende Einrichtungen werden automatisch übernommen. Aus den in 0.1 ausgewählten Entitäten werden Geräte
(Lichter, Schalter, Zahlen, Sensoren), Entity-IDs und Automationen bleiben erhalten. Danach einmal „SPS neu
durchsuchen“, damit die Auswahlliste auch die physischen Ein-/Ausgänge und Merker enthält.

## Modbus-Last
* **Eine** TCP-Verbindung pro SPS, alle Abfragen nacheinander. Die 750-881 nimmt nur wenige Verbindungen an. Über
  die Modbus-Proxy-App teilen sich mehrere Programme eine Verbindung.
* Alle Datenpunkte aller Geräte werden in möglichst wenigen Blockabfragen gelesen: bis 125 Register bzw. 2000 Coils
  pro Abfrage. Liefert ein zusammengefasster Block einen Fehler, wird er in Teile aufgeteilt.
* Die 750-881 schließt Verbindungen nach 60 s ohne Anfrage (Register 0x1030). Die Integration baut sie bei Bedarf
  neu auf.

## Grenzen
* Für CODESYS 2.3 auf 750-880/-881/-352. PFC100/PFC200 mit CODESYS 3 / e!COCKPIT haben keine feste Modbus-Tabelle
  und werden nicht unterstützt.
* Nur Variablen mit fester Adresse (`AT %M…`, `%I…`, `%Q…`) sind erreichbar.
* Gegen eine echte SPS ist Version 0.2 noch nicht getestet, nur gegen eine nachgebildete SPS in den Tests.
  Bitte die ersten Geräte einzeln prüfen.

## Tests

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install "pymodbus>=3.6" pytest pytest-asyncio pytest-timeout
.venv\Scripts\python -m pytest
```

* `tests/test_core.py`, `tests/test_devices.py`: Parser, Adressen, Suche (Klemmen, Prozessabbild, Werte), Datenpunkt-
  Katalog, Vorschläge und Prüfung der Gerätedaten, am erfundenen Projekt `tests/fixtures/beispiel.exp`.
* `tests/test_modbus.py`: Blocklesen, Schreiben, nur eine Verbindung, Neuverbindung, Hostnamen, gegen eine
  **nachgebildete WAGO auf 127.0.0.1** (`tests/fake_wago.py`).
* `tests/test_ha.py`: Einrichtung mit und ohne Projekt, Vorschläge, Geräte anlegen/bearbeiten/löschen, Bereich,
  Licht, Schalter, Bewegungsmelder, Jalousie-Impulse, Heizung mit Faktor, Türöffner auf Feldbus-Variable,
  Projekt nachreichen, neu durchsuchen, Einstellungen, DHCP, Fehlerfälle und Übernahme aus Version 0.1. Läuft in
  einer echten HA-Testinstanz mit `pytest-homeassistant-custom-component` (getestet mit HA 2026.10.4) und wird
  ohne diese übersprungen. Unter Windows: venv unter einem **kurzen Pfad** anlegen (sonst „Dateiname zu lang“
  bei `ciso8601`) und für `fcntl`/`resource` leere Platzhaltermodule über `PYTHONPATH` bereitstellen.
* Liegt eine private Projektdatei unter `../server/test/fixtures/private/projekt.exp`, prüft ein Test sie ebenfalls
  und gibt nur Anzahlen aus. Fehlt sie, wird der Test übersprungen.

Offline-Report, was eine EXP-Datei ergibt (Datenpunkte, Vorschläge):

```powershell
.venv\Scripts\python tools\entity_report.py pfad\zu\projekt.exp
```
