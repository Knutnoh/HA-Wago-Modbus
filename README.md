# WAGO SPS (CODESYS 2.3) für Home Assistant

Custom Integration `wago_sps` für einen **WAGO 750-881** mit CODESYS-2.3-Programm. Sie legt die
Home-Assistant-Entitäten automatisch an. Die Namen kommen aus dem CODESYS-Projekt (EXP-Export), die
Werte live über Modbus TCP.

Über Modbus liefert die SPS nur Zahlen an Adressen. Namen, Räume und die Zuordnung von Dimmer-Bit
und Helligkeitswort stehen nur im Projekt. Deshalb braucht die Integration die EXP-Datei.

## Was angelegt wird

| Aus dem Projekt | wird in HA | Standard |
|---|---|---|
| Eltako-Dimmer `FB_Eltako_EUD12NPN_UC…` in CFC-Programmen | **Licht**. Das Merker-Bit an `xLampenStatus`/`xEIN_Schalter` schaltet ein/aus. Bei Baustein-Version 2 kommt das INT-Wort an `iHelligkeit_pro`/`iSollwert_pro` als Helligkeit dazu (0–100 %, -1 = unbekannt) | automatisch |
| REAL-Merker (`%MD`), die das Programm benutzt (z. B. Zähler) | Sensor | automatisch |
| übrige REAL-Merker | Sensor | wählbar |
| Merker-Bits (`%MX`) | Schalter | wählbar |
| Merker-Bytes/-Worte/-Doppelworte (`%MB/%MW/%MD`, Ganzzahl) | Zahl | wählbar |
| physische Eingänge/Ausgänge (`%IX/%IW/%QX/%QW`, Steuerungskonfiguration und GVL) | Binärsensor/Sensor, **nur lesen** | wählbar |

* **Namen:** Bei Lichtern ist es der Instanzname (`Esszimmer_Ecke` → „Esszimmer Ecke“). Bei Merkern ist
  es der Kommentar ohne „Modbusadresse …“ und ohne ein angehängtes „schreiben“. Sonst wird der Variablenname verwendet.
* **Räume/Etagen:** Jedes Licht bekommt ein eigenes Gerät mit dem Raum als vorgeschlagenem Bereich. Ab HA 2026
  heißt das Gerät „Licht“, weil HA Namen und IDs aus Bereich + Gerät bildet (`light.esszimmer_licht`,
  „Esszimmer Licht“). Bei älteren HA-Versionen heißt das Gerät wie der Raum. Die Etage
  kommt aus dem POU-Namen (`EG_Beleuchtung` → Erdgeschoss, `OG_…`, `DG_…`, `KG_…`). Sie steht als Attribut
  `etage` an der Entität. HA kann Bereiche keiner Etage automatisch zuordnen, das macht man einmal von Hand.
* **Prüfung:** Steht im Kommentar „Modbusadresse N“, vergleicht die Integration N mit der berechneten Adresse.
  Abweichungen landen im Log und im Report.

### Adressen (WAGO 750-881, Handbuch v1.1.2, Kap. 12.2.4)

| IEC | Modbus |
|---|---|
| `%MXw.b` | Coil 12288 + 16·w + b (FC1/FC5) |
| `%MWn` | Holding-Register 12288 + n (FC3/FC6) |
| `%MBn` | Byte n mod 2 (gerade = Low-Byte) von Register 12288 + n div 2 |
| `%MDn` | Register 12288 + 2n (Low-Wort) und 12288 + 2n + 1 (High-Wort) |
| `%IXw.b` / `%IWn` | Bit b von Register w / Register n (0x0000–0x00FF) |
| `%QXw.b` / `%QWn` | Bit b von Register 512 + w / Register 512 + n (Rücklesen des Ausgangsabbilds) |

Physische Eingänge liest die Integration über das Registerabbild, nicht über FC2. Die Bit-Nummern von
FC2 zählen nur die digitalen Klemmen, die Register-Adressen passen dagegen direkt zur `%IX`-Adresse
im Projekt. Die Integration schreibt nie auf physische Ausgänge.

## Modbus-Last

* **Eine** TCP-Verbindung pro SPS. Alle Anfragen laufen nacheinander. Die 750-881 hat nur wenige
  Modbus-Verbindungen, und IP-Symcon und der Proxy brauchen auch welche.
