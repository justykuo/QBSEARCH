"""BitTorrent bencode parser and Magnet URI builder."""

from __future__ import annotations

import hashlib
import urllib.parse
from pathlib import Path
from typing import Any, Optional


def _bdecode(
    data: bytes,
    idx: int = 0,
    track_info_span: bool = False,
) -> tuple[Any, int, Optional[tuple[int, int]]]:
    """Decode one bencoded value from *data* starting at *idx*.

    When *track_info_span* is True on the top-level dict, returns the exact byte
    slice ``(info_start, info_end)`` of the ``b"info"`` dictionary value.
    """
    if idx >= len(data):
        raise ValueError("Unexpected end of bencoded data")

    token = data[idx : idx + 1]
    info_span: Optional[tuple[int, int]] = None

    if token == b"i":
        end = data.index(b"e", idx + 1)
        num_bytes = data[idx + 1 : end]
        if not num_bytes:
            raise ValueError("Empty bencoded integer")
        return int(num_bytes), end + 1, None

    if token == b"l":
        items: list[Any] = []
        pos = idx + 1
        while pos < len(data) and data[pos : pos + 1] != b"e":
            val, pos, _ = _bdecode(data, pos, False)
            items.append(val)
        if pos >= len(data):
            raise ValueError("Unterminated bencoded list")
        return items, pos + 1, None

    if token == b"d":
        mapping: dict[bytes, Any] = {}
        pos = idx + 1
        while pos < len(data) and data[pos : pos + 1] != b"e":
            key, pos, _ = _bdecode(data, pos, False)
            if not isinstance(key, bytes):
                raise ValueError("Bencoded dict key must be bytes")
            val_start = pos
            val, pos, _ = _bdecode(data, pos, False)
            if track_info_span and key == b"info":
                info_span = (val_start, pos)
            mapping[key] = val
        if pos >= len(data):
            raise ValueError("Unterminated bencoded dict")
        return mapping, pos + 1, info_span

    if token.isdigit():
        colon = data.index(b":", idx)
        length = int(data[idx:colon])
        if length < 0:
            raise ValueError("Negative bencoded string length")
        start = colon + 1
        end = start + length
        if end > len(data):
            raise ValueError("Truncated bencoded string")
        return data[start:end], end, None

    raise ValueError(f"Invalid bencode token {token!r} at offset {idx}")


def normalize_magnet_link(link: str, fallback_name: str = "") -> str:
    """Normalize an existing magnet URI, adding dn if missing and fallback_name is provided."""
    cleaned = link.strip()
    if not cleaned.lower().startswith("magnet:"):
        return cleaned
    if fallback_name:
        lower = cleaned.lower()
        if "&dn=" not in lower and "?dn=" not in lower:
            sep = "&" if "?" in cleaned else "?"
            cleaned = f"{cleaned}{sep}dn={urllib.parse.quote(fallback_name, safe='')}"
    return cleaned


def torrent_bytes_to_magnet(data: bytes, fallback_name: str = "") -> str:
    """Convert raw `.torrent` file bytes into a Magnet URI (v1/v2/hybrid)."""
    if not data:
        raise ValueError("Empty torrent data")

    stripped = data.lstrip()
    if stripped.startswith(b"<!DOCTYPE") or stripped.startswith(b"<html") or stripped.startswith(b"<HTML"):
        raise ValueError("Received HTML page instead of a .torrent file")

    decoded, _, info_span = _bdecode(data, 0, track_info_span=True)
    if not isinstance(decoded, dict):
        raise ValueError("Torrent root is not a bencoded dictionary")

    info = decoded.get(b"info")
    if not isinstance(info, dict) or info_span is None:
        raise ValueError("Torrent file missing valid 'info' dictionary")

    raw_info = data[info_span[0] : info_span[1]]
    parts: list[str] = []

    meta_version = info.get(b"meta version")
    has_v1 = (b"pieces" in info) or (meta_version != 2)
    has_v2 = (meta_version == 2) or (b"file tree" in info)

    if has_v1:
        btih = hashlib.sha1(raw_info).hexdigest()
        parts.append(f"xt=urn:btih:{btih}")
    if has_v2:
        btmh = hashlib.sha256(raw_info).hexdigest()
        parts.append(f"xt=urn:btmh:1220{btmh}")

    raw_name = info.get(b"name.utf-8") or info.get(b"name")
    if isinstance(raw_name, bytes) and raw_name:
        dn = raw_name.decode("utf-8", errors="replace").strip()
    else:
        dn = fallback_name.strip()
    if dn:
        parts.append(f"dn={urllib.parse.quote(dn, safe='')}")

    trackers: list[str] = []
    seen_trackers: set[str] = set()

    def _add_tracker(raw_tr: Any) -> None:
        if isinstance(raw_tr, bytes):
            tr = raw_tr.decode("utf-8", errors="replace").strip()
            if tr and tr not in seen_trackers:
                seen_trackers.add(tr)
                trackers.append(tr)

    _add_tracker(decoded.get(b"announce"))
    announce_list = decoded.get(b"announce-list")
    if isinstance(announce_list, list):
        for tier in announce_list:
            if isinstance(tier, list):
                for tr in tier:
                    _add_tracker(tr)
            else:
                _add_tracker(tier)

    for tr in trackers:
        parts.append(f"tr={urllib.parse.quote(tr, safe='')}")

    return "magnet:?" + "&".join(parts)


def torrent_file_to_magnet(path: str | Path, fallback_name: str = "") -> str:
    """Read a `.torrent` file from disk and convert it to a Magnet URI."""
    data = Path(path).read_bytes()
    return torrent_bytes_to_magnet(data, fallback_name=fallback_name)
