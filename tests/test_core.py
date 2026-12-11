"""Unit tests for TorrentSearch core parsing, nova3 formatting, and deduplication."""

import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.magnet import normalize_magnet_link, torrent_bytes_to_magnet
from app.models import (
    AppConfig,
    TorrentResult,
    deduplicate_results,
    extract_infohash,
    format_size,
    parse_pretty_printer_line,
)
from app.search_engine import SearchManager
from app.wiki_sync import (
    inspect_plugin_in_subprocess,
    normalize_download_url,
    parse_unofficial_wiki,
    parse_wiki_date,
    select_working_candidates,
    validate_plugin_source,
)
from nova3 import novaprinter


SAMPLE_MEDIAWIKI = """
== Read First ==
Intro text

== Plugins for Public Sites ==
{|class="sortable"
|-
! Search Engine
! Author
! Version
! Last update
! Download link
! Comments
|-
| [[https://example.com/icon.png]] [https://animetosho.org/ animetosho.org]
| [https://github.com/AlaaBrahim AlaaBrahim]
| 1.1.0
| 14/Nov<br>2024
| [https://raw.githubusercontent.com/AlaaBrahim/repo/main/animetosho.py Download]
| ✔ qbt 4.5.x / Python 3.x.x
|-
| [[https://example.com/icon2.png]] [https://animetosho.xyz/ Anime Tosho]
| [https://github.com/Phlexis96 Phlexis96]
| 1.2.1
| 26/Sep<br>2026
| [https://github.com/Phlexis96/repo/blob/main/animetosho.py Download]
| ✔ qbt 5.x / Python 3.x
|-
| [https://bt4gprx.com/ bt4gprx]
| [https://github.com/TuckerWarlock TuckerWarlock]
| 2.0
| 27/Aug<br>2023
| [https://raw.githubusercontent.com/TuckerWarlock/repo/main/bt4gprx.py Download]
| ✔ qbt 4.5.x <br>❗ Cloudflare warning
|-
| [https://sukebei.example/ sukebei]
| [https://github.com/author author]
| 1.0
| 01/Jan/2020
| [https://raw.githubusercontent.com/author/repo/main/sukebei.py Download]
| ✔ qbt 4.0 <br>✖ broken
|}

== Plugins for Private Sites ==
Private table here
"""


class TestWikiSync(unittest.TestCase):
    def test_parse_wiki_date(self) -> None:
        self.assertEqual(parse_wiki_date("14/Nov<br>2024"), "2024-11-14")
        self.assertEqual(parse_wiki_date("4/Aug 2026"), "2026-08-04")
        self.assertEqual(parse_wiki_date("07/Nov/2024"), "2024-11-07")
        self.assertEqual(parse_wiki_date("2025-05-01"), "2025-05-01")

    def test_normalize_github_blob(self) -> None:
        raw = normalize_download_url("https://github.com/user/repo/blob/main/dir/test.py")
        self.assertEqual(raw, "https://raw.githubusercontent.com/user/repo/main/dir/test.py")

    def test_parse_unofficial_wiki_and_dedup(self) -> None:
        catalog = parse_unofficial_wiki(SAMPLE_MEDIAWIKI)
        self.assertEqual(len(catalog), 4)
        statuses = {p.display_name: p.status for p in catalog}
        self.assertEqual(statuses["animetosho.org"], "ok")
        self.assertEqual(statuses["Anime Tosho"], "ok")
        self.assertEqual(statuses["bt4gprx"], "warn")
        self.assertEqual(statuses["sukebei"], "broken")

        grouped = select_working_candidates(catalog)
        self.assertEqual(list(grouped.keys()), ["animetosho"])
        # Newest (2026-09-26, v1.2.1) must be first
        self.assertEqual(grouped["animetosho"][0].author, "Phlexis96")
        self.assertEqual(
            grouped["animetosho"][0].download_url,
            "https://raw.githubusercontent.com/Phlexis96/repo/main/animetosho.py",
        )
        # Older fork remains as fallback
        self.assertEqual(grouped["animetosho"][1].author, "AlaaBrahim")

    def test_validate_plugin_source(self) -> None:
        valid_src = "class demo:\n    url = 'https://example.com'\n    def search(self, what, cat='all'):\n        pass\n"
        ok, err = validate_plugin_source(valid_src, "demo.py")
        self.assertTrue(ok, err)

        html_src = "<!DOCTYPE html><html><body>404</body></html>"
        ok_html, _ = validate_plugin_source(html_src, "demo.py")
        self.assertFalse(ok_html)

        no_search_src = "class demo:\n    pass\n"
        ok_ns, _ = validate_plugin_source(no_search_src, "demo.py")
        self.assertFalse(ok_ns)


