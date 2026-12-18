#!/usr/bin/env python3
"""GUI für sichere Suchkürzel-Migration zwischen Chromium-Browsern und Search."""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from xml.parsers import expat
from pathlib import Path
from urllib.parse import urlsplit

try:
    from tkinter import (
        ttk,
        filedialog,
        messagebox,
        END,
        Listbox,
        MULTIPLE,
        SINGLE,
    )
    import tkinter as tk
except ImportError:  # Erlaubt Import der Transferlogik ohne Tk (z. B. Tests/Server).
    class _MissingTk:
        Tk = object

        def __getattr__(self, name):
            return self

    tk = _MissingTk()
    ttk = _MissingTk()
    filedialog = _MissingTk()
    messagebox = _MissingTk()
    END = "end"
    MULTIPLE = "multiple"
    SINGLE = "single"
    Listbox = object


# --- Browser-Konfiguration ---
HOME = Path.home()
SEARCH_APP = Path("/Applications/Search.app")
SEARCH_PLIST = HOME / "Library/Preferences/com.officecommun.search.plist"
SEARCH_SUPPORT = HOME / "Library/Application Support/Search"
SEARCH_COLUMNS = ["keyword", "url", "short_name", "input_encodings", "is_active"]
BROWSERS = {
    "Chrome": HOME / "Library/Application Support/Google/Chrome",
    "Brave": HOME / "Library/Application Support/BraveSoftware/Brave-Browser",
    "Ego Lite": HOME / "Library/Application Support/Citro Labs/ego lite",
    "Search": SEARCH_SUPPORT,
}


def is_search_root(path: Path) -> bool:
    return Path(path) == SEARCH_SUPPORT


def is_search_profile(profile: Path) -> bool:
    return is_search_root(profile)


def search_available(root: Path | None = None, plist_file: Path | None = None) -> bool:
    if sys.platform != "darwin" and plist_file is None:
        return False
    plist = Path(plist_file) if plist_file is not None else SEARCH_PLIST
    if root is not None and Path(root) != SEARCH_SUPPORT:
        return Path(root).is_dir()
    return SEARCH_APP.exists() or plist.is_file() or SEARCH_SUPPORT.is_dir()


def profiles(browser_root: Path) -> list[Path]:
    """Profile eines Browser-Roots. Wirft PermissionError mit Hinweistext."""
    if is_search_root(browser_root):
        return [browser_root] if search_available(browser_root) else []
    if not browser_root.is_dir():
        return []
    try:
        found = sorted(
            (p for p in browser_root.iterdir() if p.is_dir() and (p / "Preferences").is_file()),
            key=lambda p: (p.name != "Default", p.name.lower()),
        )
    except PermissionError as error:
        raise PermissionError(
            f"macOS verweigert den Zugriff auf {browser_root}.\n\n"
            "Lösung: Systemeinstellungen → Datenschutz & Sicherheit → "
            "Vollzugriff → die aufrufende App (Terminal, iTerm, …) aktivieren "
            "und das Skript danach neu starten."
        ) from error
    return found


def browser_running(browser_name: str) -> bool:
    if browser_name == "Search":
        # Niemals `pgrep -fl Search` verwenden: das matcht macOS-Systemprozesse
        # wie PlaceholderSettingsSearchTermsIntents. Nur exakte Prozessnamen.
        result = subprocess.run(["pgrep", "-x", "Search"], capture_output=True, text=True)
        return bool(result.stdout.strip())
    patterns = {
        "Chrome": ["Google Chrome", "Google Chrome Helper"],
        "Brave": ["Brave Browser"],
        "Ego Lite": ["ego lite"],
    }
    search_patterns = patterns.get(browser_name, [browser_name])
    for pattern in search_patterns:
        result = subprocess.run(["pgrep", "-fl", pattern], capture_output=True, text=True)
        if result.stdout.strip():
            return True
    return False


def db_columns(connection: sqlite3.Connection) -> set[str]:
    return {row[1] for row in connection.execute("PRAGMA table_info(keywords)")}


