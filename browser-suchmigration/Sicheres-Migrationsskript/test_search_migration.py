#!/usr/bin/env python3
"""Tests für die Search-Unterstützung der sicheren Suchkürzel-Migration."""

from __future__ import annotations

import json
import plistlib
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sichere_suchkuerzel_migration as cli
import sichere_suchkuerzel_migration_gui as gui


def write_keywords(plist_file: Path, keywords: list[dict[str, object]], extra: dict[str, object] | None = None) -> None:
    data: dict[str, object] = dict(extra or {})
    data["search.keywords"] = json.dumps(keywords, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    plist_file.parent.mkdir(parents=True, exist_ok=True)
    plist_file.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))


def make_chromium_xml(path: Path, engines: list[dict[str, object]]) -> None:
    root = ET.Element("browser-search-export", {"version": "1", "created": "2026-01-01T00:00:00"})
    provider = ET.SubElement(root, "default-search-provider")
    provider.text = "null"
    container = ET.SubElement(root, "search-engines")
    for row in engines:
        engine = ET.SubElement(container, "engine")
        for name, value in row.items():
            field = ET.SubElement(engine, "field", name=name)
            if isinstance(value, int):
                field.set("type", "number")
                field.text = str(value)
            else:
                field.set("type", "string")
                field.text = str(value)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


