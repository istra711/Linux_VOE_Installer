# Sicherheitsmodell

Der Installer soll ein Linux-System nicht beschädigen und vorhandene
Installationen nicht ungefragt überschreiben. Dieses Dokument beschreibt die
Regeln und wo sie im Code umgesetzt sind.

Die Tool-Texte sind standardmäßig **Englisch**; Deutsch ist über `--lang de`,
`VOE_LANG=de` oder den Sprachumschalter der GUI verfügbar. Die
Sicherheitsregeln sind in beiden Sprachen identisch.

## 1. Keine System-Python-Installation

- Das Tool verweigert den Start als root.
- Alle Python-Pakete werden in ein venv unter
  `~/.local/share/visualopenems/venv` installiert.
- Es wird nie `pip --user` oder `pip --break-system-packages` verwendet.
- Die GUI und openEMS/CSXCAD teilen sich dieses venv.

Damit wird PEP 668 (`externally-managed-environment`) umgangen, ohne die
Schutzmaßnahme des Systems zu verletzen.

## 2. apt-Verhalten

Nur wenn Pakete fehlen:

```text
sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y \
  --no-remove --no-upgrade \
  -o Dpkg::Options::=--force-confdef \
  -o Dpkg::Options::=--force-confold <pakete>
```

- `--no-remove`: bricht ab, statt installierte Pakete zu entfernen.
- `--no-upgrade`: installiert keine neueren Versionen vorhandener Pakete.
- `--force-confold`: überschreibt keine geänderten Konfigurationsdateien.
- `apt-get update` aktualisiert nur die Paketlisten.
- Es gibt keinen Aufruf von `upgrade`, `dist-upgrade`, `autoremove` oder
  `remove` durch dieses Tool.
- Systempakete werden bei einer Deinstallation nicht entfernt.

## 3. Pfadregeln

Vor jeder Installation wird geprüft:

- Basisordner und openEMS-Prefix liegen unterhalb des Benutzer-Homes.
- Das Home-Verzeichnis selbst ist verboten.
- `/`, `/usr`, `/etc`, `/var`, `/opt` usw. sind verboten.
- Zu breite Benutzerordner wie `~/.local`, `~/.config`, `~/.cache` sind
  verboten.
- Ein existierender Zielpfad darf kein Symlink sein, wenn er als
  Installationswurzel dient.
- Launcher, Desktop-Datei und Icon liegen an den vorgesehenen XDG-Pfaden.
- Steuerzeichen und relative Pfade werden abgelehnt.

## 4. Eigentum und Manifest

Jede Installation erhält:

- `~/.local/state/visualopenems-installer/state.json`
- Marker in Basisordner, App-Ordner, venv und openEMS-Prefix
- Kennzeichnung im Launcher und in der Desktop-Datei

Beim Löschen wird für jeden Pfad geprüft:

1. Steht er im Manifest?
2. Liegt er unterhalb des Benutzer-Homes?
3. Ist er kein Mountpoint und kein geschützter Systempfad?
4. Ist der Marker bzw. die Kennzeichnung noch vorhanden?

Wenn eine dieser Prüfungen fehlschlägt, wird der Pfad übersprungen. Bei einer
Reinstallation bricht das Tool dann ab, statt fremde Dateien zu überschreiben.

## 5. Fremde Pfade

Existiert ein Zielpfad, der nicht als verwaltet erkannt wird:

- Standard ist **Abbrechen**.
- Alternativ kann der Pfad nach `.backup-<Zeitstempel>` umbenannt werden.
- Oder der Benutzer wählt mit `--base-dir`/`--openems-prefix` einen anderen
  Pfad.

Es gibt keinen automatischen `rm -rf`-Fall für fremde Pfade.

## 6. Arbeitsdaten

`work/` und `templates/` sind Benutzerdaten. Sie werden:

- bei `reinstall` nicht angefasst,
- bei `uninstall` standardmäßig nicht gelöscht,
- nur mit `--remove-work` und zusätzlicher Rückfrage gelöscht.

`app_settings.json` wird bei einer Reinstallation gelesen und mit den neuen
Pfaden zusammengeführt, damit GUI-Einstellungen erhalten bleiben.

## 7. Trockenlauf und Rückfragen

- `--dry-run` führt keine mutierenden Befehle aus. Read-only-Abfragen
  (`dpkg-query`, `apt-cache`, `git remote`) bleiben erlaubt.
- Vor dem Installationsplan, vor apt und vor jedem Löschen wird gefragt.
- `-y/--yes` bestätigt den Ablauf, aber keine fremden Kollisionen.
- Ein Uninstall mit `--purge` verlangt zusätzlich eine eingegebene Bestätigung.

## 8. Abbruch und Wiederaufnahme

- Das Manifest wird nach jedem größeren Schritt atomar gespeichert.
- Bei einem Fehler bleibt der Status `failed` mit Fehlermeldung.
- Ein erneuter Lauf erkennt die verwaltete Installation und kann aufräumen oder
  fortsetzen.
- Bei `Ctrl+C` bleiben die bisherigen Einträge erhalten; es wird nichts
  automatisch gelöscht.

## 9. Logs

Jeder Lauf schreibt ein Log unter
`~/.local/state/visualopenems-installer/logs/` (bzw. im Temp-Verzeichnis bei
`--dry-run`/`status`). Das Log enthält Befehle und Ausgaben, aber keine
Passwörter. `sudo` fragt sein Passwort direkt am Terminal ab; es wird nicht vom
Installer gespeichert.

## 10. GUI

Die Tkinter-GUI verwendet dieselbe `Installer`- und `Console`-Logik wie die
CLI. Sie ersetzt nur die Ein-/Ausgabe:

- Log und Fortschritt laufen über eine Queue aus dem Worker-Thread.
- Ja/Nein-, Auswahl- und Löschbestätigungen erscheinen als modale Dialoge.
- Bei einem Start ohne Terminal nutzt apt `pkexec` (PolicyKit), sofern
  verfügbar; aus einem Terminal bleibt `sudo` aktiv.
- Die GUI führt keine zusätzlichen Lösch- oder apt-Aktionen aus, die nicht
  auch die CLI ausführen würde.

## 11. Grenzen

- Das Tool schützt nicht vor fehlerhaften Paketen aus den Distributionsquellen.
- Es prüft keine Signaturen der geklonten Git-Repositories; verwendet werden
  offizielle HTTPS-URLs und feste Tags.
- Es ersetzt keine Betriebssystem-Sicherheitsupdates.
- Es kann nicht verhindern, dass ein Benutzer nach der Installation manuell
  Systemdateien verändert.
