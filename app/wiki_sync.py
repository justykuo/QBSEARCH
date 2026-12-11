"""Parse qbittorrent/search-plugins Unofficial Search Plugins Wiki and sync plugins."""

from __future__ import annotations

import ast
import concurrent.futures
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.parse
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Optional

import requests

from app.config import (
    ENGINES_DIR,
    NOVA3_DIR,
    build_worker_cmd,
    ensure_directories,
    list_installed_modules,
    load_plugins_meta,
    save_plugins_meta,
)
from app.models import WikiPluginInfo

WIKI_RAW_URL = (
    "https://raw.githubusercontent.com/qbittorrent/search-plugins/"
    "master/wiki/Unofficial-search-plugins.mediawiki"
)
OFFICIAL_ENGINES_API = (
    "https://api.github.com/repos/qbittorrent/search-plugins/contents/nova3/engines"
)

_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_RESERVED_MODULES = {
    "__init__", "helpers", "novaprinter", "nova2", "nova2dl", "socks", "worker",
}

_REQUEST_HEADERS = {
    "User-Agent": "TorrentSearch-QB/1.0 (+https://github.com/qbittorrent/search-plugins)"
}


def _subprocess_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def normalize_download_url(url: str) -> str:
    """Normalize GitHub blob URLs to raw.githubusercontent.com URLs."""
    cleaned = url.strip()
    m = re.match(
        r"^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.*)$",
        cleaned,
        re.IGNORECASE,
    )
    if m:
        owner, repo, branch, path = m.groups()
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path}"
    return cleaned


def sanitize_module_name(filename: str) -> str:
    """Convert a .py filename into a safe Python identifier module name."""
    stem = Path(urllib.parse.unquote(filename)).stem.strip().lower()
    stem = re.sub(r"[^a-z0-9_]+", "_", stem).strip("_")
    if not stem or stem[0].isdigit() or stem in _RESERVED_MODULES:
        return ""
    return stem