def read_keywords(web_data: Path) -> tuple[list[str], list[dict[str, object]]]:
    if not web_data.is_file():
        return [], []
    # Ein laufender Browser hält Web Data (WAL) gesperrt. Deshalb wird
    # aus einer temporären Kopie gelesen, inklusive -wal/-shm, damit
    # noch nicht checkpointete Änderungen sichtbar werden.
    with tempfile.TemporaryDirectory(prefix="webdata-snapshot-") as temporary:
        snapshot = Path(temporary) / "Web Data"
        shutil.copy2(web_data, snapshot)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{web_data}{suffix}")
            if sidecar.is_file():
                shutil.copy2(sidecar, Path(f"{snapshot}{suffix}"))
        with sqlite3.connect(snapshot, timeout=30) as db:
            columns = sorted(db_columns(db))
            if not columns:
                return [], []
            rows = [dict(zip(columns, row)) for row in db.execute(f"SELECT {','.join(columns)} FROM keywords")]
    return columns, rows


def read_search_keywords(
    plist_file: Path | None = None,
    *,
    strict: bool = False,
) -> list[dict[str, object]]:
    """Liest Search-Suchkürzel aus `search.keywords` (Live oder Plist-Datei)."""
    if plist_file is not None:
        source = Path(plist_file)
        if not source.is_file():
            return []
        try:
            raw_plist = source.read_bytes()
        except OSError as error:
            if strict:
                raise RuntimeError(f"Search-Einstellungsdatei konnte nicht gelesen werden: {error}") from error
            return []
    else:
        if sys.platform != "darwin":
            return []
        try:
            result = subprocess.run(
                ["defaults", "export", "com.officecommun.search", "-"],
                capture_output=True,
            )
        except OSError as error:
            if strict:
                raise RuntimeError(f"Search-Einstellungen konnten nicht über `defaults` gelesen werden: {error}") from error
            return []
        if result.returncode != 0:
            stderr_text = result.stderr.decode("utf-8", errors="replace").strip()
            if not strict or "does not exist" in stderr_text.lower() or not SEARCH_PLIST.is_file():
                return []
            raise RuntimeError(f"Search-Einstellungen konnten nicht gelesen werden: {stderr_text or 'defaults export fehlgeschlagen'}")
        raw_plist = result.stdout
    if not raw_plist:
        return []
    try:
        data = plistlib.loads(raw_plist)
    except (ValueError, plistlib.InvalidFileException, expat.ExpatError) as error:
        if strict:
            raise RuntimeError(f"Search-Einstellungen konnten nicht geparst werden: {error}") from error
        return []
    if not isinstance(data, dict):
        if strict:
            raise RuntimeError("Ungültiges Format in den Search-Einstellungen.")
        return []
    raw = data.get("search.keywords")
    if raw is None:
        return []
    if isinstance(raw, list):
        value = raw
    elif isinstance(raw, (bytes, bytearray)):
        try:
            value = json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            if strict:
                raise RuntimeError(f"Beschädigte search.keywords-Daten: {error}") from error
            return []
    elif isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as error:
            if strict:
                raise RuntimeError(f"Beschädigte search.keywords-Daten: {error}") from error
            return []
    else:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def write_search_keywords(keywords: list[dict[str, object]], plist_file: Path | None = None) -> None:
    """Schreibt Search-Suchkürzel als UTF-8-JSON in `search.keywords`."""
    payload = json.dumps(keywords, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if plist_file is not None:
        target = Path(plist_file)
        data: dict[str, object] = {}
        if target.is_file() and target.stat().st_size > 0:
            try:
                loaded = plistlib.loads(target.read_bytes())
            except (OSError, ValueError, plistlib.InvalidFileException, expat.ExpatError) as error:
                raise RuntimeError(
                    f"Bestehende Search-Einstellungsdatei ist nicht lesbar und wird zum Schutz nicht überschrieben: {error}"
                ) from error
            if not isinstance(loaded, dict):
                raise RuntimeError("Ungültiges Format in der Search-Einstellungsdatei.")
            data = loaded
        data["search.keywords"] = payload
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
        return
    try:
        result = subprocess.run(
            ["defaults", "write", "com.officecommun.search", "search.keywords", "-data", payload.hex()],
            capture_output=True,
            text=True,
        )
    except OSError as error:
        raise RuntimeError(f"defaults write ist fehlgeschlagen: {error}") from error
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "defaults write ist fehlgeschlagen.")


def xml_value(parent: ET.Element, name: str, value: object) -> None:
    node = ET.SubElement(parent, "field", name=name)
    if value is None:
        node.set("type", "null")
    elif isinstance(value, bool):
        node.set("type", "bool")
        node.text = "true" if value else "false"
    elif isinstance(value, (int, float)):
        node.set("type", "number")
        node.text = str(value)
    else:
        node.set("type", "string")
        node.text = str(value)


