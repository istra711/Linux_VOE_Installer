# VisualopenEMS Linux Installer

Ein eigenständiges Installationswerkzeug für **VisualopenEMS** und **openEMS**
unter Ubuntu/Debian (primär Ubuntu 23.04 und neuer).

Das Projekt ist bewusst **getrennt** vom VisualopenEMS-Hauptprojekt. Es ändert
den VisualopenEMS-Quellcode nicht und kann unabhängig versioniert und
veröffentlicht werden.

> **Status: Alpha.** Die Unit-Tests und der Trockenlauf sind implementiert; ein
> vollständiger Lauf auf einem frischen Ubuntu-Desktop sollte vor einer
> Veröffentlichung noch einmal geprüft werden.

**Sprache:** Die Oberfläche ist standardmäßig **Englisch**. Deutsch ist über
`--lang de`, `VOE_LANG=de` oder den Sprachumschalter in der GUI verfügbar.
Diese README bleibt auf Deutsch; die Tool-Texte sind zweisprachig.

---

## Was das Tool macht

1. Prüft Linux-Distribution, Python, freien Speicher, apt-Status und vorhandene
   Installationen.
2. Installiert nur **fehlende** apt-Pakete – ohne Upgrade, ohne Entfernen und
   ohne `autoremove`.
3. Erstellt ein benutzereigenes Python-venv unter
   `~/.local/share/visualopenems/venv`.
4. Klont VisualopenEMS (Standard: `v0.14.0`) und easyMesh und installiert die
   GUI-Abhängigkeiten in dieses venv.
5. Baut openEMS/CSXCAD (Standard: `v0.37.0`) aus dem Quellcode in
   `~/.local/opt/openEMS-0.37` und installiert die Python-Bindings in dasselbe
   venv.
6. Schreibt `app_settings.json`, Launcher und Desktop-Eintrag.
7. Verifiziert Importe, Qt-Start und `tests/verify_imports.py`.
8. Legt ein Manifest an, mit dem sich genau diese Installation später sauber
   und ohne fremde Dateien zu löschen wieder entfernen lässt.

---

## Sicherheitsprinzipien

Das Tool ist absichtlich konservativ:

- **Kein `sudo` für die Installation selbst.** Das Tool verweigert den Start als
  root. `sudo` wird nur für `apt-get` verwendet.
- **Kein `apt-get upgrade`, `dist-upgrade`, `autoremove` oder `remove`.**
- **`apt-get install` mit `--no-remove` und `--no-upgrade`.** Damit bricht apt
  ab, statt installierte Pakete zu entfernen oder zu aktualisieren.
- **Kein `pip` im System-Python.** Alle Python-Pakete landen im venv.
- **Fremde Verzeichnisse werden nie automatisch gelöscht.** Bei einer Kollision
  gibt es Abbruch (Standard) oder „umbenennen nach `.backup-<Zeitstempel>`“.
- **Nur eigene Pfade werden entfernt.** Ein Manifest und Marker-Dateien weisen
  nach, welche Verzeichnisse der Installer angelegt hat. Fehlt der Nachweis,
  wird nichts gelöscht.
- **Arbeitsdaten bleiben erhalten.** `work/` und `templates/` werden bei
  Reinstall/Uninstall nicht angetastet, außer man fordert es ausdrücklich mit
  `--remove-work` an.
- **Keine Systempakete werden deinstalliert.** apt-Pakete bleiben nach einem
  Uninstall installiert, weil sie auch von anderen Programmen genutzt werden.
- **Pfadprüfungen:** `/`, `/usr`, das Home-Verzeichnis selbst und zu breite
  Benutzerordner wie `~/.local` werden abgelehnt.
- **Trockenlauf:** `--dry-run` zeigt den Plan, ohne Dateien zu ändern.
- **Rückfragen:** Vor apt-Installationen, vor dem Ersetzen einer Installation
  und vor jedem Löschen wird gefragt. `--yes` bestätigt den Ablauf, aber keine
  fremden Pfade.

Details: [docs/SAFETY.md](docs/SAFETY.md).

---

## Voraussetzungen

- Ubuntu 23.04+ oder eine kompatible apt-Distribution (Debian 12+)
- Python 3.10–3.14; validiert sind 3.10–3.12, 3.11/3.12 empfohlen
- Internetzugang für apt, GitHub und PyPI
- `sudo`-Berechtigung für apt
- ca. **12 GB freier Speicher** mit openEMS-Build (ca. 4 GB ohne openEMS)
- Desktop-Sitzung für die GUI; die Installation selbst läuft auch headless
- Für die GUI: **Tkinter** (`python3-tk`). Der Installer bietet die
  einmalige Installation beim ersten `--gui`-Start an.

