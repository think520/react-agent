"""`bobodan web` — single-process local Web server (P5G.1 / W5-RC-01).

Serves the built React frontend and the FastAPI backend from one process.
This is the engine the Windows desktop app packages as its sidecar; running it
directly is the developer / no-install path.

Production conventions (Windows):

- user config & registry:  ~/.bobodan   (BOBODAN_HOME, dot-directory)
- logs & cache:            %LOCALAPPDATA%\\Bobodan\\logs
- user libraries stay in the folder the user chose; never moved here.
"""

from __future__ import annotations

import argparse
import inspect
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Callable

from core.atomic_io import atomic_write_json, atomic_write_text
from core.log_rotation import DEFAULT_BACKUP_COUNT, DEFAULT_MAX_BYTES
from core.paths import APP_VERSION, ensure_stdio_streams
from knowledge.paths import knowledge_dir

logger = logging.getLogger(__name__)

_VERSION_MARKER_FILENAME = "last-app-version.txt"
_PRE_UPGRADE_SQLITE_STORES = (
    "knowledge.db",
    "bobodan.db",
    "concept_graph.db",
    "research.db",
)


def _windows_appdata(env_name: str) -> str:
    """%APPDATA% / %LOCALAPPDATA% with a sane fallback to home."""
    value = os.getenv(env_name)
    if value:
        return value
    return str(Path.home() / f".{env_name.lower()}")


def resolve_home() -> str:
    """BOBODAN_HOME: the `~/.bobodan` dot-directory (2026-08-12 decision,
    matching Codex `.codex` / OpenHanako `.hanako`; BOBODAN_HOME overrides)."""
    configured = os.getenv("BOBODAN_HOME")
    if configured:
        return os.path.abspath(configured)
    return os.path.expanduser("~/.bobodan")


def resolve_log_dir() -> str:
    """Logs for production: %LOCALAPPDATA%\\Bobodan\\logs on Windows."""
    configured = os.getenv("BOBODAN_LOG_DIR")
    if configured:
        return os.path.abspath(configured)
    if os.name == "nt":
        return os.path.join(_windows_appdata("LOCALAPPDATA"), "Bobodan", "logs")
    return str(Path.home() / ".local" / "state" / "bobodan" / "logs")