def short_name_from_url(url: str, fallback: str) -> str:
    probe = url.replace("{searchTerms}", "SEARCHWORDSGOHERE").replace("%s", "SEARCHWORDSGOHERE")
    try:
        host = urlsplit(probe).hostname or ""
    except ValueError:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    return host or fallback


def export_search_xml(output: Path, plist_file: Path | None = None) -> Path:
    """Exportiert Search-Suchkürzel ins Chromium-kompatible XML-Format."""
    keywords = read_search_keywords(plist_file)
    root = ET.Element("browser-search-export", {"version": "1", "created": dt.datetime.now().isoformat()})
    provider = ET.SubElement(root, "default-search-provider")
    provider.text = json.dumps(None)
    engines = ET.SubElement(root, "search-engines")
    engines.set("columns", ",".join(SEARCH_COLUMNS))
    for item in keywords:
        keyword = item.get("keyword")
        template = item.get("template")
        if not isinstance(keyword, str) or not isinstance(template, str):
            continue
        url = template.replace("%s", "{searchTerms}")
        values: dict[str, object] = {
            "keyword": keyword,
            "url": url,
            "short_name": short_name_from_url(url, keyword),
            "input_encodings": "UTF-8",
            "is_active": 1,
        }
        engine = ET.SubElement(engines, "engine")
        for column in SEARCH_COLUMNS:
            xml_value(engine, column, values[column])
    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(output, encoding="utf-8", xml_declaration=True)
    return output


def export_xml(profile: Path, output: Path) -> str:
    if is_search_profile(profile):
        export_search_xml(output)
        return f"Export gespeichert: {output}"
    preferences = json.loads((profile / "Preferences").read_text(encoding="utf-8"))
    columns, rows = read_keywords(profile / "Web Data")
    root = ET.Element("browser-search-export", {"version": "1", "created": dt.datetime.now().isoformat()})
    provider = ET.SubElement(root, "default-search-provider")
    provider.text = json.dumps(preferences.get("default_search_provider"), ensure_ascii=False)
    engines = ET.SubElement(root, "search-engines")
    engines.set("columns", ",".join(columns))
    for row in rows:
        engine = ET.SubElement(engines, "engine")
        for column in columns:
            xml_value(engine, column, row.get(column))
    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(output, encoding="utf-8", xml_declaration=True)
    return f"Export gespeichert: {output}"


def parse_xml(source: Path) -> tuple[object, list[dict[str, object]]]:
    root = ET.parse(source).getroot()
    provider_node = root.find("default-search-provider")
    provider = json.loads(provider_node.text) if provider_node is not None and provider_node.text else None
    engines: list[dict[str, object]] = []
    for engine in root.findall("./search-engines/engine"):
        row: dict[str, object] = {}
        for field in engine.findall("field"):
            kind = field.get("type", "string")
            text = field.text or ""
            row[field.get("name", "")] = None if kind == "null" else (
                text == "true" if kind == "bool" else float(text) if kind == "number" and "." in text else int(text) if kind == "number" else text
            )
        if row.get("keyword") and row.get("url"):
            engines.append(row)
    return provider, engines


def convert_search_url(url: str) -> str:
    """Konvertiert Chromium-/Transfer-Platzhalter in Search-Templates."""
    value = str(url)
    value = value.replace("{google:baseURL}", "https://www.google.com/")
    value = value.replace("{inputEncoding}", "UTF-8")
    value = value.replace("{outputEncoding}", "UTF-8")
    value = value.replace("{searchTerms}", "%s")
    value = re.sub(r"\{[^{}]*\}", "", value)
    previous = None
    while previous != value:
        previous = value
        # Leere Query-Parameter (`key=`) entfernen, wertlose wie `?%s` behalten.
        value = re.sub(r"(?<=[?&])[^=&#?]+=(?=(?:&|#|$))", "", value)
        value = re.sub(r"\?{2,}", "?", value)
        value = re.sub(r"&{2,}", "&", value)
        value = re.sub(r"\?&+", "?", value)
        value = re.sub(r"&+(?=\?|#)", "", value)
        value = re.sub(r"[?&]+(?=#|$)", "", value)
    return value


