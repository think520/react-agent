# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir specification for Bobodan Windows sidecar (W5-RC-01).

Build command:
    pyinstaller --clean --noconfirm build/bobodan.spec

Output:
    dist/bobodan-server/bobodan-server.exe  (console=False, onedir)
"""

from __future__ import annotations

from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parent
ICON_PATH = REPO_ROOT / "web" / "frontend" / "public" / "assets" / "brand" / "bobodan.ico"
FRONTEND_DIST = REPO_ROOT / "web" / "frontend" / "dist"


def _collect_tree(src_root: Path, dest_root: str, *, skip_parts: set[str] | None = None) -> list[tuple[str, str]]:
    """Collect data files recursively while skipping excluded subdirectories."""
    if not src_root.is_dir():
        return []
    blocked = skip_parts or set()
    entries: list[tuple[str, str]] = []
    for item in sorted(src_root.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(src_root)
        if any(part in blocked for part in rel.parts):
            continue
        dest_dir = str((Path(dest_root) / rel.parent).as_posix())
        entries.append((str(item), dest_dir))
    return entries


DATAS: list[tuple[str, str]] = [
    (str(REPO_ROOT / "config.yaml"), "."),
]
DATAS += _collect_tree(REPO_ROOT / "skills", "skills", skip_parts={"__pycache__"})
DATAS += _collect_tree(
    FRONTEND_DIST,
    "web/frontend/dist",
    skip_parts={"kami-reading"},
)

HIDDEN_IMPORTS: list[str] = [
    # All 4 document parsers (explicitly included alongside static imports)
    "rag.parsers.markdown_parser",
    "rag.parsers.pdf_parser",
    "rag.parsers.docx_parser",
    "rag.parsers.pptx_parser",
    "rag.parsers.report",
    # FastAPI / Starlette / Uvicorn dynamic runtime components
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "fastapi",
    "starlette",
    "pydantic",
    "anyio",
    "h11",
    "multipart",
    # Networking & Clash/SOCKS5 proxy compatibility
    "httpx",
    "httpcore",
    "socksio",
    # Document / image / storage / crypto libraries
    "pypdf",
    "docx",
    "pptx",
    "PIL",
    "yaml",
    "dotenv",
    "sqlite3",
    "qdrant_client",
    "cryptography",
    # Bobodan logging & standalone routers
    "core.log_rotation",
    "core.paths",
    "core.secret_redaction",
    "service.diagnostics_service",
    "web.backend.routers.diagnostics",
    "cli.self_test",
]

EXCLUDES: list[str] = [
    "mcp",
    "kami-reading",
    "pytest",
    "_pytest",
    "tests",
    "thesis",
    "tkinter",
    "matplotlib",
    "IPython",
    "jupyter",
    "notebook",
]

block_cipher = None

a = Analysis(
    [str(REPO_ROOT / "agent.py")],
    pathex=[str(REPO_ROOT)],
    binaries=[],
    datas=DATAS,
    hiddenimports=HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # onedir mode: fast startup & Defender-friendly
    name="bobodan-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX triggers Windows Defender false positives
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="bobodan-server",
)