* Die Werte werden in **Blöcken** gelesen: höchstens 125 Register bzw. 2000 Coils pro Anfrage, Lücken werden mitgelesen.
  Für das Projekt hier sind das pro Zyklus 2 Anfragen (nur die automatischen Entitäten) bzw. 7 Anfragen (alle 320 Entitäten).
  Antwortet die SPS auf einen zusammengelegten Block mit „Illegal data address“, liest die
  Integration die Teile danach einzeln.
* Das Abfrageintervall ist einstellbar (Standard 5 s).
* Die 750-881 schließt Verbindungen nach 60 s ohne Anfrage (Register 0x1030). Die Integration baut sie bei Bedarf neu auf.

## Installation

### HACS (benutzerdefiniertes Repository)
1. Diesen Ordner `ha-wago-discovery/` als eigenes Git-Repository veröffentlichen (privat geht auch).
   Bei einem eigenen Fork in `manifest.json` die URLs bei `documentation`/`issue_tracker` anpassen.
2. HACS → Integrationen → ⋮ → Benutzerdefinierte Repositories → URL eintragen, Kategorie „Integration“.
3. „WAGO SPS (CODESYS 2.3)“ installieren und Home Assistant neu starten.

### Von Hand
`custom_components/wago_sps/` nach `/config/custom_components/wago_sps/` kopieren und HA neu starten.
**Keine** `.exp`-Datei mitkopieren, außer bewusst für Schritt 2 unten.

Abhängigkeit: `pymodbus>=3.6`. Home Assistant bringt das für die eingebaute Modbus-Integration schon mit.
Die Integration funktioniert mit dem alten (`slave=`) und dem neuen (`device_id=`) pymodbus-Aufruf.

## Einrichtung

1. **CODESYS:** Projekt → Exportieren → „Alles“ → `projekt.exp`. Wichtig sind die globalen Variablen, die
   CFC-Programme mit den Dimmern und die Steuerungskonfiguration.
2. **HA:** Einstellungen → Geräte & Dienste → Integration hinzufügen → „WAGO SPS“.
   Wird die SPS per DHCP gesehen (MAC-Präfix `00:30:DE`), erscheint sie auch von selbst als „Entdeckt“.
   * **Host/Port:** die SPS (ihre IP-Adresse, Port 502) **oder** der vorhandene **modbus-proxy**
     (Host und Port des Add-ons). Über den Proxy teilen sich HA-YAML-Modbus und diese Integration eine
     SPS-Verbindung.
   * **Unit-ID:** 1. Die 750-881 ignoriert sie, manche Proxys brauchen 1.
   * **EXP-Datei:** hochladen **oder** einen Pfad im HA-Konfigurationsordner angeben (z. B. `wago/projekt.exp`).
3. Die Integration liest die Datei, testet die Verbindung (Firmware/Typ aus Register 0x2010–0x2012,
   MAC aus 0x1031) und legt Lichter und benutzte Zähler an.
4. **Mehr Entitäten:** Integration → Konfigurieren → „Entitäten auswählen“. Merker und E/A sind nach
   Kategorie gruppiert, im Programm benutzte Variablen stehen oben.

### Projekt geändert?
Konfigurieren → „Geänderte EXP-Datei einlesen“:
* Neue Dimmer und neue benutzte Zähler kommen automatisch dazu. Neue Merker erscheinen in der Auswahl.
* Entitäten, deren Variable fehlt, zeigt HA als „nicht mehr bereitgestellt“. Dazu kommt eine Reparaturmeldung
  mit der Liste. Gelöscht wird nichts automatisch.
* Die IDs bleiben stabil, solange Variablen- bzw. Instanznamen gleich bleiben. Eine geänderte Adresse
  wird übernommen.

### Einstellungen
Konfigurieren → „Verbindung und Abfrage“: Host, Port, Unit-ID, Intervall, Wortreihenfolge für 32-Bit-Werte
(Standard: Low-Wort zuerst, wie die WAGO es ablegt).

## Hinweise zum Projekt hier

* Die vorhandenen YAML-Lichter in `modbus.yaml` (z. B. `light.licht_esszimmer`) schalten dieselben Coils.
  Nach dem Einrichten gibt es jedes Licht doppelt. Entweder die YAML-Lichter entfernen oder die neuen
  Lichter in HA deaktivieren. Die Integration ändert an `modbus.yaml` nichts.
