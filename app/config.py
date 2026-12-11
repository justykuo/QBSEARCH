"""Configuration and plugin metadata persistence."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from app.models import AppConfig, WikiPluginInfo

IS_FROZEN: bool = bool(getattr(sys, "frozen", False))
ROOT_DIR = Path(__file__).resolve().parent.parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) if IS_FROZEN else ROOT_DIR
IS_INSTALLED: bool = IS_FROZEN or (ROOT_DIR / ".installed").is_file()
NOVA3_DIR = BUNDLE_DIR / "nova3"
ASSETS_DIR = BUNDLE_DIR / "assets"

if IS_INSTALLED:
    USER_DATA_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "TorrentSearch"
    DATA_DIR = USER_DATA_ROOT / "data"
    ENGINES_DIR = USER_DATA_ROOT / "engines"
else:
    USER_DATA_ROOT = ROOT_DIR
    DATA_DIR = ROOT_DIR / "data"
    ENGINES_DIR = NOVA3_DIR / "engines"

CONFIG_PATH = DATA_DIR / "config.json"
PLUGINS_META_PATH = DATA_DIR / "plugins_meta.json"


def build_worker_cmd(action: str, *args: str) -> list[str]:
    """Return subprocess argv for invoking the nova3 worker in dev, installed, or frozen mode."""
    if IS_FROZEN:
        return [sys.executable, "--nova-worker", action, *args]
    exe_path = Path(sys.executable)
    if exe_path.name.lower() == "pythonw.exe":
        console_py = exe_path.with_name("python.exe")
        if console_py.is_file():
            exe_path = console_py
    return [str(exe_path), str(NOVA3_DIR / "worker.py"), action, *args]


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ENGINES_DIR.mkdir(parents=True, exist_ok=True)
    init_file = ENGINES_DIR / "__init__.py"
    if not init_file.exists():
        init_file.write_text("", encoding="utf-8")

    if IS_INSTALLED:
        bundled_engines = BUNDLE_DIR / "bundled_engines"
        has_plugins = any(not p.name.startswith("_") for p in ENGINES_DIR.glob("*.py"))
        if not has_plugins and bundled_engines.is_dir():
            for src in bundled_engines.glob("*.py"):
                dst = ENGINES_DIR / src.name
                if not dst.exists():
                    shutil.copy2(src, dst)

        bundled_meta = BUNDLE_DIR / "bundled_data" / "plugins_meta.json"
        if not PLUGINS_META_PATH.exists() and bundled_meta.is_file():
            shutil.copy2(bundled_meta, PLUGINS_META_PATH)


def load_config() -> AppConfig:
    ensure_directories()
    if not CONFIG_PATH.exists():
        cfg = AppConfig()
        save_config(cfg)
        return cfg
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return AppConfig.from_dict(raw)
    except Exception:
        return AppConfig()


def save_config(cfg: AppConfig) -> None:
    ensure_directories()
    CONFIG_PATH.write_text(
        json.dumps(cfg.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_plugins_meta() -> dict[str, Any]:
    ensure_directories()
    if not PLUGINS_META_PATH.exists():
        return {"last_sync": "", "wiki_catalog": [], "installed": {}}
    try:
        data = json.loads(PLUGINS_META_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"last_sync": "", "wiki_catalog": [], "installed": {}}
        data.setdefault("last_sync", "")
        data.setdefault("wiki_catalog", [])
        data.setdefault("installed", {})
        return data
    except Exception:
        return {"last_sync": "", "wiki_catalog": [], "installed": {}}


def save_plugins_meta(meta: dict[str, Any]) -> None:
    ensure_directories()
    PLUGINS_META_PATH.write_text(
        json.dumps(meta, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def get_wiki_catalog(meta: dict[str, Any] | None = None) -> list[WikiPluginInfo]:
    if meta is None:
        meta = load_plugins_meta()
    return [WikiPluginInfo.from_dict(item) for item in meta.get("wiki_catalog", [])]


def list_installed_modules() -> list[str]:
    ensure_directories()
    modules: list[str] = []
    for path in sorted(ENGINES_DIR.glob("*.py")):
        if path.stem.startswith("_"):
            continue
        modules.append(path.stem)
    return modules


def set_plugin_enabled(module_name: str, enabled: bool) -> None:
    meta = load_plugins_meta()
    installed = meta.setdefault("installed", {})
    if module_name in installed:
        installed[module_name]["enabled"] = bool(enabled)
        save_plugins_meta(meta)
