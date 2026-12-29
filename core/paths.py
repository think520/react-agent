"""Frozen-aware path resolution for development and PyInstaller desktop bundles.

In PyInstaller onedir/onefile builds, bundled read-only assets (`config.yaml`,
`skills/`, `web/frontend/dist/`) live under `sys._MEIPASS`, while mutable user
data lives under `~/.bobodan` (overridable via `BOBODAN_HOME`) and rotating
logs live under `%LOCALAPPDATA%\\Bobodan\\logs` on Windows.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_VERSION = "0.1.0"


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller frozen binary."""
    return bool(getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None))


def bundle_root() -> Path:
    """Return `sys._MEIPASS` when frozen, otherwise the repository root."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent.parent


def _windows_appdata(env_name: str) -> str:
    value = os.getenv(env_name)
    if value:
        return value
    return str(Path.home() / f".{env_name.lower()}")


def resolve_app_data_dir() -> Path:
    """Resolve mutable user app-data directory (`BOBODAN_HOME` or `~/.bobodan`)."""
    configured = os.getenv("BOBODAN_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(os.path.expanduser("~/.bobodan")).resolve()


def resolve_logs_dir() -> Path:
    """Resolve rotating log directory (`BOBODAN_LOG_DIR` or platform default)."""
    configured = os.getenv("BOBODAN_LOG_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name == "nt":
        return Path(_windows_appdata("LOCALAPPDATA")) / "Bobodan" / "logs"
    return Path.home() / ".local" / "state" / "bobodan" / "logs"


def resolve_config_path(config_path: str | os.PathLike[str] | None = None) -> Path:
    """Resolve `config.yaml` (or explicit config path) in dev and frozen modes.

    Priority:
    - Absolute path passed explicitly (or via `BOBODAN_CONFIG`) -> used directly.
    - Frozen relative path -> user override in `resolve_app_data_dir()` if present,
      otherwise `bundle_root() / path`.
    - Dev relative path -> CWD if present, else `bundle_root() / path`, else CWD path.
    """
    raw = os.fspath(config_path) if config_path is not None else ""
    if not raw:
        raw = os.getenv("BOBODAN_CONFIG", "").strip() or "config.yaml"

    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate

    if is_frozen():
        user_override = resolve_app_data_dir() / candidate
        if user_override.is_file():
            return user_override.resolve()
        bundled = bundle_root() / candidate
        if bundled.is_file():
            return bundled.resolve()
        return bundled

    if candidate.is_file():
        return candidate.resolve()
    bundled = bundle_root() / candidate
    if bundled.is_file():
        return bundled.resolve()
    return candidate


def resolve_skills_dir(
    configured: str | os.PathLike[str] | None = None,
    *,
    workspace: str | os.PathLike[str] | None = None,
) -> Path:
    """Resolve the built-in skills directory across workspace, bundle, and CWD."""
    raw = os.fspath(configured) if configured is not None else ""
    if not raw:
        raw = os.getenv("BOBODAN_SKILLS_DIR", "").strip() or "skills"

    candidate = Path(raw)
    if candidate.is_absolute():
        if candidate.is_dir():
            return candidate.resolve()
        return candidate

    if workspace:
        ws_candidate = Path(workspace) / candidate
        if ws_candidate.is_dir():
            return ws_candidate.resolve()

    bundled = bundle_root() / candidate
    if bundled.is_dir():
        return bundled.resolve()

    if not is_frozen():
        cwd_candidate = Path.cwd() / candidate
        if cwd_candidate.is_dir():
            return cwd_candidate.resolve()

    if is_frozen():
        return bundled
    if workspace:
        return Path(workspace) / candidate
    return bundled


def resolve_frontend_dist(dist_dir: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the built React frontend directory (`web/frontend/dist`)."""
    if dist_dir is not None:
        return Path(dist_dir).resolve()
    env_dist = os.getenv("BOBODAN_FRONTEND_DIST", "").strip()
    if env_dist:
        return Path(env_dist).expanduser().resolve()
    return (bundle_root() / "web" / "frontend" / "dist").resolve()


def ensure_stdio_streams() -> None:
    """Guard against `sys.stdout`/`sys.stderr` being `None` in Windows GUI builds.

    PyInstaller `console=False` binaries launched without redirected pipes start
    with `sys.stdout is None` and `sys.stderr is None`, which makes `print()`
    and `logging.StreamHandler` crash with AttributeError.
    """
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
