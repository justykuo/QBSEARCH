"""Isolated subprocess worker for running qBittorrent nova3 search plugins."""

import importlib
import importlib.util
import inspect as py_inspect
import json
import logging
import os
import pathlib
import socket
import sys
import types
import warnings
from typing import Optional

warnings.filterwarnings("ignore", category=SyntaxWarning)

current_path = str(pathlib.Path(__file__).parent.resolve())
if current_path not in sys.path:
    sys.path.insert(0, current_path)

logging.basicConfig(
    format="{levelname} | {message}",
    style="{",
    stream=sys.stderr,
)
_logger = logging.getLogger("nova3.worker")


def _ensure_nova3_top_level_aliases() -> None:
    """Expose socks, helpers, and novaprinter as top-level modules in frozen or dev mode."""
    for mod_name in ("socks", "helpers", "novaprinter"):
        if mod_name in sys.modules:
            continue
        try:
            sys.modules[mod_name] = importlib.import_module(f"nova3.{mod_name}")
        except ModuleNotFoundError:
            sys.modules[mod_name] = importlib.import_module(mod_name)


_ensure_nova3_top_level_aliases()
helpers = sys.modules["helpers"]
helpers.enable_socks_proxy(True)

try:
    _timeout = float(os.environ.get("QBT_SEARCH_TIMEOUT", "15"))
    if _timeout > 0:
        socket.setdefaulttimeout(_timeout)
except ValueError:
    socket.setdefaulttimeout(15.0)

VALID_CATEGORIES = {
    "all", "anime", "books", "games", "movies",
    "music", "pictures", "software", "tv",
}


def _resolve_engines_dir() -> pathlib.Path:
    override = os.environ.get("QBT_ENGINES_DIR", "").strip()
    if override:
        return pathlib.Path(override)
    return pathlib.Path(__file__).parent / "engines"


def load_engine_class(engine_name: str):
    """Import engines.<engine_name> from QBT_ENGINES_DIR or local engines/ and resolve its class."""
    engines_dir = _resolve_engines_dir()
    engine_file = engines_dir / f"{engine_name}.py"

    if engine_file.is_file():
        if "engines" not in sys.modules:
            pkg = types.ModuleType("engines")
            pkg.__path__ = [str(engines_dir)]  # type: ignore[attr-defined]
            sys.modules["engines"] = pkg
        full_name = f"engines.{engine_name}"
        spec = importlib.util.spec_from_file_location(full_name, str(engine_file))
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot create module spec for {engine_file}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[full_name] = module
        spec.loader.exec_module(module)
    else:
        module = importlib.import_module(f"engines.{engine_name}")

    cls = getattr(module, engine_name, None)
    if cls is not None and py_inspect.isclass(cls) and callable(getattr(cls, "search", None)):
        return cls

    for _, obj in py_inspect.getmembers(module, py_inspect.isclass):
        if obj.__module__ != module.__name__:
            continue
        if callable(getattr(obj, "search", None)) and (hasattr(obj, "url") or hasattr(obj, "name")):
            return obj

    raise AttributeError(f"No valid engine class found in engines.{engine_name}")


def cmd_inspect(engine_name: str) -> int:
    try:
        cls = load_engine_class(engine_name)
        name = str(getattr(cls, "name", engine_name) or engine_name)
        url = str(getattr(cls, "url", "") or "")
        raw_cats = getattr(cls, "supported_categories", None)
        if isinstance(raw_cats, dict):
            cats = sorted(c for c in raw_cats.keys() if c in VALID_CATEGORIES)
        else:
            cats = ["all"]
        payload = {
            "ok": True,
            "module": engine_name,
            "name": name,
            "url": url,
            "categories": cats,
            "error": "",
        }
    except Exception as exc:
        payload = {
            "ok": False,
            "module": engine_name,
            "name": engine_name,
            "url": "",
            "categories": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0 if payload["ok"] else 1


def cmd_search(engine_name: str, category: str, quoted_query: str) -> int:
    cls = load_engine_class(engine_name)
    engine = cls()
    if hasattr(engine, "supported_categories") and isinstance(engine.supported_categories, dict):
        if category in engine.supported_categories:
            engine.search(quoted_query, category)
        elif "all" in engine.supported_categories and category == "all":
            engine.search(quoted_query, "all")
        else:
            return 0
    else:
        if category == "all":
            engine.search(quoted_query)
    return 0


def cmd_download(engine_name: str, download_param: str) -> int:
    cls = load_engine_class(engine_name)
    engine = cls()
    if hasattr(engine, "download_torrent"):
        engine.download_torrent(download_param)
    else:
        result = helpers.download_file(download_param)
        sys.stdout.buffer.write((result + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2:
        print("Usage: worker.py <inspect|search|download> <engine_name> [...]", file=sys.stderr)
        return 2

    action = args[0].strip().lower()
    engine_name = args[1].strip()

    try:
        if action == "inspect":
            return cmd_inspect(engine_name)
        if action == "search":
            if len(args) < 4:
                print("Usage: worker.py search <engine_name> <category> <quoted_query>", file=sys.stderr)
                return 2
            category = args[2].strip().lower()
            quoted_query = args[3]
            return cmd_search(engine_name, category, quoted_query)
        if action == "download":
            if len(args) < 3:
                print("Usage: worker.py download <engine_name> <url>", file=sys.stderr)
                return 2
            return cmd_download(engine_name, args[2].strip())
        print(f"Unknown action: {action}", file=sys.stderr)
        return 2
    except Exception as exc:
        _logger.error(f"[{engine_name}] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