def validate_search_url(url: str) -> bool:
    """Prüft, ob eine konvertierte URL von Search akzeptiert wird."""
    if url.count("%s") != 1:
        return False
    probe = url.replace("%s", "SEARCHWORDSGOHERE")
    try:
        parsed = urlsplit(probe)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    if "SEARCHWORDSGOHERE" in parsed.netloc or "%s" in parsed.netloc:
        return False
    if (
        "SEARCHWORDSGOHERE" not in parsed.path
        and "SEARCHWORDSGOHERE" not in parsed.query
        and "SEARCHWORDSGOHERE" not in parsed.fragment
    ):
        return False
    try:
        hostname = parsed.hostname or ""
    except ValueError:
        return False
    if not hostname or "SEARCHWORDSGOHERE" in hostname or "%s" in hostname:
        return False
    if any(character.isspace() for character in hostname):
        return False
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    if hostname.startswith(".") or hostname.endswith(".") or ".." in hostname:
        return False
    for label in hostname.split("."):
        if not label or label.startswith("-") or label.endswith("-"):
            return False
        if not all(character.isalnum() or character in "-_" for character in label):
            return False
    return True


def node_text(node: ET.Element, tag: str) -> str:
    child = node.find(tag)
    return "" if child is None or child.text is None else child.text.strip()


def parse_search_import_xml(source: Path) -> list[dict[str, object]]:
    """Liest XML im browser-search-export- oder search-shortcuts-Format."""
    root = ET.parse(source).getroot()
    rows: list[dict[str, object]] = []
    if root.tag == "browser-search-export":
        _, engines = parse_xml(source)
        return engines
    if root.tag != "search-shortcuts":
        raise ValueError("Nicht unterstütztes XML-Format.")
    if root.attrib.get("version") != "1":
        raise ValueError("Nicht unterstützte XML-Version.")
    for node in root.findall("shortcut"):
        rows.append(
            {
                "keyword": node_text(node, "keyword"),
                "url": node_text(node, "url"),
                "short_name": node_text(node, "name"),
                "input_encodings": node_text(node, "input-encodings") or "UTF-8",
            }
        )
    default_node = root.find("default-search")
    if default_node is not None:
        default_row = {
            "keyword": node_text(default_node, "keyword"),
            "url": node_text(default_node, "url"),
            "short_name": node_text(default_node, "name"),
            "input_encodings": node_text(default_node, "input-encodings") or "UTF-8",
        }
        default_keyword = str(default_row["keyword"]).casefold()
        if default_keyword and not any(
            str(row.get("keyword", "")).casefold() == default_keyword for row in rows
        ):
            rows.append(default_row)
    return rows


def prepare_search_import(rows: list[dict[str, object]]) -> tuple[list[tuple[str, str]], int]:
    candidates: list[tuple[str, str]] = []
    skipped = 0
    for row in rows:
        is_active = row.get("is_active")
        if is_active is not None:
            try:
                if int(is_active) == 2:
                    skipped += 1
                    continue
            except (TypeError, ValueError):
                pass
        keyword = row.get("keyword")
        keyword = keyword if isinstance(keyword, str) else ""
        if not keyword.strip() or any(character.isspace() for character in keyword):
            skipped += 1
            continue
        url = row.get("url")
        url = url if isinstance(url, str) else ""
        converted = convert_search_url(url)
        if not validate_search_url(converted):
            skipped += 1
            continue
        candidates.append((keyword, converted))
    return candidates, skipped


def merge_search_keywords(
    existing: list[dict[str, object]], candidates: list[tuple[str, str]]
) -> tuple[list[dict[str, object]], int, int]:
    merged = [dict(item) for item in existing]
    index: dict[str, int] = {}
    for position, item in enumerate(merged):
        keyword = item.get("keyword")
        if isinstance(keyword, str):
            index.setdefault(keyword.casefold(), position)
    added = 0
    updated = 0
    for keyword, template in candidates:
        key = keyword.casefold()
        if key in index:
            position = index[key]
            item = dict(merged[position])
            item["template"] = template
            if not item.get("id"):
                item["id"] = str(uuid.uuid4()).upper()
            merged[position] = item
            updated += 1
        else:
            merged.append(
                {"id": str(uuid.uuid4()).upper(), "keyword": keyword, "template": template}
            )
            index[key] = len(merged) - 1
            added += 1
    return merged, added, updated