class SearchMigrationTests(unittest.TestCase):
    def test_search_export_xml_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            plist_file = base / "com.officecommun.search.plist"
            keywords = [
                {
                    "id": "11111111-1111-4111-8111-111111111111",
                    "keyword": "yt",
                    "template": "https://www.youtube.com/results?search_query=%s",
                },
                {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "keyword": "wp",
                    "template": "https://de.wikipedia.org/w/index.php?search=%s",
                },
            ]
            write_keywords(plist_file, keywords)
            output = base / "search-export.xml"

            cli.export_search_xml(output, plist_file=plist_file)
            provider, engines = cli.parse_xml(output)

            self.assertIsNone(provider)
            self.assertEqual(len(engines), 2)
            self.assertEqual(engines[0]["keyword"], "yt")
            self.assertEqual(engines[0]["url"], "https://www.youtube.com/results?search_query={searchTerms}")
            self.assertEqual(engines[0]["short_name"], "youtube.com")
            self.assertEqual(engines[0]["input_encodings"], "UTF-8")
            self.assertEqual(engines[0]["is_active"], 1)
            self.assertEqual(engines[1]["short_name"], "de.wikipedia.org")

            gui_output = base / "gui-export.xml"
            gui.export_search_xml(gui_output, plist_file=plist_file)
            _, gui_engines = gui.parse_xml(gui_output)
            self.assertEqual(len(gui_engines), 2)
            self.assertEqual(gui_engines[0]["url"], "https://www.youtube.com/results?search_query={searchTerms}")

    def test_chromium_import_into_search_merges_backup_and_skips(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            plist_file = base / "com.officecommun.search.plist"
            profile = base / "Application Support" / "Search"
            existing = [
                {
                    "id": "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
                    "keyword": "g",
                    "template": "https://old.example/?q=%s",
                },
                {
                    "id": "BBBBBBBB-BBBB-4BBB-8BBB-BBBBBBBBBBBB",
                    "keyword": "keep",
                    "template": "https://keep.example/search?%s",
                },
            ]
            write_keywords(plist_file, existing, {"other": "bleibt"})
            source = base / "chromium.xml"
            make_chromium_xml(
                source,
                [
                    {
                        "keyword": "g",
                        "url": "{google:baseURL}search?q={searchTerms}&ie={inputEncoding}&",
                        "short_name": "Google",
                        "input_encodings": "UTF-8",
                        "is_active": 1,
                    },
                    {
                        "keyword": "ddg",
                        "url": "https://duckduckgo.com/?q={searchTerms}&ia=web",
                        "short_name": "DuckDuckGo",
                        "input_encodings": "UTF-8",
                        "is_active": 1,
                    },
                    {
                        "keyword": "brave",
                        "url": "brave://settings/search?q={searchTerms}",
                        "short_name": "Brave",
                        "input_encodings": "UTF-8",
                        "is_active": 1,
                    },
                    {
                        "keyword": "has space",
                        "url": "https://x.example/?q={searchTerms}",
                        "short_name": "X",
                        "input_encodings": "UTF-8",
                        "is_active": 1,
                    },
                    {
                        "keyword": "off",
                        "url": "https://off.example/?q={searchTerms}",
                        "short_name": "Off",
                        "input_encodings": "UTF-8",
                        "is_active": 2,
                    },
                    {
                        "keyword": "host",
                        "url": "https://%s.example.com/?q={searchTerms}",
                        "short_name": "Host",
                        "input_encodings": "UTF-8",
                        "is_active": 1,
                    },
                    {
                        "keyword": "user",
                        "url": "https://user%s@example.com/?q=1",
                        "short_name": "User",
                        "input_encodings": "UTF-8",
                        "is_active": 1,
                    },
                ],
            )

            message, backup_path = cli.import_search_xml(source, plist_file=plist_file, profile=profile)

            self.assertIn("1 importiert", message)
            self.assertIn("1 aktualisiert", message)
            self.assertIn("5 übersprungen", message)
            result = cli.read_search_keywords(plist_file)
            by_keyword = {item["keyword"]: item for item in result}
            self.assertEqual(set(by_keyword), {"g", "keep", "ddg"})
            self.assertEqual(by_keyword["g"]["id"], "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA")
            self.assertEqual(by_keyword["g"]["template"], "https://www.google.com/search?q=%s&ie=UTF-8")
            self.assertEqual(by_keyword["keep"]["template"], "https://keep.example/search?%s")
            self.assertRegex(str(by_keyword["ddg"]["id"]), r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")
            self.assertEqual(by_keyword["ddg"]["template"], "https://duckduckgo.com/?q=%s&ia=web")

            self.assertTrue((backup_path / "search-keywords.json").is_file())
            self.assertTrue((backup_path / "com.officecommun.search.plist").is_file())
            self.assertEqual(json.loads((backup_path / "search-keywords.json").read_text(encoding="utf-8")), existing)
            raw_plist = plistlib.loads(plist_file.read_bytes())
            self.assertEqual(raw_plist.get("other"), "bleibt")

    def test_search_shortcuts_xml_import(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            plist_file = base / "com.officecommun.search.plist"
            profile = base / "Search"
            source = base / "transfer.xml"
            root = ET.Element("search-shortcuts", {"version": "1", "exported-at": "2026-01-01T00:00:00+00:00", "source": "test"})
            default = ET.SubElement(root, "default-search")
            for tag, text in (
                ("name", "Google"),
                ("keyword", "g"),
                ("url", "{google:baseURL}search?q={searchTerms}"),
                ("input-encodings", "UTF-8"),
            ):
                ET.SubElement(default, tag).text = text
            shortcut = ET.SubElement(root, "shortcut")
            for tag, text in (
                ("name", "DuckDuckGo"),
                ("keyword", "ddg"),
                ("url", "https://duckduckgo.com/?q={searchTerms}"),
                ("input-encodings", "UTF-8"),
            ):
                ET.SubElement(shortcut, tag).text = text
            ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)

            message, backup_path = gui.import_search_xml(source, plist_file=plist_file, profile=profile)

            self.assertIn("2 importiert", message)
            self.assertTrue(backup_path.is_dir())
            result = gui.read_search_keywords(plist_file)
            by_keyword = {item["keyword"]: item for item in result}
            self.assertEqual(by_keyword["g"]["template"], "https://www.google.com/search?q=%s")
            self.assertEqual(by_keyword["ddg"]["template"], "https://duckduckgo.com/?q=%s")
            for item in result:
                self.assertRegex(
                    str(item["id"]),
                    r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$",
                )

    def test_convert_template_cleaning(self) -> None:
        self.assertEqual(
            cli.convert_search_url("https://example.com/?q={searchTerms}&ie={inputEncoding}&"),
            "https://example.com/?q=%s&ie=UTF-8",
        )
        self.assertEqual(
            cli.convert_search_url("https://example.com/??q={searchTerms}&foo="),
            "https://example.com/?q=%s",
        )
        self.assertEqual(cli.convert_search_url("https://example.com/?%s"), "https://example.com/?%s")
        self.assertEqual(
            cli.convert_search_url("https://example.com/?q={searchTerms}&unknown={google:foo}"),
            "https://example.com/?q=%s",
        )
        self.assertFalse(cli.validate_search_url("https://%s.example.com/?q=1"))
        self.assertFalse(cli.validate_search_url("brave://search?q=%s"))
        self.assertFalse(cli.validate_search_url("https://example.com/search"))
        self.assertTrue(cli.validate_search_url("https://example.com/search?q=%s"))
        self.assertTrue(cli.validate_search_url("https://example.com/search;q=%s"))
        self.assertTrue(cli.validate_search_url("http://[::1]:8080/search?q=%s"))
        self.assertFalse(cli.validate_search_url("https://exa mple.com/search?q=%s"))
        self.assertFalse(cli.validate_search_url("https://[bad/search?q=%s"))

    def test_corrupt_plist_raises_on_strict_read_and_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            corrupt = Path(tmp) / "corrupt.plist"
            corrupt.write_text("<?xml version='1.0'?><plist><broken", encoding="utf-8")
            for module in (cli, gui):
                self.assertEqual(module.read_search_keywords(corrupt), [])
                with self.assertRaises(RuntimeError):
                    module.read_search_keywords(corrupt, strict=True)
                with self.assertRaises(RuntimeError):
                    module.write_search_keywords([], corrupt)

    def test_browser_running_search_uses_pgrep_x(self) -> None:
        completed = mock.Mock(stdout="", returncode=1)
        for module in (cli, gui):
            with mock.patch("subprocess.run", return_value=completed) as run:
                self.assertFalse(module.browser_running("Search"))
                run.assert_called_once_with(["pgrep", "-x", "Search"], capture_output=True, text=True)


if __name__ == "__main__":
    unittest.main()
