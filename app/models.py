"""Data models and formatting/parsing helpers for TorrentSearch."""

from __future__ import annotations

import datetime
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Optional

CATEGORIES: list[tuple[str, str]] = [
    ("all", "全部類別 (all)"),
    ("movies", "電影 (movies)"),
    ("tv", "影集 / 電視 (tv)"),
    ("anime", "動畫 (anime)"),
    ("music", "音樂 (music)"),
    ("games", "遊戲 (games)"),
    ("software", "軟體 (software)"),
    ("books", "書籍 (books)"),
    ("pictures", "圖片 (pictures)"),
]

CATEGORY_KEYS: list[str] = [k for k, _ in CATEGORIES]
CATEGORY_LABELS: dict[str, str] = dict(CATEGORIES)

_INFOHASH_RE = re.compile(r"btih:([0-9a-fA-F]{40}|[A-Z2-7]{32})", re.IGNORECASE)


@dataclass
class WikiPluginInfo:
    display_name: str
    site_url: str
    author: str
    repo_url: str
    version: str
    last_update_raw: str
    last_update_iso: str
    download_url: str
    filename: str
    module_name: str
    status: str  # "ok" | "warn" | "broken" | "unknown"
    comments: str
    source: str = "unofficial"  # "unofficial" | "official"

    def to_dict(self) -> dict:
        return {
            "display_name": self.display_name,
            "site_url": self.site_url,
            "author": self.author,
            "repo_url": self.repo_url,
            "version": self.version,
            "last_update_raw": self.last_update_raw,
            "last_update_iso": self.last_update_iso,
            "download_url": self.download_url,
            "filename": self.filename,
            "module_name": self.module_name,
            "status": self.status,
            "comments": self.comments,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "WikiPluginInfo":
        return cls(
            display_name=data.get("display_name", ""),
            site_url=data.get("site_url", ""),
            author=data.get("author", ""),
            repo_url=data.get("repo_url", ""),
            version=data.get("version", ""),
            last_update_raw=data.get("last_update_raw", ""),
            last_update_iso=data.get("last_update_iso", ""),
            download_url=data.get("download_url", ""),
            filename=data.get("filename", ""),
            module_name=data.get("module_name", ""),
            status=data.get("status", "unknown"),
            comments=data.get("comments", ""),
            source=data.get("source", "unofficial"),
        )


@dataclass
class TorrentResult:
    link: str
    name: str
    size_bytes: int
    size_display: str
    seeds: int
    leech: int
    engine_url: str
    desc_link: str
    pub_date: int
    pub_date_display: str
    engine_name: str
    infohash: str = ""
    module_name: str = ""
    magnet_link: str = ""


@dataclass
class EngineRunStatus:
    module_name: str
    display_name: str
    state: str = "idle"  # "idle" | "running" | "done" | "timeout" | "error" | "skipped"
    result_count: int = 0
    elapsed_sec: float = 0.0
    message: str = ""


@dataclass
class AppConfig:
    timeout_sec: int = 20
    max_workers: int = 12
    proxy_url: str = ""
    auto_sync_on_first_run: bool = True
    deduplicate: bool = True

    def to_dict(self) -> dict:
        return {
            "timeout_sec": self.timeout_sec,
            "max_workers": self.max_workers,
            "proxy_url": self.proxy_url,
            "auto_sync_on_first_run": self.auto_sync_on_first_run,
            "deduplicate": self.deduplicate,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AppConfig":
        return cls(
            timeout_sec=max(5, int(data.get("timeout_sec", 20))),
            max_workers=max(1, min(32, int(data.get("max_workers", 12)))),
            proxy_url=str(data.get("proxy_url", "") or "").strip(),
            auto_sync_on_first_run=bool(data.get("auto_sync_on_first_run", True)),
            deduplicate=bool(data.get("deduplicate", True)),
        )


def format_size(size_bytes: int) -> str:
    """Format byte count into human-readable IEC units."""
    if size_bytes < 0:
        return "未知"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    units = ("KB", "MB", "GB", "TB", "PB")
    value = float(size_bytes)
    for unit in units:
        value /= 1024.0
        if value < 1024.0 or unit == units[-1]:
            return f"{value:.2f} {unit}"
    return f"{size_bytes} B"


def format_pub_date(ts: int) -> str:
    """Format unix timestamp into YYYY-MM-DD HH:MM."""
    if ts <= 0:
        return "-"
    try:
        dt = datetime.datetime.fromtimestamp(ts)
        return dt.strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "-"


def extract_infohash(link: str) -> str:
    """Extract normalized lowercase BTIH infohash from a magnet URI if present."""
    if not link:
        return ""
    match = _INFOHASH_RE.search(link)
    if not match:
        return ""
    return match.group(1).lower()


def _safe_int(raw: str, default: int = -1) -> int:
    text = raw.strip()
    if not text:
        return default
    try:
        return int(float(text))
    except ValueError:
        return default


def parse_pretty_printer_line(
    line: str,
    engine_name: str,
    module_name: str = "",
) -> Optional[TorrentResult]:
    """Parse one `novaprinter.prettyPrinter` pipe-delimited output line."""
    stripped = line.rstrip("\r\n")
    if not stripped or "|" not in stripped:
        return None

    parts = stripped.split("|")
    if len(parts) < 6:
        return None

    link = parts[0].strip()
    name = urllib.parse.unquote(parts[1]).strip()
    if not link or not name:
        return None

    size_bytes = _safe_int(parts[2], -1)
    seeds = _safe_int(parts[3], -1)
    leech = _safe_int(parts[4], -1)
    engine_url = parts[5].strip()
    desc_link = parts[6].strip() if len(parts) > 6 else ""
    pub_date = _safe_int(parts[7], -1) if len(parts) > 7 else -1

    return TorrentResult(
        link=link,
        name=name,
        size_bytes=size_bytes,
        size_display=format_size(size_bytes),
        seeds=seeds,
        leech=leech,
        engine_url=engine_url,
        desc_link=desc_link,
        pub_date=pub_date,
        pub_date_display=format_pub_date(pub_date),
        engine_name=engine_name,
        infohash=extract_infohash(link),
        module_name=module_name,
        magnet_link=link if link.lower().startswith("magnet:") else "",
    )


def deduplicate_results(results: list[TorrentResult]) -> list[TorrentResult]:
    """Deduplicate torrent results by infohash (or normalized link/name), keeping highest seeds."""
    best: dict[str, TorrentResult] = {}
    ordered_keys: list[str] = []

    for item in results:
        if item.infohash:
            key = f"ih:{item.infohash}"
        else:
            key = f"ln:{item.link.strip().lower()}"

        existing = best.get(key)
        if existing is None:
            best[key] = item
            ordered_keys.append(key)
        else:
            # Keep the entry with more seeders (or better metadata)
            if (item.seeds, item.size_bytes) > (existing.seeds, existing.size_bytes):
                best[key] = item

    return [best[k] for k in ordered_keys]