def backup(profile: Path) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = profile / "Search-Migration-Backups"
    target = base / stamp
    # Zwei Importe in derselben Sekunde dürfen nicht kollidieren.
    counter = 2
    while target.exists():
        target = base / f"{stamp}-{counter}"
        counter += 1
    target.mkdir(parents=True)
    for name in ("Preferences", "Web Data"):
        source = profile / name
        if source.is_file():
            shutil.copy2(source, target / name)
    return target


def atomic_json_write(path: Path, value: object) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def backup_search(
    keywords: list[dict[str, object]],
    plist_file: Path | None = None,
    profile: Path | None = None,
) -> Path:
    root = Path(profile) if profile is not None else SEARCH_SUPPORT
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = root / "Search-Migration-Backups"
    target = base / stamp
    counter = 2
    while target.exists():
        target = base / f"{stamp}-{counter}"
        counter += 1
    target.mkdir(parents=True)
    atomic_json_write(target / "search-keywords.json", keywords)
    source_plist = Path(plist_file) if plist_file is not None else SEARCH_PLIST
    if source_plist.is_file():
        shutil.copy2(source_plist, target / "com.officecommun.search.plist")
    return target


def import_search_xml(
    source: Path,
    plist_file: Path | None = None,
    profile: Path | None = None,
) -> tuple[str, Path]:
    rows = parse_search_import_xml(source)
    if not rows:
        raise ValueError("Die XML-Datei enthält keine gültigen Suchmaschinen.")
    candidates, skipped = prepare_search_import(rows)
    existing = read_search_keywords(plist_file, strict=True)
    backup_path = backup_search(existing, plist_file, profile)
    merged, added, updated = merge_search_keywords(existing, candidates)
    try:
        write_search_keywords(merged, plist_file)
    except Exception as error:
        raise RuntimeError(
            f"Import fehlgeschlagen ({type(error).__name__}: {error}).\n"
            f"Das unveränderte Backup liegt hier: {backup_path}"
        ) from error
    message = (
        f"Import abgeschlossen: {added} importiert, {updated} aktualisiert, "
        f"{skipped} übersprungen. Backup: {backup_path}"
    )
    return message, backup_path


def import_xml(profile: Path, source: Path) -> tuple[str, Path]:
    if is_search_profile(profile):
        return import_search_xml(source, profile=profile)
    provider, engines = parse_xml(source)
    if not engines:
        raise ValueError("Die XML-Datei enthält keine gültigen Suchmaschinen.")
    backup_path = backup(profile)
    try:
        preferences_path = profile / "Preferences"
        preferences = json.loads(preferences_path.read_text(encoding="utf-8"))
        preferences["default_search_provider"] = provider
        atomic_json_write(preferences_path, preferences)

        web_data = profile / "Web Data"
        with sqlite3.connect(web_data, timeout=30) as db:
            columns = db_columns(db)
            for row in engines:
                keyword = row["keyword"]
                existing = db.execute("SELECT id FROM keywords WHERE keyword = ?", (keyword,)).fetchone()
                # url_hash nicht übernehmen: pro Browser berechnet, sonst
                # kollidiert der Import mit der lokalen Historie.
                updates = {
                    key: value
                    for key, value in row.items()
                    if key in columns and key not in {"id", "url_hash"}
                }
                if existing:
                    if not updates:
                        continue
                    assignments = ",".join(f"{key} = ?" for key in updates)
                    db.execute(f"UPDATE keywords SET {assignments} WHERE id = ?", (*updates.values(), existing[0]))
                else:
                    inserts = {key: value for key, value in updates.items() if key in {"short_name", "keyword", "url", "favicon_url", "input_encodings", "suggest_url"}}
                    names = ",".join(inserts)
                    marks = ",".join("?" for _ in inserts)
                    db.execute(f"INSERT INTO keywords ({names}) VALUES ({marks})", tuple(inserts.values()))
            db.commit()
    except Exception as error:
        raise RuntimeError(
            f"Import fehlgeschlagen: {type(error).__name__}: {error}\n"
            f"Das unveränderte Backup liegt hier: {backup_path}"
        ) from error
    return f"Import abgeschlossen ({len(engines)} Suchmaschinen). Backup: {backup_path}", backup_path