> Ubuntu 25.04+ nutzt Python 3.13 oder neuer. Das ist außerhalb der von
> VisualopenEMS validierten Matrix (3.10–3.12). Der Installer fährt mit einer
> Warnung fort, weil die openEMS-Bindings dafür gebaut werden können; schlägt
> der Build fehl, ist das die erste Stelle zum Prüfen. Python 3.15+ wird nur
> mit `--allow-untested-python` akzeptiert.
>
> Falls der Build mit 3.13/3.14 scheitert: Python 3.12 installieren und dem
> Installer explizit übergeben, z. B.
> `python3 install.py --python /usr/bin/python3.12`.

---

## Schnellstart

### Grafische Oberfläche

```bash
cd Linux_VOE_Installer
python3 install-gui.py
# oder:
python3 install.py --gui
```

Die GUI bietet:

- Pfade für Basisordner, openEMS-Prefix, Build-Cache und Python
- VisualopenEMS- und openEMS-Version (Tag/Branch)
- Schalter für openEMS-Build, FreeCAD, FFmpeg, `--no-apt` und Trockenlauf
- Buttons für **Plan prüfen**, **Installieren**, **Neu installieren**,
  **Deinstallieren** und **Status**
- Live-Log mit farbigen Warnungen/Fehlern und „Log speichern“
- vertikale Scrollbar im Formularbereich für kleine Bildschirme
- verschiebbarer Trenner zwischen Formular und Log: Log-Höhe frei anpassbar
- Sprachumschalter **English/Deutsch** (Standard: English)
- dieselben Sicherheitsabfragen wie die CLI, als modale Dialoge

Falls `python3-tk` fehlt, fragt der Start einmalig, ob das kleine Paket mit
`apt-get install --no-remove --no-upgrade` installiert werden darf.

Starte die GUI am besten aus einem Terminal, damit die `sudo`-Passwortabfrage
für apt sichtbar ist. Wird sie ohne Terminal gestartet, verwendet der Installer
`pkexec` (PolicyKit-Dialog), sofern verfügbar.

### Kommandozeile

```bash
cd Linux_VOE_Installer
python3 install.py
```

Der Installer zeigt zuerst den vollständigen Plan und fragt dann nach der
Freigabe.

### Trockenlauf

```bash
python3 install.py --dry-run
```

Zeigt Distribution, Python, Zielpfade, fehlende Pakete und alle geplanten
Schritte, ohne etwas zu installieren.

### Nicht interaktiv

```bash
python3 install.py -y --without-freecad
```

`--yes` bestätigt den Installationsplan. Optionale Entscheidungen werden über
Flags gesteuert; ohne Flag bleibt FreeCAD aus, FFmpeg wird installiert.

---

## Installation

```bash
# Standard: GUI + openEMS 0.37 + easyMesh
python3 install.py

# nur die GUI, kein openEMS-Build
python3 install.py --no-openems

# bestimmte Versionen
python3 install.py \
  --source-ref v0.14.0 \
  --openems-ref v0.37.0

# andere Zielpfade
python3 install.py \
  --base-dir "$HOME/opt/visualopenems" \
  --openems-prefix "$HOME/opt/openEMS-0.37"

# FreeCAD und/oder FFmpeg mitinstallieren
python3 install.py --with-freecad --with-ffmpeg
```

Nach der Installation:

```bash
~/.local/bin/visualopenems
```

oder den Eintrag **VisualopenEMS** im Anwendungsmenü verwenden.

---

## Installationsorte

| Zweck | Standardpfad |
|---|---|
| VisualopenEMS-Quellcode | `~/.local/share/visualopenems/app` |
| Python-venv | `~/.local/share/visualopenems/venv` |
| Arbeitsordner | `~/.local/share/visualopenems/work` |
| Templates | `~/.local/share/visualopenems/templates` |
| openEMS/CSXCAD | `~/.local/opt/openEMS-0.37` |
| Launcher | `~/.local/bin/visualopenems` |
| Desktop-Eintrag | `~/.local/share/applications/visualopenems.desktop` |
| Icon | `~/.local/share/icons/hicolor/256x256/apps/visualopenems.png` |
| Status/Manifest | `~/.local/state/visualopenems-installer/state.json` |
| Logs | `~/.local/state/visualopenems-installer/logs/` |
| Build-Cache | `~/.cache/visualopenems-installer/openEMS-Project` |

Die XDG-Variablen `XDG_DATA_HOME`, `XDG_STATE_HOME` und `XDG_CACHE_HOME`
werden respektiert, solange die daraus abgeleiteten Pfade innerhalb des
Benutzer-Homes liegen. Pfade außerhalb werden aus Sicherheitsgründen
abgelehnt.

---

## Vorhandene Installationen

Das Tool unterscheidet drei Fälle:

### 1. Vom Installer verwaltete Installation

Manifest und Marker sind vorhanden. `reinstall` entfernt genau die verwalteten
Pfade und installiert neu. `work/` und `templates/` bleiben erhalten;
`app_settings.json` wird übernommen.