def parse_wiki_date(raw_date: str) -> str:
    """Parse Wiki date formats like '14/Nov 2024', '07/Nov/2024', '2024-11-07' -> 'YYYY-MM-DD'."""
    cleaned = re.sub(r"<br\s*/?>", " ", raw_date, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""

    # YYYY-MM-DD
    m_iso = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", cleaned)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return datetime.date(y, m, d).isoformat()
        except ValueError:
            pass

    # dd/Mon yyyy or dd/Mon/yyyy or dd Mon yyyy
    m_dmy = re.search(r"(\d{1,2})[\s/\-]+([A-Za-z]+)[\s/\-,]+(\d{4})", cleaned)
    if m_dmy:
        day = int(m_dmy.group(1))
        month_str = m_dmy.group(2).lower()
        year = int(m_dmy.group(3))
        month = _MONTHS.get(month_str)
        if month:
            try:
                return datetime.date(year, month, day).isoformat()
            except ValueError:
                pass

    return ""


def _parse_version_tuple(version_str: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", version_str or "")
    if not nums:
        return (0,)
    return tuple(int(n) for n in nums[:5])


def _extract_link_and_label(cell: str) -> tuple[str, str]:
    """Extract (url, label) from MediaWiki cell, ignoring [[favicon]] blocks."""
    cleaned = re.sub(r"\[\[[^\]]*\]\]", "", cell).strip()
    m = re.search(r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", cleaned)
    if m:
        return m.group(1).strip(), re.sub(r"\s+", " ", m.group(2)).strip()
    m_url = re.search(r"(https?://[^\s\]]+)", cleaned)
    if m_url:
        return m_url.group(1).strip(), m_url.group(1).strip()
    return "", re.sub(r"<[^>]+>", " ", cleaned).strip()


def _classify_status(comments: str) -> str:
    if "\u2716" in comments:  # ✖
        return "broken"
    if "\u2757" in comments:  # ❗
        return "warn"
    if "\u2714" in comments:  # ✔
        return "ok"
    return "unknown"


def parse_unofficial_wiki(mediawiki_text: str) -> list[WikiPluginInfo]:
    """Parse 'Plugins for Public Sites' table from Unofficial-search-plugins.mediawiki."""
    pub_marker = "== Plugins for Public Sites =="
    priv_marker = "== Plugins for Private Sites =="

    if pub_marker not in mediawiki_text:
        raise ValueError("MediaWiki does not contain 'Plugins for Public Sites' section.")

    pub_part = mediawiki_text.split(pub_marker, 1)[1]
    if priv_marker in pub_part:
        pub_part = pub_part.split(priv_marker, 1)[0]

    rows = pub_part.split("\n|-")
    plugins: list[WikiPluginInfo] = []

    for row in rows:
        if "\n!" in row or row.lstrip().startswith("!"):
            continue
        cols = [c.strip() for c in re.split(r"\n\|", row) if c.strip()]
        if len(cols) < 5:
            continue

        site_url, display_name = _extract_link_and_label(cols[0])
        repo_url, author = _extract_link_and_label(cols[1])
        version = re.sub(r"<br\s*/?>", " ", cols[2], flags=re.IGNORECASE).strip()
        last_update_raw = re.sub(r"<br\s*/?>", " ", cols[3], flags=re.IGNORECASE).strip()
        last_update_iso = parse_wiki_date(cols[3])

        py_links = re.findall(r"https?://[^\s\[\]\|<>\"']+\.py", cols[4], flags=re.IGNORECASE)
        if not py_links:
            continue

        download_url = normalize_download_url(py_links[0])
        filename = urllib.parse.unquote(download_url.rstrip("/").split("/")[-1])
        module_name = sanitize_module_name(filename)
        if not module_name:
            continue

        comments_raw = cols[5] if len(cols) > 5 else ""
        status = _classify_status(comments_raw)
        comments_clean = re.sub(r"<br\s*/?>", " | ", comments_raw, flags=re.IGNORECASE)
        comments_clean = re.sub(r"\s+", " ", comments_clean).strip()

        if not display_name:
            display_name = module_name

        plugins.append(
            WikiPluginInfo(
                display_name=display_name,
                site_url=site_url,
                author=author,
                repo_url=repo_url,
                version=version,
                last_update_raw=last_update_raw,
                last_update_iso=last_update_iso,
                download_url=download_url,
                filename=filename,
                module_name=module_name,
                status=status,
                comments=comments_clean,
                source="unofficial",
            )
        )

    return plugins


def select_working_candidates(catalog: list[WikiPluginInfo]) -> dict[str, list[WikiPluginInfo]]:
    """Group working (status == 'ok') plugins by module_name, newest/highest version first."""
    grouped: dict[str, list[WikiPluginInfo]] = defaultdict(list)
    for item in catalog:
        if item.status == "ok" and item.download_url and item.module_name:
            grouped[item.module_name].append(item)

    for module_name, items in grouped.items():
        items.sort(
            key=lambda p: (p.last_update_iso or "0000-00-00", _parse_version_tuple(p.version)),
            reverse=True,
        )
    return dict(grouped)


def validate_plugin_source(source: str, filename: str) -> tuple[bool, str]:
    """Validate Python 3 syntax and verify an engine class with a search method exists."""
    if not source or len(source.strip()) < 20:
        return False, "Empty source file"
    stripped = source.lstrip()
    if stripped.startswith("<!DOCTYPE") or stripped.startswith("<html"):
        return False, "Downloaded HTML instead of Python source"

    try:
        compile(source, filename, "exec")
    except SyntaxError as exc:
        return False, f"SyntaxError: {exc.msg} (line {exc.lineno})"

    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return False, f"AST parse error: {exc.msg}"

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "search":
                    return True, ""

    return False, "No class with search() method found"


def inspect_plugin_in_subprocess(
    module_name: str,
    python_exe: str | None = None,
    nova3_dir: Path | None = None,
    timeout: int = 12,
    engines_dir: Path | None = None,
) -> dict[str, Any]:
    """Import plugin in an isolated worker subprocess and collect metadata."""
    if python_exe or nova3_dir:
        exe = python_exe or sys.executable
        worker_path = (nova3_dir or NOVA3_DIR) / "worker.py"
        cmd = [exe, str(worker_path), "inspect", module_name]
    else:
        cmd = build_worker_cmd("inspect", module_name)

    env = {
        **dict(os.environ),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "QBT_ENGINES_DIR": str(engines_dir or ENGINES_DIR),
    }

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            **_subprocess_kwargs(),
        )
        line = (proc.stdout or "").strip().splitlines()
        if line:
            return json.loads(line[-1])
        err = (proc.stderr or "").strip() or f"Exit code {proc.returncode}"
        return {
            "ok": False,
            "module": module_name,
            "name": module_name,
            "url": "",
            "categories": [],
            "error": err,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "module": module_name,
            "name": module_name,
            "url": "",
            "categories": [],
            "error": f"Import timed out after {timeout}s",
        }
    except Exception as exc:
        return {
            "ok": False,
            "module": module_name,
            "name": module_name,
            "url": "",
            "categories": [],
            "error": f"{type(exc).__name__}: {exc}",
        }


def fetch_unofficial_catalog(timeout: int = 20) -> list[WikiPluginInfo]:
    resp = requests.get(WIKI_RAW_URL, headers=_REQUEST_HEADERS, timeout=timeout)
    resp.raise_for_status()
    return parse_unofficial_wiki(resp.text)


def _download_with_candidates(
    module_name: str,
    candidates: list[WikiPluginInfo],
    timeout: int = 20,
) -> tuple[bool, Optional[WikiPluginInfo], str, str]:
    """Try downloading and validating from candidate URLs in priority order."""
    last_err = "No candidates"
    for cand in candidates:
        try:
            resp = requests.get(cand.download_url, headers=_REQUEST_HEADERS, timeout=timeout)
            resp.raise_for_status()
            resp.encoding = resp.encoding or "utf-8"
            source = resp.text
            valid, err = validate_plugin_source(source, cand.filename)
            if not valid:
                last_err = f"{cand.download_url}: {err}"
                continue
            target_path = ENGINES_DIR / f"{module_name}.py"
            target_path.write_text(source, encoding="utf-8")
            return True, cand, "", source
        except Exception as exc:
            last_err = f"{cand.download_url}: {type(exc).__name__}: {exc}"
            continue
    return False, None, last_err, ""


def install_single_plugin(
    plugin: WikiPluginInfo,
    timeout: int = 20,
) -> tuple[bool, dict[str, Any], str]:
    """Download, validate, and inspect a single plugin."""
    ensure_directories()
    ok, chosen, err, _ = _download_with_candidates(plugin.module_name, [plugin], timeout=timeout)
    if not ok or chosen is None:
        return False, {}, err

    info = inspect_plugin_in_subprocess(plugin.module_name)
    meta = load_plugins_meta()
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    meta.setdefault("installed", {})[plugin.module_name] = {
        "enabled": bool(info.get("ok", False)),
        "display_name": info.get("name") or chosen.display_name,
        "url": info.get("url") or chosen.site_url,
        "categories": info.get("categories") or ["all"],
        "healthy": bool(info.get("ok", False)),
        "health_error": info.get("error", ""),
        "version": chosen.version,
        "author": chosen.author,
        "download_url": chosen.download_url,
        "source": chosen.source,
        "updated_at": now_iso,
    }
    save_plugins_meta(meta)
    return bool(info.get("ok", False)), info, info.get("error", "")


def remove_plugin(module_name: str) -> bool:
    """Remove an installed plugin file and its metadata entry."""
    target = ENGINES_DIR / f"{module_name}.py"
    removed = False
    if target.exists():
        target.unlink()
        removed = True

    meta = load_plugins_meta()
    installed = meta.setdefault("installed", {})
    if module_name in installed:
        del installed[module_name]
        save_plugins_meta(meta)
        removed = True
    return removed


def sync_official_plugins(
    progress_cb: Optional[Callable[[str, int, int], None]] = None,
    timeout: int = 20,
) -> dict[str, Any]:
    """Download official qBittorrent search plugins (excluding jackett by default)."""
    ensure_directories()
    if progress_cb:
        progress_cb("正在取得官方插件清單...", 0, 1)

    resp = requests.get(OFFICIAL_ENGINES_API, headers=_REQUEST_HEADERS, timeout=timeout)
    resp.raise_for_status()
    items = resp.json()

    targets: list[WikiPluginInfo] = []
    for item in items:
        name = item.get("name", "")
        dl = item.get("download_url", "")
        if not name.endswith(".py") or name.startswith("_") or not dl:
            continue
        mod = sanitize_module_name(name)
        if not mod or mod == "jackett":
            continue
        targets.append(
            WikiPluginInfo(
                display_name=mod,
                site_url="",
                author="qBittorrent Official",
                repo_url="https://github.com/qbittorrent/search-plugins",
                version="official",
                last_update_raw="",
                last_update_iso="",
                download_url=dl,
                filename=name,
                module_name=mod,
                status="ok",
                comments="Official plugin",
                source="official",
            )
        )

    meta = load_plugins_meta()
    installed = meta.setdefault("installed", {})
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    total = len(targets)
    downloaded = 0
    healthy = 0
    failed: list[tuple[str, str]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        dl_futures = {
            pool.submit(_download_with_candidates, p.module_name, [p], timeout): p
            for p in targets
        }
        done_cnt = 0
        dl_ok: list[WikiPluginInfo] = []
        for fut in concurrent.futures.as_completed(dl_futures):
            p = dl_futures[fut]
            done_cnt += 1
            ok, chosen, err, _ = fut.result()
            if ok and chosen:
                downloaded += 1
                dl_ok.append(chosen)
            else:
                failed.append((p.module_name, err))
            if progress_cb:
                progress_cb(f"下載官方插件 ({done_cnt}/{total}): {p.module_name}", done_cnt, total * 2)

        insp_futures = {
            pool.submit(inspect_plugin_in_subprocess, p.module_name): p for p in dl_ok
        }
        for idx, fut in enumerate(concurrent.futures.as_completed(insp_futures), start=1):
            p = insp_futures[fut]
            info = fut.result()
            is_ok = bool(info.get("ok", False))
            if is_ok:
                healthy += 1
            installed[p.module_name] = {
                "enabled": is_ok,
                "display_name": info.get("name") or p.display_name,
                "url": info.get("url") or "",
                "categories": info.get("categories") or ["all"],
                "healthy": is_ok,
                "health_error": info.get("error", ""),
                "version": "official",
                "author": "qBittorrent Official",
                "download_url": p.download_url,
                "source": "official",
                "updated_at": now_iso,
            }
            if progress_cb:
                progress_cb(f"檢查官方插件 ({idx}/{len(dl_ok)}): {p.module_name}", total + idx, total * 2)

    meta["last_sync"] = now_iso
    save_plugins_meta(meta)
    return {
        "total": total,
        "downloaded": downloaded,
        "healthy": healthy,
        "failed": failed,
    }


def run_health_check_all(
    progress_cb: Optional[Callable[[str, int, int], None]] = None,
) -> dict[str, Any]:
    """Run isolated inspect checks across all locally installed engines."""
    ensure_directories()
    modules = list_installed_modules()
    meta = load_plugins_meta()
    installed = meta.setdefault("installed", {})
    total = len(modules)
    healthy = 0
    unhealthy: list[tuple[str, str]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futs = {pool.submit(inspect_plugin_in_subprocess, mod): mod for mod in modules}
        for idx, fut in enumerate(concurrent.futures.as_completed(futs), start=1):
            mod = futs[fut]
            info = fut.result()
            is_ok = bool(info.get("ok", False))
            prev = installed.get(mod, {})
            if is_ok:
                healthy += 1
            else:
                unhealthy.append((mod, info.get("error", "Unknown error")))
            installed[mod] = {
                "enabled": prev.get("enabled", True) if is_ok else False,
                "display_name": info.get("name") or prev.get("display_name") or mod,
                "url": info.get("url") or prev.get("url") or "",
                "categories": info.get("categories") or prev.get("categories") or ["all"],
                "healthy": is_ok,
                "health_error": info.get("error", ""),
                "version": prev.get("version", ""),
                "author": prev.get("author", ""),
                "download_url": prev.get("download_url", ""),
                "source": prev.get("source", "local"),
                "updated_at": prev.get("updated_at", ""),
            }
            if progress_cb:
                progress_cb(f"健康檢查 ({idx}/{total}): {mod}", idx, max(total, 1))

    save_plugins_meta(meta)
    return {"total": total, "healthy": healthy, "unhealthy": unhealthy}


def sync_working_public_plugins(
    progress_cb: Optional[Callable[[str, int, int], None]] = None,
    include_official: bool = False,
    timeout: int = 20,
) -> dict[str, Any]:
    """Fetch Wiki, download all working (✔ without ✖/❗) public plugins, and inspect them."""
    ensure_directories()
    if progress_cb:
        progress_cb("正在從 GitHub Wiki 下載插件清單...", 0, 100)

    catalog = fetch_unofficial_catalog(timeout=timeout)
    candidates_map = select_working_candidates(catalog)
    skipped_non_ok = [p for p in catalog if p.status != "ok"]

    total_targets = len(candidates_map)
    total_steps = max(total_targets * 2, 1)

    downloaded_items: list[tuple[str, WikiPluginInfo]] = []
    failed_downloads: list[tuple[str, str]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        dl_futures = {
            pool.submit(_download_with_candidates, mod, cands, timeout): mod
            for mod, cands in candidates_map.items()
        }
        done_dl = 0
        for fut in concurrent.futures.as_completed(dl_futures):
            mod = dl_futures[fut]
            done_dl += 1
            ok, chosen, err, _ = fut.result()
            if ok and chosen is not None:
                downloaded_items.append((mod, chosen))
            else:
                failed_downloads.append((mod, err))
            if progress_cb:
                progress_cb(
                    f"下載公開插件 ({done_dl}/{total_targets}): {mod}",
                    done_dl,
                    total_steps,
                )

    meta = load_plugins_meta()
    prev_installed = meta.get("installed", {})
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")

    healthy_count = 0
    unhealthy_list: list[tuple[str, str]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        insp_futures = {
            pool.submit(inspect_plugin_in_subprocess, mod): (mod, chosen)
            for mod, chosen in downloaded_items
        }
        done_insp = 0
        for fut in concurrent.futures.as_completed(insp_futures):
            mod, chosen = insp_futures[fut]
            done_insp += 1
            info = fut.result()
            is_ok = bool(info.get("ok", False))
            if is_ok:
                healthy_count += 1
            else:
                unhealthy_list.append((mod, info.get("error", "Unknown error")))

            was_present = mod in prev_installed
            prev_enabled = prev_installed.get(mod, {}).get("enabled", True)
            prev_installed[mod] = {
                "enabled": (prev_enabled if was_present else True) if is_ok else False,
                "display_name": info.get("name") or chosen.display_name or mod,
                "url": info.get("url") or chosen.site_url,
                "categories": info.get("categories") or ["all"],
                "healthy": is_ok,
                "health_error": info.get("error", ""),
                "version": chosen.version,
                "author": chosen.author,
                "download_url": chosen.download_url,
                "source": "unofficial",
                "updated_at": now_iso,
            }
            if progress_cb:
                progress_cb(
                    f"驗證插件相容性 ({done_insp}/{len(downloaded_items)}): {mod}",
                    total_targets + done_insp,
                    total_steps,
                )

    meta["last_sync"] = now_iso
    meta["wiki_catalog"] = [p.to_dict() for p in catalog]
    meta["installed"] = prev_installed
    save_plugins_meta(meta)

    official_summary = None
    if include_official:
        official_summary = sync_official_plugins(progress_cb=progress_cb, timeout=timeout)

    return {
        "catalog_total": len(catalog),
        "total_ok_unique": total_targets,
        "downloaded": len(downloaded_items),
        "healthy": healthy_count,
        "unhealthy": unhealthy_list,
        "failed_downloads": failed_downloads,
        "skipped_non_ok": [(p.module_name, p.status, p.comments) for p in skipped_non_ok],
        "official_summary": official_summary,
    }