class TestNovaPrinterAndModels(unittest.TestCase):
    def test_any_size_to_bytes(self) -> None:
        self.assertEqual(novaprinter.anySizeToBytes("1 KB"), 1024)
        self.assertEqual(novaprinter.anySizeToBytes("2.5 GB"), round(2.5 * (1024**3)))
        self.assertEqual(novaprinter.anySizeToBytes("1,024 MB"), 1024 * (1024**2))
        self.assertEqual(novaprinter.anySizeToBytes("unknown"), -1)

    def test_pretty_printer_and_parse(self) -> None:
        buf = io.BytesIO()
        fake_stdout = io.TextIOWrapper(buf, encoding="utf-8")
        with patch.object(sys, "stdout", fake_stdout):
            novaprinter.prettyPrinter({
                "link": "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567",
                "name": "Ubuntu 24.04 | LTS",
                "size": "4.5 GB",
                "seeds": "120",
                "leech": 15,
                "engine_url": "https://example.com",
                "desc_link": "https://example.com/t/1",
                "pub_date": 1700000000,
            })
        line = buf.getvalue().decode("utf-8").strip()
        parsed = parse_pretty_printer_line(line, "ExampleEngine")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.name, "Ubuntu 24.04 | LTS")
        self.assertEqual(parsed.seeds, 120)
        self.assertEqual(parsed.leech, 15)
        self.assertEqual(parsed.infohash, "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(format_size(parsed.size_bytes), "4.50 GB")

    def test_deduplicate_results_keeps_highest_seeds(self) -> None:
        ih = "abcdef0123456789abcdef0123456789abcdef01"
        r1 = TorrentResult(
            link=f"magnet:?xt=urn:btih:{ih.upper()}&dn=a",
            name="File A",
            size_bytes=1000,
            size_display="1000 B",
            seeds=10,
            leech=2,
            engine_url="https://a.example",
            desc_link="",
            pub_date=-1,
            pub_date_display="-",
            engine_name="EngineA",
            infohash=extract_infohash(f"magnet:?xt=urn:btih:{ih.upper()}"),
        )
        r2 = TorrentResult(
            link=f"magnet:?xt=urn:btih:{ih}&dn=b",
            name="File A",
            size_bytes=1000,
            size_display="1000 B",
            seeds=85,
            leech=5,
            engine_url="https://b.example",
            desc_link="",
            pub_date=-1,
            pub_date_display="-",
            engine_name="EngineB",
            infohash=extract_infohash(f"magnet:?xt=urn:btih:{ih}"),
        )
        deduped = deduplicate_results([r1, r2])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].seeds, 85)
        self.assertEqual(deduped[0].engine_name, "EngineB")


def _bencode(val: object) -> bytes:
    if isinstance(val, int):
        return f"i{val}e".encode("ascii")
    if isinstance(val, bytes):
        return f"{len(val)}:".encode("ascii") + val
    if isinstance(val, str):
        b = val.encode("utf-8")
        return f"{len(b)}:".encode("ascii") + b
    if isinstance(val, list):
        return b"l" + b"".join(_bencode(x) for x in val) + b"e"
    if isinstance(val, dict):
        items = sorted(
            ((k.encode("utf-8") if isinstance(k, str) else k), v)
            for k, v in val.items()
        )
        return b"d" + b"".join(_bencode(k) + _bencode(v) for k, v in items) + b"e"
    raise TypeError(type(val))