* Das Projekt nutzt derzeit `FB_Eltako_EUD12NPN_UC_1`. Die Lichter sind deshalb nur ein/aus. Sobald ein Raum
  auf Version 2 umgestellt und `SPS_INT2xx` an `iSollwert_pro`/`iHelligkeit_pro` verdrahtet ist
  (siehe `eltako/HOMEASSISTANT.md`), wird das Licht nach dem erneuten Einlesen dimmbar.
* Helligkeit wie in `eltako/HOMEASSISTANT.md`: Zuerst wird das Wort (1–100 %) geschrieben, danach das Bit. Aus
  schreibt nur das Bit. Liefert der Baustein -1 (0xFFFF), behält HA die letzte Helligkeit. HA schreibt nie 0 %
  für „ein mit Helligkeit“.

## Tests

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install "pymodbus>=3.6" pytest pytest-asyncio pytest-timeout
.venv\Scripts\python -m pytest
```

* `tests/test_core.py`: Parser, Adressabbildung, Klassifizierung und erneutes Einlesen am erfundenen
  `tests/fixtures/beispiel.exp`. Ist die private Projektdatei des NetDeck-Repos vorhanden, prüft ein Test sie
  ebenfalls. Er gibt nur Anzahlen aus, keine Namen oder Inhalte. Fehlt die Datei, wird er übersprungen.
* `tests/test_modbus.py`: Blocklesen, Schreiben, eine Verbindung, Neuverbindung, aufgeteilte Blöcke, gegen einen
  eigenen **Fake-WAGO auf 127.0.0.1** (`tests/fake_wago.py`). Die echte SPS wird nie angesprochen.
* `tests/test_ha.py`: Config-Flow, DHCP, Optionen, erneutes Einlesen, Entity-IDs und Licht-Schreibreihenfolge in
  einer echten HA-Testinstanz. Braucht `pytest-homeassistant-custom-component` (Python 3.14) und wird sonst
  übersprungen. Unter Linux/WSL geht das direkt. Unter Windows (getestet mit HA 2026.10.4):
  das venv unter einem **kurzen Pfad** anlegen (sonst „Dateiname zu lang“ beim Laden von `ciso8601`), und für die
  Unix-Module `fcntl`/`resource` zwei leere Platzhalter über `PYTHONPATH` bereitstellen. `tests/conftest.py`
  erlaubt unter Windows lokale Sockets (nur 127.0.0.1), weil die asyncio-Schleife dort ein Socket-Paar braucht.

Offline-Report, welche Entitäten eine EXP-Datei ergäbe:

```powershell
.venv\Scripts\python tools\entity_report.py pfad\zu\projekt.exp
```

## Symboldatei statt EXP-Upload? (nicht geprüft, nur Anleitung)

Idee: CODESYS 2.3 kann eine Symboldatei erzeugen (Projekt → Optionen → Symbolkonfiguration → „Symboleinträge
erzeugen“, Dateien `*.SYM`/`*.SYM_XML` und `*.SDB`). Wenn sie mit dem Bootprojekt auf die 750-881 geladen wird,
könnte HA sie direkt von der SPS holen. Die 750-881 hat einen Webserver (WBM) und einen FTP-Server mit
Flash-Dateisystem.

So lässt sich das **vom Benutzer selbst** prüfen. Die Integration und diese Sitzung haben die SPS nicht kontaktiert.
1. In CODESYS nachsehen, ob „Symboleinträge erzeugen“ aktiv ist und ob neben dem Projekt `*.SYM`/`*.SDB` entsteht.
2. Im WBM (`http://<IP der SPS>`) unter den Ports/Diensten nachsehen, ob FTP aktiv ist.
3. Mit einem FTP-Programm **nur lesend** anmelden (Zugangsdaten laut WBM bzw. Handbuch). Das Verzeichnis auflisten
   und nach `*.SDB`, `*.SYM`, `*.SYM_XML`, `DEFAULT.PRG`, `DEFAULT.CHK` suchen. Nichts löschen oder hochladen.

Selbst wenn es klappt, ersetzt die Symboldatei die EXP-Datei **nur teilweise**. Sie enthält Namen, Typen und
Adressen, aber keine Kommentare (keine Raumnamen) und keine CFC-Verdrahtung. Ohne Verdrahtung kann die
Integration Dimmer-Bit und Helligkeitswort nicht zuordnen und Lichter nicht erkennen. Sinnvoller ist der geplante
zweite Weg: Die Integration holt die EXP-Datei über die API von NetDeck, das das Projekt ohnehin importiert.
Das ist noch nicht umgesetzt.
