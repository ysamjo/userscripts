# Sichere Suchkürzel-Migration

Überträgt benutzerdefinierte Suchmaschinen und die Standardsuche zwischen Chromium-Browser-Profilen.

## Empfohlen: GUI-Version

**Doppelklick auf:**
```
Suchkuerzel-Migration.command
```

Oder im Terminal:
```bash
python3 sichere_suchkuerzel_migration_gui.py
```

Die GUI erkennt automatisch Chrome, Brave, Ego Lite und Search.

## CLI-Version

```text
python3 sichere_suchkuerzel_migration.py --export ~/Desktop/suchkürzel.xml
python3 sichere_suchkuerzel_migration.py --import ~/Desktop/suchkürzel.xml
```

## Sicherheit

- Das Browserprofil wird niemals gelöscht, verschoben oder ersetzt.
- Vor einem Import werden `Preferences` und `Web Data` in `Search-Migration-Backups/<Zeitstempel>` gesichert.
- Bei laufendem Browser wird eine Warnung angezeigt – der Nutzer entscheidet, ob trotzdem fortgefahren wird. Änderungen wirken erst nach einem Neustart des Browsers.
- Browser-Ordner ohne Vollzugriff werden als „kein Zugriff" übersprungen statt abzubrechen.
- Beim Import werden nur Suchkürzel mit demselben Kürzel aktualisiert; andere Profildaten bleiben unverändert.
- Search-Importe sichern den bisherigen Stand vor dem Schreiben unter
  `~/Library/Application Support/Search/Search-Migration-Backups/<Zeitstempel>/search-keywords.json`
  (und, falls vorhanden, `com.officecommun.search.plist`).
- Search wird als Prozess ausschließlich mit `pgrep -x Search` geprüft, damit keine
  macOS-Systemprozesse (z. B. `PlaceholderSettingsSearchTermsIntents`) fälschlich als
  laufende App erkannt werden.

## Unterstützte Browser

| Browser | Profilpfad |
|---------|------------|
| Chrome | `~/Library/Application Support/Google/Chrome` |
| Brave | `~/Library/Application Support/BraveSoftware/Brave-Browser` |
| Ego Lite | `~/Library/Application Support/Citro Labs/ego lite` |
| Search | `~/Library/Application Support/Search` |

### Search (macOS-App, `com.officecommun.search`)

- Erkennung über `/Applications/Search.app`, `~/Library/Preferences/com.officecommun.search.plist`
  oder `~/Library/Application Support/Search`; als Profil erscheint `Standard`.
- Speicherort: UserDefaults-Domain `com.officecommun.search`, Key `search.keywords`
  als UTF-8-JSON in `NSData`:
  `[{"id":"<UUID>","keyword":"yt","template":"https://www.youtube.com/results?search_query=%s"}]`.
- Export erzeugt dasselbe `<browser-search-export version="1">`-XML wie Chromium
  (Template `%s` → `{searchTerms}`).
- Import unterstützt sowohl `<browser-search-export>`-XML als auch
  `<search-shortcuts version="1">`-XML von `Suchkuerzel-Transfer.command`.
  Chromium-Platzhalter werden umgewandelt, leere Query-Parameter bereinigt und
  ungültige Einträge (deaktiviert, Kürzel mit Leerzeichen, Nicht-HTTP(S),
  `%s` im Host) übersprungen. Bestehende Search-Kürzel bleiben erhalten; gleiche
  Kürzel werden case-insensitiv aktualisiert (UUID bleibt erhalten).

## Bekannte Probleme

**PermissionError bei Chrome/Brave:**
- Ursache: macOS blockiert das Auflisten von `~/Library/Application Support/Google/Chrome`
  und `…/BraveSoftware/Brave-Browser` (TCC), wenn die aufrufende App keinen **Vollzugriff** hat.
- Lösung: Systemeinstellungen → Datenschutz & Sicherheit → Vollzugriff → Terminal (bzw. die
  App, die das Skript startet) aktivieren, Terminal neu starten, Skript erneut starten.
- Die Skripte zeigen betroffene Browser in der Liste als `… (kein Zugriff)` an,
  statt abzubrechen. Andere Browser bleiben nutzbar.

**Ego Lite:** Die Prozesssuche `pgrep -fl "ego lite"` erkennt auch laufende Renderer-Helfer.
Erscheint der Browser zu Unrecht als "läuft", hilft ein vollständiges Beenden über
`Cmd+Q` (nicht nur das Schließen des Fensters).