class TestMagnetGeneration(unittest.TestCase):
    def test_v1_torrent_bytes_to_magnet(self) -> None:
        info = {
            b"length": 123456,
            b"name": "Ubuntu 24.04 中文測試.iso".encode("utf-8"),
            b"piece length": 262144,
            b"pieces": b"\x00" * 20,
        }
        raw_info = _bencode(info)
        expected_btih = hashlib.sha1(raw_info).hexdigest()
        torrent_data = _bencode({
            b"announce": b"udp://tracker.example.com:6969/announce",
            b"announce-list": [
                [b"udp://tracker.example.com:6969/announce"],
                [b"https://tracker2.example.org/announce"],
            ],
            b"info": info,
        })

        magnet = torrent_bytes_to_magnet(torrent_data)
        self.assertIn(f"xt=urn:btih:{expected_btih}", magnet)
        self.assertIn("dn=Ubuntu%2024.04%20%E4%B8%AD%E6%96%87%E6%B8%AC%E8%A9%A6.iso", magnet)
        self.assertEqual(magnet.count("tr="), 2)
        self.assertIn("tr=udp%3A%2F%2Ftracker.example.com%3A6969%2Fannounce", magnet)
        self.assertIn("tr=https%3A%2F%2Ftracker2.example.org%2Fannounce", magnet)

    def test_v2_torrent_bytes_to_magnet(self) -> None:
        info = {
            b"file tree": {b"demo.bin": {b"": {b"length": 4, b"pieces root": b"\x11" * 32}}},
            b"meta version": 2,
            b"name": b"demo-v2",
            b"piece length": 16384,
        }
        raw_info = _bencode(info)
        expected_btmh = hashlib.sha256(raw_info).hexdigest()
        torrent_data = _bencode({b"info": info})

        magnet = torrent_bytes_to_magnet(torrent_data)
        self.assertIn(f"xt=urn:btmh:1220{expected_btmh}", magnet)
        self.assertNotIn("urn:btih:", magnet)
        self.assertIn("dn=demo-v2", magnet)

    def test_invalid_torrent_payload_raises(self) -> None:
        with self.assertRaises(ValueError):
            torrent_bytes_to_magnet(b"<!DOCTYPE html><html>404</html>")
        with self.assertRaises(ValueError):
            torrent_bytes_to_magnet(_bencode({b"comment": b"no info"}))

    def test_normalize_magnet_link(self) -> None:
        raw = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"
        with_dn = normalize_magnet_link(raw, fallback_name="My Release")
        self.assertEqual(with_dn, f"{raw}&dn=My%20Release")
        self.assertEqual(normalize_magnet_link(with_dn, fallback_name="Other"), with_dn)

    def test_resolve_magnet_links_batch_mixed_and_ordered(self) -> None:
        info = {
            b"length": 100,
            b"name": b"SampleFromTorrent",
            b"piece length": 16384,
            b"pieces": b"\xab" * 20,
        }
        expected_btih = hashlib.sha1(_bencode(info)).hexdigest()
        torrent_bytes = _bencode({b"info": info})

        fd, tmp_path = tempfile.mkstemp(prefix="test space ", suffix=".torrent")
        with os.fdopen(fd, "wb") as f:
            f.write(torrent_bytes)

        r_direct = TorrentResult(
            link="magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            name="Direct Item",
            size_bytes=100,
            size_display="100 B",
            seeds=10,
            leech=1,
            engine_url="https://a.example",
            desc_link="",
            pub_date=-1,
            pub_date_display="-",
            engine_name="EngineA",
            module_name="engine_a",
        )
        r_torrent = TorrentResult(
            link="https://b.example/dl/1.torrent",
            name="Torrent Item",
            size_bytes=200,
            size_display="200 B",
            seeds=20,
            leech=2,
            engine_url="https://b.example",
            desc_link="",
            pub_date=-1,
            pub_date_display="-",
            engine_name="EngineB",
            module_name="engine_b",
        )
        r_fail = TorrentResult(
            link="https://c.example/bad.torrent",
            name="Broken Item",
            size_bytes=300,
            size_display="300 B",
            seeds=0,
            leech=0,
            engine_url="https://c.example",
            desc_link="",
            pub_date=-1,
            pub_date_display="-",
            engine_name="EngineC",
            module_name="engine_c",
        )

        mgr = SearchManager()

        def fake_dl(module_name: str, link: str, _cfg: AppConfig) -> tuple[bool, str]:
            if module_name == "engine_b":
                return True, tmp_path
            return False, "HTTP 404"

        with patch.object(mgr, "download_torrent_link", side_effect=fake_dl):
            with patch("app.search_engine.requests.get", side_effect=RuntimeError("network error")):
                batch = mgr.resolve_magnet_links_batch(
                    [("engine_a", r_direct), ("engine_b", r_torrent), ("engine_c", r_fail)],
                    AppConfig(),
                )

        self.assertEqual(len(batch), 3)
        self.assertTrue(batch[0]["ok"])
        self.assertEqual(batch[0]["source"], "direct")
        self.assertIn("dn=Direct%20Item", batch[0]["magnet"])

        self.assertTrue(batch[1]["ok"])
        self.assertEqual(batch[1]["source"], "torrent")
        self.assertIn(f"xt=urn:btih:{expected_btih}", batch[1]["magnet"])
        self.assertFalse(os.path.exists(tmp_path))

        self.assertFalse(batch[2]["ok"])
        self.assertEqual(batch[2]["source"], "error")


class TestWorkerEnginesDir(unittest.TestCase):
    def test_inspect_plugin_from_custom_engines_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            eng_dir = Path(tmpdir)
            plugin_path = eng_dir / "custom_demo.py"
            plugin_path.write_text(
                (
                    "from helpers import retrieve_url\n"
                    "from novaprinter import prettyPrinter\n\n"
                    "class custom_demo:\n"
                    "    url = 'https://demo.example'\n"
                    "    name = 'Custom Demo Engine'\n"
                    "    supported_categories = {'all': '0', 'movies': '1'}\n"
                    "    def search(self, what, cat='all'):\n"
                    "        pass\n"
                ),
                encoding="utf-8",
            )
            info = inspect_plugin_in_subprocess("custom_demo", engines_dir=eng_dir)
            self.assertTrue(info["ok"], info)
            self.assertEqual(info["name"], "Custom Demo Engine")
            self.assertEqual(info["url"], "https://demo.example")
            self.assertEqual(info["categories"], ["all", "movies"])


if __name__ == "__main__":
    unittest.main()