def _port_free(host: str, port: int) -> bool:
    """True when we can bind the port (connect-testing is unreliable for
    sockets in LISTEN inside the same process)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def find_free_port(host: str, preferred: int) -> int:
    """Pick a usable port: preferred if free, else scan upward."""
    if preferred:
        if _port_free(host, preferred):
            return preferred
        print(f"端口 {preferred} 已被占用，正在尝试相邻端口…", file=sys.stderr)
    for port in range(preferred or 8000, (preferred or 8000) + 50):
        if _port_free(host, port):
            return port
    raise OSError("在 127.0.0.1 上找不到可用端口（已尝试 50 个）。")


def bind_listen_socket(host: str, port: int) -> tuple[socket.socket, int]:
    """Bind and keep a listening TCP socket open to eliminate port-bind TOCTOU.

    - `port == 0`: lets the OS assign an ephemeral free port directly.
    - `port > 0`: binds `port` if free, otherwise scans upward (up to 50 ports)
      and returns the first successfully bound socket without closing it.
    """
    candidates = [0] if port == 0 else list(range(port, port + 50))
    warned = False
    last_error: OSError | None = None

    for candidate in candidates:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            elif hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((host, candidate))
            sock.listen(128)
            sock.set_inheritable(False)
            actual_port = int(sock.getsockname()[1])
            return sock, actual_port
        except OSError as exc:
            last_error = exc
            sock.close()
            if port > 0 and candidate == port and not warned:
                warned = True
                print(f"端口 {port} 已被占用，正在尝试相邻端口…", file=sys.stderr)

    raise OSError(f"在 {host} 上找不到可用端口（{last_error}）。")


def write_server_info(
    path: str | os.PathLike[str],
    *,
    port: int,
    version: str = APP_VERSION,
) -> dict[str, Any]:
    """Atomically write the sidecar discovery handshake (`server-info.json`).

    Security contract: NEVER write `BOBODAN_API_TOKEN` or any credential into
    this file; only record the boolean `token_required`.
    """
    payload: dict[str, Any] = {
        "port": int(port),
        "pid": os.getpid(),
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": str(version),
        "token_required": bool(os.getenv("BOBODAN_API_TOKEN", "").strip()),
    }
    atomic_write_json(os.fspath(path), payload)
    return payload


def _remove_server_info_if_owned(path: str | os.PathLike[str]) -> None:
    target = Path(path)
    if not target.is_file():
        return
    try:
        import json

        data = json.loads(target.read_text(encoding="utf-8"))
        if int(data.get("pid", -1)) == os.getpid():
            target.unlink(missing_ok=True)
    except Exception:
        pass


def start_stdin_watchdog(
    *,
    on_eof: Callable[[], None],
    stream: BinaryIO | None = None,
    enabled: bool | None = None,
) -> threading.Thread | None:
    """Start a daemon thread watching `stdin` for EOF (`BOBODAN_STDIN_WATCHDOG=1`).

    When Electron spawns this sidecar with piped `stdin` and later dies or is
    force-killed in Task Manager, the OS immediately closes the pipe write end;
    `read(1)` returns `b""` and triggers `on_eof` for zero-orphan exit.
    """
    if enabled is None:
        raw = os.getenv("BOBODAN_STDIN_WATCHDOG", "").strip().lower()
        enabled = raw in {"1", "true", "yes"}
    if not enabled:
        return None

    target_stream = stream if stream is not None else getattr(sys.stdin, "buffer", None)
    if target_stream is None:
        return None

    def _watch() -> None:
        try:
            while True:
                chunk = target_stream.read(1)
                if not chunk:
                    break
        except Exception:
            pass
        try:
            on_eof()
        except Exception:
            pass

    thread = threading.Thread(target=_watch, name="bobodan-stdin-watchdog", daemon=True)
    thread.start()
    return thread


def _trigger_watchdog_shutdown(server: Any) -> None:
    """Request graceful uvicorn exit, then hard-exit after a short grace window."""
    try:
        server.should_exit = True
    except Exception:
        pass
    try:
        grace = float(os.getenv("BOBODAN_WATCHDOG_GRACE_SECONDS", "2.5"))
    except ValueError:
        grace = 2.5
    grace = max(0.2, min(grace, 10.0))

    def _force_exit() -> None:
        time.sleep(grace)
        os._exit(0)

    threading.Thread(target=_force_exit, name="bobodan-watchdog-exit", daemon=True).start()


def _fallback_pre_upgrade_snapshot(
    workspace: str,
    *,
    home_dir: Path,
    library_id: str,
    previous_version: str,
    current_version: str,
) -> str | None:
    from core.db import backup_sqlite

    ws = Path(workspace)
    snap_dir = (
        home_dir
        / "pre-upgrade-snapshots"
        / f"{previous_version}-to-{current_version}"
        / (library_id or ws.name or "library")
    )
    copied = 0
    authoritative_kb_dir = Path(knowledge_dir(str(ws)))
    for db_name in _PRE_UPGRADE_SQLITE_STORES:
        candidates = (
            authoritative_kb_dir / db_name if db_name == "knowledge.db" else ws / ".bobodan" / db_name,
            ws / ".bobodan" / db_name,
            ws / ".knowledge" / db_name,
            ws / db_name,
        )
        source = next((c for c in candidates if c.is_file()), None)
        if source is None:
            continue
        dest = snap_dir / db_name
        backup_sqlite(str(source), str(dest))
        copied += 1
    return str(snap_dir) if copied > 0 else None


def maybe_create_pre_upgrade_snapshots(
    current_version: str = APP_VERSION,
    *,
    home_dir: str | None = None,
) -> list[str]:
    """Create pre-upgrade SQLite snapshots once when the app version changes.

    Calls `BackupService.create_pre_upgrade_snapshot` when available (Track A),
    and falls back to WAL-consistent `backup_sqlite` snapshots otherwise.
    Never raises to callers so startup remains resilient.
    """
    home = Path(home_dir) if home_dir else Path(resolve_home())
    marker = home / _VERSION_MARKER_FILENAME
    previous_version = ""
    if marker.is_file():
        try:
            previous_version = marker.read_text(encoding="utf-8").strip()
        except OSError:
            previous_version = ""

    created: list[str] = []
    if previous_version and previous_version != current_version:
        try:
            from service.backup_service import BackupService
            from service.library_service import LibraryService

            lib_service = LibraryService(home=str(home))
            registry = lib_service.list_libraries()
            backup_service = BackupService(home=str(home))
            hook = getattr(backup_service, "create_pre_upgrade_snapshot", None)

            for record in registry.get("libraries", []):
                lib_id = str(record.get("library_id") or "")
                try:
                    resolved = lib_service.resolve(lib_id) if lib_id else None
                except Exception:
                    continue
                if not resolved or not resolved.get("path"):
                    continue
                workspace = str(resolved["path"])
                if not os.path.isdir(workspace):
                    continue
                try:
                    if callable(hook):
                        params = inspect.signature(hook).parameters
                        kwargs: dict[str, Any] = {}
                        if "previous_version" in params:
                            kwargs["previous_version"] = previous_version
                        if "current_version" in params:
                            kwargs["current_version"] = current_version
                        if "app_version" in params:
                            kwargs["app_version"] = current_version
                        elif "version" in params:
                            kwargs["version"] = current_version
                        res = hook(workspace, **kwargs)
                        if isinstance(res, dict):
                            if res.get("skipped"):
                                continue
                            snap_path = (
                                res.get("snapshot_dir")
                                or res.get("snapshot_path")
                                or res.get("archive_path")
                                or res.get("path")
                            )
                            if snap_path:
                                created.append(str(snap_path))
                            elif res.get("ok"):
                                created.append(workspace)
                        elif res:
                            created.append(str(res))
                    else:
                        snap = _fallback_pre_upgrade_snapshot(
                            workspace,
                            home_dir=home,
                            library_id=lib_id,
                            previous_version=previous_version,
                            current_version=current_version,
                        )
                        if snap:
                            created.append(snap)
                except Exception as exc:
                    logger.warning("Pre-upgrade snapshot failed for %s: %s", workspace, exc)
        except Exception as exc:
            logger.warning("Pre-upgrade snapshot skipped: %s", exc)

    try:
        atomic_write_text(str(marker), f"{current_version}\n")
    except OSError as exc:
        logger.warning("Unable to update version marker %s: %s", marker, exc)

    return created


def _uvicorn_log_config(log_file: str | None) -> dict[str, Any]:
    """Uvicorn + app logging config: redacted console always, Copy+Truncate
    `10 MB x 5` redacted rotating file handler when `log_file` is configured."""
    ensure_stdio_streams()
    handlers: dict[str, Any] = {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "redacted",
            "stream": "ext://sys.stderr",
        },
    }
    active_handlers = ["console"]
    if log_file:
        handlers["file"] = {
            "class": "core.log_rotation.CopyTruncateRotatingFileHandler",
            "formatter": "redacted",
            "filename": log_file,
            "maxBytes": DEFAULT_MAX_BYTES,
            "backupCount": DEFAULT_BACKUP_COUNT,
            "encoding": "utf-8",
            "redact": True,
        }
        active_handlers.append("file")

    loggers: dict[str, Any] = {}
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        loggers[name] = {
            "handlers": list(active_handlers),
            "level": "INFO",
            "propagate": False,
        }
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "redacted": {
                "()": "core.log_rotation.RedactingFormatter",
                "format": "%(asctime)s %(levelname)s %(name)s: %(message)s",
            },
        },
        "handlers": handlers,
        "root": {
            "handlers": list(active_handlers),
            "level": "INFO",
        },
        "loggers": loggers,
    }


def _open_browser_later(url: str, delay: float = 1.2) -> None:
    def _open() -> None:
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_open, daemon=True).start()


def _resolve_log_file(dev: bool) -> str | None:
    explicit_file = os.getenv("BOBODAN_LOG_FILE", "").strip()
    if explicit_file:
        try:
            Path(explicit_file).parent.mkdir(parents=True, exist_ok=True)
            return os.path.abspath(explicit_file)
        except OSError as exc:
            print(f"无法写入指定日志文件（{exc}），日志输出到终端。", file=sys.stderr)
            return None

    if dev and not os.getenv("BOBODAN_LOG_DIR", "").strip():
        return None

    log_dir = Path(resolve_log_dir())
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        return str(log_dir / "web.log")
    except OSError as exc:
        print(f"无法写入日志目录（{exc}），日志输出到终端。", file=sys.stderr)
        return None


def run_web(
    host: str = "127.0.0.1",
    port: int = 8000,
    no_browser: bool = False,
    dev: bool = False,
    server_info: str | None = None,
) -> int:
    """Start the single-process server. Returns process exit code."""
    ensure_stdio_streams()
    from web.backend.app import create_app
    from web.backend.static import mount_frontend

    # Production home: the ~/.bobodan dot-directory, not the CWD.
    # (Development keeps whatever BOBODAN_HOME / BOBODAN_WORKSPACE say.)
    if not dev and not os.getenv("BOBODAN_HOME"):
        production_home = resolve_home()
        os.environ["BOBODAN_HOME"] = production_home
        Path(production_home).mkdir(parents=True, exist_ok=True)
        print(f"用户数据目录：{production_home}")

    if not dev:
        maybe_create_pre_upgrade_snapshots(APP_VERSION)

    log_file = _resolve_log_file(dev=dev)
    if log_file:
        print(f"日志：{log_file}")

    app = create_app()
    mount_frontend(app)

    try:
        bound_socket, actual_port = bind_listen_socket(host, port)
    except OSError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 1

    resolved_server_info = (
        server_info
        or os.getenv("BOBODAN_SERVER_INFO", "").strip()
        or (os.path.join(resolve_home(), "server-info.json") if not dev else "")
    )

    url = f"http://{host}:{actual_port}/"
    if not no_browser:
        _open_browser_later(url)
    print(f"Bobodan 已启动：{url}")

    try:
        import uvicorn

        config = uvicorn.Config(
            app,
            host=host,
            port=actual_port,
            log_level="info",
            log_config=_uvicorn_log_config(log_file),
        )

        class _BobodanServer(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets=sockets)
                if resolved_server_info:
                    write_server_info(resolved_server_info, port=actual_port, version=APP_VERSION)

        server = _BobodanServer(config)
        start_stdin_watchdog(on_eof=lambda: _trigger_watchdog_shutdown(server))
        server.run(sockets=[bound_socket])
        return 0
    except KeyboardInterrupt:
        print("\n已停止。")
        return 0
    except Exception as exc:
        print(f"服务启动失败：{exc}", file=sys.stderr)
        print(
            "请检查：\n"
            "  1. 端口是否被其他程序占用（换 --port 端口重试）；\n"
            "  2. 配置是否完整（.env 中 Provider API Key）；\n"
            "  3. 前端是否已构建（cd web/frontend && npm run build）。",
            file=sys.stderr,
        )
        return 1
    finally:
        try:
            bound_socket.close()
        except OSError:
            pass
        if resolved_server_info:
            _remove_server_info_if_owned(resolved_server_info)


def build_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="首选端口（默认 8000；传 0 由系统直接分配空闲端口，零竞态）",
    )
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    # 注意：argparse 把 help 当 % 格式串，%APPDATA% 必须写成 %%APPDATA%%。
    parser.add_argument("--dev", action="store_true", help="开发模式：不切换 %%APPDATA%% 数据目录")
    parser.add_argument(
        "--server-info",
        default=None,
        help="启动就绪后原子写入 server-info.json 的路径（桌面壳握手用，不含密钥）",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bobodan web", description="单进程启动 Bobodan 本地 Web")
    build_parser(parser)
    args = parser.parse_args(argv)
    return run_web(
        host=args.host,
        port=args.port,
        no_browser=args.no_browser,
        dev=args.dev,
        server_info=args.server_info,
    )


if __name__ == "__main__":
    raise SystemExit(main())
