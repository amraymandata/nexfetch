# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build specification for the windowless Social DX backend sidecar."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

spec_dir = Path(SPECPATH).resolve()
icon_path = spec_dir.parent.parent / "frontend" / "windows" / "runner" / "resources" / "app_icon.ico"

hidden_imports = [
    *collect_submodules("yt_dlp"),
    *collect_submodules("gallery_dl"),
    *collect_submodules("sqlalchemy"),
    *collect_submodules("uvicorn"),
    *collect_submodules("pydantic"),
    *collect_submodules("pydantic_settings"),
]

a = Analysis(
    ["entry_point.py"],
    pathex=[".."],
    binaries=[],
    datas=[],
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="social-dx-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon_path) if icon_path.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="social-dx-backend",
)