# --- GUI ---
class SearchMigrationApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Suchkürzel-Migration")
        self.geometry("700x500")
        self.resizable(False, False)

        self.selected_browsers: list[str] = []
        self.selected_profile: Path | None = None
        self.export_file: Path | None = None

        self._build_ui()
        self._scan_browsers()

    def _build_ui(self) -> None:
        # Modus-Auswahl
        mode_frame = ttk.LabelFrame(self, text="Modus", padding=10)
        mode_frame.pack(fill="x", padx=10, pady=(10, 5))

        self.mode_var = tk.StringVar(value="export")
        ttk.Radiobutton(mode_frame, text="Export (Suchkürzel sichern)", variable=self.mode_var, value="export", command=self._on_mode_change).pack(side="left", padx=10)
        ttk.Radiobutton(mode_frame, text="Import (Suchkürzel einspielen)", variable=self.mode_var, value="import", command=self._on_mode_change).pack(side="left", padx=10)

        # Browser-Auswahl
        browser_frame = ttk.LabelFrame(self, text="Browser & Profil", padding=10)
        browser_frame.pack(fill="both", expand=True, padx=10, pady=5)

        # Linke Seite: Browser-Liste
        left_frame = ttk.Frame(browser_frame)
        left_frame.pack(side="left", fill="y", padx=(0, 10))

        ttk.Label(left_frame, text="Browser:").pack(anchor="w")
        self.browser_listbox = Listbox(left_frame, selectmode=MULTIPLE, height=6, exportselection=False)
        self.browser_listbox.pack(fill="x", pady=5)
        self.browser_listbox.bind("<<ListboxSelect>>", self._on_browser_select)

        ttk.Label(left_frame, text="Profil:").pack(anchor="w", pady=(10, 0))
        self.profile_listbox = Listbox(left_frame, selectmode=SINGLE, height=4)
        self.profile_listbox.pack(fill="x", pady=5)
        self.profile_listbox.bind("<<ListboxSelect>>", self._on_profile_select)

        # Rechte Seite: Status
        right_frame = ttk.Frame(browser_frame)
        right_frame.pack(side="left", fill="both", expand=True)

        ttk.Label(right_frame, text="Gefundene Suchmaschinen:").pack(anchor="w")
        self.engines_listbox = Listbox(right_frame, height=8)
        self.engines_listbox.pack(fill="both", expand=True, pady=5)

        # Datei-Auswahl
        file_frame = ttk.LabelFrame(self, text="XML-Datei", padding=10)
        file_frame.pack(fill="x", padx=10, pady=5)

        self.file_var = tk.StringVar(value="Keine Datei ausgewählt")
        ttk.Label(file_frame, textvariable=self.file_var).pack(side="left", fill="x", expand=True)
        ttk.Button(file_frame, text="Auswählen...", command=self._select_file).pack(side="right", padx=(5, 0))

        # Status & Aktionen
        action_frame = ttk.Frame(self)
        action_frame.pack(fill="x", padx=10, pady=10)

        self.status_var = tk.StringVar(value="Bereit")
        self.status_label = ttk.Label(action_frame, textvariable=self.status_var, foreground="blue")
        self.status_label.pack(side="left")

        ttk.Button(action_frame, text="Ausführen", command=self._execute).pack(side="right")

    def _scan_browsers(self) -> None:
        self.browser_listbox.delete(0, END)
        self.available_browsers: list[tuple[str, Path]] = []

        for name, root in BROWSERS.items():
            try:
                found = profiles(root)
            except PermissionError:
                self.available_browsers.append(None)
                self.browser_listbox.insert(END, f"{name} (kein Zugriff)")
                self.browser_listbox.itemconfig(END, fg="red")
                continue
            if found:
                # Wichtig: den Browser-Root ablegen, nicht found[0] (= ein Profil).
                # Sonst liefert profiles(root) in _on_browser_select nichts.
                self.available_browsers.append((name, root))
                if name == "Search":
                    self.browser_listbox.insert(END, "Search (1 Profil)")
                else:
                    self.browser_listbox.insert(END, f"{name} ({len(found)} Profile)")
                self.browser_listbox.itemconfig(END, fg="black")
            else:
                self.available_browsers.append(None)
                self.browser_listbox.insert(END, f"{name} (nicht gefunden)")
                self.browser_listbox.itemconfig(END, fg="gray")

        for index, entry in enumerate(self.available_browsers):
            if entry is not None:
                self.browser_listbox.selection_clear(0, END)
                self.browser_listbox.select_set(index)
                self._on_browser_select(None)
                break

    def _on_browser_select(self, event) -> None:
        selection = self.browser_listbox.curselection()
        if not selection:
            return
        entry = self.available_browsers[selection[0]]
        if entry is None:
            return
        name, root = entry
        self.profile_listbox.delete(0, END)

        for profile in profiles(root):
            self.profile_listbox.insert(END, "Standard" if is_search_profile(profile) else profile.name)

        if self.profile_listbox.size() > 0:
            self.profile_listbox.select_set(0)
            self._on_profile_select(None)

    def _on_profile_select(self, event) -> None:
        selection = self.browser_listbox.curselection()
        if not selection:
            return
        entry = self.available_browsers[selection[0]]
        if entry is None:
            return
        name, root = entry
        profiles_found = profiles(root)

        profile_sel = self.profile_listbox.curselection()
        if not profile_sel:
            return

        profile = profiles_found[profile_sel[0]]
        self.selected_profile = profile
        self.selected_browser = name

        # Suchmaschinen laden
        self.engines_listbox.delete(0, END)
        try:
            if is_search_profile(profile):
                rows = read_search_keywords()
                for row in rows:
                    keyword = row.get("keyword", "")
                    template = row.get("template", "")
                    self.engines_listbox.insert(END, f"{keyword}: {template}")
                self.status_label.config(foreground="blue")
                self.status_var.set(f"{len(rows)} Suchkürzel in {name} gefunden")
                return
            _, rows = read_keywords(profile / "Web Data")
            for row in rows:
                keyword = row.get("keyword", "")
                short_name = row.get("short_name", "")
                self.engines_listbox.insert(END, f"{keyword}: {short_name}")
            self.status_label.config(foreground="blue")
            self.status_var.set(f"{len(rows)} Suchmaschinen in {name} gefunden")
        except PermissionError:
            self.status_label.config(foreground="red")
            self.status_var.set(f"PermissionError: Bitte {name} schließen oder Full Disk Access erlauben")
        except Exception as e:
            self.status_var.set(f"Fehler: {e}")

    def _on_mode_change(self) -> None:
        # Dateiauswahl zurücksetzen, ohne sofort einen Dialog zu öffnen.
        self.export_file = None
        self.file_var.set("Keine Datei ausgewählt")

    def _select_file(self) -> None:
        mode = self.mode_var.get()
        if mode == "export":
            path = filedialog.asksaveasfilename(
                title="Export-Datei speichern",
                defaultextension=".xml",
                filetypes=[("XML-Dateien", "*.xml"), ("Alle Dateien", "*.*")],
                initialdir=str(HOME / "Desktop"),
            )
        else:
            path = filedialog.askopenfilename(
                title="Import-Datei auswählen",
                filetypes=[("XML-Dateien", "*.xml"), ("Alle Dateien", "*.*")],
                initialdir=str(HOME / "Desktop"),
            )
        if path:
            self.export_file = Path(path)
            self.file_var.set(path)

    def _execute(self) -> None:
        mode = self.mode_var.get()
        profile = self.selected_profile

        if not profile:
            messagebox.showwarning("Fehler", "Bitte zuerst Browser und Profil auswählen.")
            return

        if not self.export_file:
            messagebox.showwarning("Fehler", "Bitte zuerst eine XML-Datei auswählen.")
            return

        browser = getattr(self, "selected_browser", "Unbekannt")

        # Warnung bei laufendem Browser: Änderungen können vom Browser
        # überschrieben werden und wirken erst nach einem Neustart.
        if browser_running(browser):
            if not messagebox.askyesno(
                "Browser läuft",
                f"{browser} läuft noch.\n\n"
                "Änderungen können vom laufenden Browser überschrieben werden\n"
                "und wirken erst nach einem Neustart des Browsers.\n\n"
                "Trotzdem fortfahren?",
            ):
                return

        try:
            if mode == "export":
                result = export_xml(profile, self.export_file)
                messagebox.showinfo("Erfolg", result)
            else:
                result, _ = import_xml(profile, self.export_file)
                messagebox.showinfo("Erfolg", result)

            self.status_var.set("Fertig!")

        except PermissionError:
            messagebox.showerror("PermissionError", f"Kein Zugriff auf {browser}-Daten.\n\nLösungen:\n1. {browser} vollständig beenden\n2. Bei Chrome: Full Disk Access in Systemeinstellungen → Datenschutz → Terminal erlauben")
        except Exception as e:
            messagebox.showerror("Fehler", str(e))
            self.status_var.set(f"Fehler: {e}")


if __name__ == "__main__":
    app = SearchMigrationApp()
    app.mainloop()