```bash
python3 install.py reinstall
python3 install.py reinstall -y
```

### 2. Fremde Dateien am Zielpfad

Existiert z. B. `~/.local/share/visualopenems` bereits, aber ohne
Installer-Marker, wird **nichts gelöscht**. Zur Auswahl stehen:

- abbrechen (Standard),
- den Pfad nach `.backup-<Zeitstempel>` umbenennen und dann installieren,
- mit `--base-dir`/`--openems-prefix` einen anderen Pfad wählen.

### 3. Veraltete oder kaputte eigene Installation

Ein fehlgeschlagener Lauf bleibt im Manifest als `failed` markiert. Ein erneuter
Lauf kann aufräumen und neu installieren. `uninstall` entfernt nur die im
Manifest eingetragenen Pfade.

---

## Deinstallation

```bash
# zeigt zuerst alle Pfade und Größen, fragt dann
python3 install.py uninstall

# ohne Rückfrage (nur für bewusstes, skriptgesteuertes Entfernen)
python3 install.py uninstall -y

# zusätzlich Arbeitsdaten/Templates löschen
python3 install.py uninstall --remove-work

# zusätzlich den openEMS-Build-Cache löschen
python3 install.py uninstall --purge-cache

# endgültiges Löschen mit zusätzlicher Bestätigung
python3 install.py uninstall --purge
```

Entfernt werden nur:

- `app/`, `venv/`,
- openEMS-Prefix,
- Launcher, Desktop-Datei, Icon,
- die eigenen Marker und das Manifest.

Nicht entfernt werden:

- apt-Pakete,
- `work/` und `templates/` (außer `--remove-work`),
- der Build-Cache (außer `--purge-cache`),
- fremde Dateien.

Ohne Manifest verweigert das Tool das Löschen. Das ist Absicht.

---

## Status

```bash
python3 install.py status
```

Zeigt Status, Versionen, Pfade, Größen und ob die GUI-Importe im venv
funktionieren.

---

## Optionen

| Option | Bedeutung |
|---|---|
| `--lang {en,de}` | Oberflächensprache; Standard `en` |
| `--dry-run` | nur prüfen und Plan anzeigen |
| `-y`, `--yes` | nicht interaktiv bestätigen |
| `-v`, `--verbose` | Befehle und Ausgaben ausführlicher |
| `--base-dir PATH` | VisualopenEMS-Basisordner |
| `--openems-prefix PATH` | openEMS-Installationsprefix |
| `--openems-cache PATH` | Build-Cache für openEMS-Project |
| `--python PATH` | Python für das venv |
| `--min-free-gb N` | Mindestspeicher überschreiben |
| `--source-ref REF` | VisualopenEMS-Tag/Branch (Standard `v0.14.0`) |
| `--openems-ref REF` | openEMS-Tag/Branch (Standard `v0.37.0`) |
| `--no-openems` | nur GUI installieren |
| `--no-apt` | keine Systempakete installieren |
| `--with-freecad` / `--without-freecad` | FreeCAD per apt |
| `--with-ffmpeg` / `--without-ffmpeg` | FFmpeg per apt |
| `--allow-untested-os` | nicht erkannte apt-Distribution zulassen |
| `--allow-untested-python` | Python außerhalb 3.10–3.14 zulassen |
| `--purge` | Uninstall mit zusätzlicher Löschbestätigung |
| `--remove-work` | Arbeitsdaten/Templates mitlöschen |
| `--purge-cache` | openEMS-Build-Cache mitlöschen |

---

## Was das Tool bewusst nicht tut

- Es installiert **keine** Distribution-Pakete für openEMS (z. B.
  `python3-openems` 0.0.35). Es baut die gewünschte Version selbst.
- Es ändert **keine** apt-Quellen, PPAs oder Repositories.
- Es installiert **kein** Paket mit `pip --user` oder
  `--break-system-packages`.
- Es entfernt **keine** apt-Pakete.
- Es löscht **keine** fremden Verzeichnisse.
- Es ersetzt **kein** vorhandenes openEMS mit unbekannter Herkunft ohne
  Rückfrage/Backup.
- Es installiert **kein** AppImage/Flatpak.

---

## Entwicklung und Tests

Das Projekt selbst benötigt nur die Python-Standardbibliothek. Für die
Testsuite:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest
```

Getestet werden unter anderem:

- Parsen von `/etc/os-release` und Versionsvergleiche,
- Python-Erkennung,
- Pfad- und Löschsicherheit,
- Manifest- und Marker-Rundreisen,
- apt-Paketplanung ohne Upgrade/Remove,
- Git-Ref- und Repository-Validierung,
- CLI-Hilfe und Sicherheitsverweigerung auf Nicht-Linux.

Auf Windows kann die Testsuite laufen; der eigentliche Installer verweigert
dort absichtlich den Dienst.

---

## Lizenz

MIT
