"""Assemble the standalone signed-Python TorrentSearch Windows installer package."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG_NAME = "TorrentSearch-Installer-1.0.0"
PKG_DIR = ROOT / "dist" / PKG_NAME
ZIP_PATH = ROOT / "dist" / f"{PKG_NAME}.zip"

EXCLUDED_LIB_DIRS = {"test", "site-packages", "idlelib", "ensurepip", "turtledemo", "__pycache__"}
REQUIRED_SITE_PREFIXES = (
    "requests",
    "bs4",
    "soupsieve",
    "urllib3",
    "charset_normalizer",
    "idna",
    "certifi",
    "typing_extensions",
)
RUNTIME_ROOT_FILES = (
    "python.exe",
    "pythonw.exe",
    "python3.dll",
    "python314.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "LICENSE.txt",
)


def _ignore_pycache(_directory: str, names: list[str]) -> list[str]:
    return [n for n in names if n == "__pycache__" or n.endswith(".pyc")]


def _copy_tree(src: Path, dst: Path, ignore=None) -> None:
    shutil.copytree(src, dst, ignore=ignore or _ignore_pycache, dirs_exist_ok=True)


def _copy_portable_python(runtime_dir: Path) -> None:
    base_py = Path(sys.base_prefix)
    runtime_dir.mkdir(parents=True, exist_ok=True)

    for fname in RUNTIME_ROOT_FILES:
        src = base_py / fname
        if src.is_file():
            shutil.copy2(src, runtime_dir / fname)

    for sub in ("DLLs", "tcl"):
        src_sub = base_py / sub
        if src_sub.is_dir():
            _copy_tree(src_sub, runtime_dir / sub)

    src_lib = base_py / "Lib"
    dst_lib = runtime_dir / "Lib"
    dst_lib.mkdir(parents=True, exist_ok=True)
    for entry in src_lib.iterdir():
        if entry.name in EXCLUDED_LIB_DIRS:
            continue
        if entry.is_dir():
            _copy_tree(entry, dst_lib / entry.name)
        elif entry.is_file() and not entry.name.endswith(".pyc"):
            shutil.copy2(entry, dst_lib / entry.name)

    # Copy required third-party packages from the active .venv
    venv_site = ROOT / ".venv" / "Lib" / "site-packages"
    dst_site = dst_lib / "site-packages"
    dst_site.mkdir(parents=True, exist_ok=True)
    if venv_site.is_dir():
        for entry in venv_site.iterdir():
            low = entry.name.lower()
            if not any(low == p or low.startswith(p + "-") or low.startswith(p + ".") for p in REQUIRED_SITE_PREFIXES):
                continue
            if entry.is_dir():
                _copy_tree(entry, dst_site / entry.name)
            elif entry.is_file() and not entry.name.endswith(".pyc"):
                shutil.copy2(entry, dst_site / entry.name)


def _copy_app_files(app_dir: Path) -> None:
    app_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "main.py", app_dir / "main.py")
    _copy_tree(ROOT / "app", app_dir / "app")

    nova_dst = app_dir / "nova3"
    nova_dst.mkdir(parents=True, exist_ok=True)
    for fname in ("__init__.py", "helpers.py", "novaprinter.py", "socks.py", "worker.py"):
        shutil.copy2(ROOT / "nova3" / fname, nova_dst / fname)
    (nova_dst / "engines").mkdir(parents=True, exist_ok=True)
    (nova_dst / "engines" / "__init__.py").write_text("", encoding="utf-8")

    # Assets
    assets_dst = app_dir / "assets"
    assets_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "assets" / "app.ico", assets_dst / "app.ico")

    # Pre-synced plugins & metadata for first-run seeding into %LOCALAPPDATA%\TorrentSearch
    bundled_engines = app_dir / "bundled_engines"
    bundled_engines.mkdir(parents=True, exist_ok=True)
    for p in sorted((ROOT / "nova3" / "engines").glob("*.py")):
        if not p.name.startswith("_"):
            shutil.copy2(p, bundled_engines / p.name)

    meta_src = ROOT / "data" / "plugins_meta.json"
    if meta_src.is_file():
        bundled_data = app_dir / "bundled_data"
        bundled_data.mkdir(parents=True, exist_ok=True)
        shutil.copy2(meta_src, bundled_data / "plugins_meta.json")

    (app_dir / ".installed").write_text("1\n", encoding="utf-8")


def _copy_installer_scripts(pkg_dir: Path) -> None:
    src_inst = ROOT / "packaging" / "installer"
    for fname in ("Install.bat", "Uninstall.bat"):
        txt = (src_inst / fname).read_text(encoding="ascii").replace("\r\n", "\n")
        with open(pkg_dir / fname, "w", encoding="ascii", newline="\r\n") as f:
            f.write(txt)

    notes_txt = (src_inst / "使用說明.txt").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    with open(pkg_dir / "使用說明.txt", "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(notes_txt)

    dst_inst = pkg_dir / "installer"
    dst_inst.mkdir(parents=True, exist_ok=True)
    for fname in ("install.ps1", "uninstall.ps1"):
        txt = (src_inst / fname).read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        with open(dst_inst / fname, "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(txt)


def _create_zip(src_dir: Path, zip_path: Path) -> None:
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, _, filenames in os.walk(src_dir):
            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                arcname = fpath.relative_to(src_dir).as_posix()
                for attempt in range(8):
                    try:
                        zf.write(fpath, arcname)
                        break
                    except PermissionError:
                        if attempt == 7:
                            raise
                        time.sleep(0.25)


def main() -> int:
    icon_path = ROOT / "assets" / "app.ico"
    if not icon_path.is_file():
        subprocess.run([sys.executable, str(ROOT / "packaging" / "make_icon.py")], check=True)

    # Remove old unsigned PyInstaller dist folder if present so dist stays clean
    old_pyinstaller_dir = ROOT / "dist" / "TorrentSearch"
    if old_pyinstaller_dir.is_dir():
        shutil.rmtree(old_pyinstaller_dir, ignore_errors=True)

    if PKG_DIR.exists():
        shutil.rmtree(PKG_DIR)
    PKG_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/4] Copying signed Python 3.14 portable runtime...")
    _copy_portable_python(PKG_DIR / "app" / "runtime")

    print("[2/4] Copying TorrentSearch app and pre-synced plugins...")
    _copy_app_files(PKG_DIR / "app")

    print("[3/4] Copying Install.bat / Uninstall.bat scripts...")
    _copy_installer_scripts(PKG_DIR)

    print("[4/4] Creating installer ZIP archive...")
    _create_zip(PKG_DIR, ZIP_PATH)

    size_mb = ZIP_PATH.stat().st_size / (1024 * 1024)
    print(f"Done! Folder: {PKG_DIR}")
    print(f"Done! ZIP   : {ZIP_PATH} ({size_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
