# Browser-Suchmigration

Lokale Werkzeuge zum Übertragen benutzerdefinierter Suchmaschinen und Suchkürzel zwischen Chromium-Profilen. Die Desktop-App in `app/` lässt Quellbrowser, Zielbrowser und bei Bedarf die Profile direkt auswählen; sie nutzt PySide6 und bindet die vorhandene Transferlogik aus `Suchkuerzel-Transfer.command` ein. Die übrigen Skripte sind bestehende macOS-Werkzeuge.

Auf macOS wird zusätzlich der Browser **Search** (`driceroland/Search`, `/Applications/Search.app`, Bundle-ID `com.officecommun.search`) als Quelle und Ziel unterstützt. Seine Kürzel liegen in den UserDefaults `search.keywords` (NSData mit UTF-8-JSON). Vor jedem Schreiben wird eine JSON-Sicherung der bisherigen Search-Kürzel angelegt; bestehende Kürzel behalten ihre UUID. Im Live-Betrieb erfolgt der Zugriff über `defaults export`/`defaults write`, bei explizitem `use_plist_file` direkt über `plistlib`. Die Prozessprüfung nutzt für Search immer exakt `pgrep -x Search`, nie `pgrep -f Search`.

## Grenzen

- Browserprofil-Daten bleiben lokal. Nie ein gesamtes Profil ersetzen.
- Vor jedem Import oder Wiederherstellen in der Desktop-App Browserbeendigung prüfen, Änderungen bestätigen lassen und eine SQLite-Sicherung anlegen (bei Search eine JSON-Sicherung der bisherigen `search.keywords`).
- Für Search wird die Standardsuche nicht ausgelesen/gesetzt; XML-Exporte aus Search enthalten kein `<default-search>`.
- Nicht zugängliche Browserprofilordner bei der automatischen Suche überspringen und im UI melden, damit andere Browserprofile weiter nutzbar bleiben.
- Beim Wiederherstellen nur eigene Suchkürzel ändern; Browser- und andere Profiltabellen unverändert lassen.
- Exportformat in der bestehenden Transferdatei kompatibel halten. Standardsuche nur übernehmen, wenn die Quelle eine hat; die Auswahl muss der Nutzer im Browser bestätigen.
- Keine Zugangsdaten oder Browserinhalte außerhalb der Suchmaschinendaten erfassen.

## App-Befehle

Im Verzeichnis `app/`:

```bash
python -m venv .venv
python -m pip install -r requirements.txt
python main.py
python main.py --self-test
pyinstaller --noconfirm --clean SuchkuerzelTransfer.spec
```

Pakete für Windows, macOS und Linux jeweils auf dem Zielsystem bauen. Der GitHub-Workflow erledigt das für alle drei Systeme und führt den Kern-Selbsttest aus.
