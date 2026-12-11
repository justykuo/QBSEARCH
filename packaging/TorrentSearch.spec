# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "assets" / "app.ico"), "assets"),
    (str(ROOT / "nova3" / "engines" / "*.py"), "bundled_engines"),
]

meta_file = ROOT / "data" / "plugins_meta.json"
if meta_file.is_file():
    datas.append((str(meta_file), "bundled_data"))

hiddenimports = [
    "nova3",
    "nova3.helpers",
    "nova3.novaprinter",
    "nova3.socks",
    "nova3.worker",
    "requests",
    "bs4",
    "soupsieve",
    "urllib3",
    "charset_normalizer",
    "idna",
    "certifi",
    "xml.etree.ElementTree",
    "xml.dom.minidom",
    "html.parser",
    "html.entities",
    "http.cookiejar",
    "http.client",
    "email.utils",
    "decimal",
    "unicodedata",
    "gzip",
    "zlib",
    "base64",
    "bisect",
    "concurrent.futures",
    "dataclasses",
    "datetime",
    "enum",
    "functools",
    "hashlib",
    "json",
    "logging",
    "math",
    "multiprocessing",
    "pathlib",
    "random",
    "re",
    "socket",
    "ssl",
    "struct",
    "tempfile",
    "threading",
    "time",
    "types",
    "typing",
    "urllib.parse",
    "urllib.request",
    "urllib.error",
    "codecs",
    "argparse",
    "io",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT), str(ROOT / "nova3")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TorrentSearch",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TorrentSearch",
)
