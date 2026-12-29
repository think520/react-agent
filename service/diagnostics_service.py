"""Redacted one-click diagnostic ZIP bundle builder (W5-RC-01).

Collects strictly non-sensitive operational telemetry for troubleshooting:
- Runtime versions, platform, frozen mode, sanitized directory paths
- Provider configuration flags (configured/model count ONLY — zero API keys)
- Per-library & global SQLite table row counts + PRAGMA integrity_check
- Redacted log tails + recent non-secret error summaries

Hard privacy & security guarantees:
- ZERO raw user documents, chunks, notes, personal knowledge text, or chat logs
- ZERO API keys, Bearer tokens, passwords, or `.env` contents
- All SQLite inspections open read-only with URI-escaped `%`/`?`/`#` paths
"""

from __future__ import annotations

import io
import json
import os
import platform
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from core.atomic_io import atomic_write_bytes
from core.paths import APP_VERSION, is_frozen, resolve_app_data_dir, resolve_logs_dir
from core.secret_redaction import redact_secrets_text
from knowledge.paths import knowledge_dir

MAX_LOG_FILES = 6
MAX_LOG_BYTES_PER_FILE = 256 * 1024  # 256 KiB tail per file
MAX_RECENT_ERRORS = 100

_LIBRARY_DB_QUERIES: dict[str, dict[str, str]] = {
    "knowledge.db": {
        "documents": "SELECT COUNT(*) FROM documents",
        "chunks": "SELECT COUNT(*) FROM chunks",
    },
    "concept_graph.db": {
        "concepts": "SELECT COUNT(*) FROM concepts",
        "relationships": "SELECT COUNT(*) FROM relationships",
    },
    "bobodan.db": {
        "personal_knowledge": "SELECT COUNT(*) FROM personal_knowledge",
        "learning_events": "SELECT COUNT(*) FROM learning_events",
    },
    "research.db": {
        "searches": "SELECT COUNT(*) FROM research_searches",
    },
    "events.db": {
        "events": "SELECT COUNT(*) FROM stream_events",
    },
}

_SAFE_SERVER_INFO_KEYS = frozenset({"port", "pid", "started_at", "version", "token_required"})


def sqlite_readonly_uri(db_path: str | os.PathLike[str]) -> str:
    """Build an RFC-safe `file:` SQLite read-only URI escaping `%`, `?`, and `#`."""
    raw = os.fspath(db_path)
    # Use abspath (not Path.resolve()) so nonexistent synthetic paths still preserve drive letters
    abs_path = os.path.abspath(raw)
    posix = abs_path.replace("\\", "/")
    if posix.startswith("//"):
        # Windows UNC path (\\server\share\path -> file://server/share/path?mode=ro)
        encoded = quote(posix[2:], safe="/:")
        return f"file://{encoded}?mode=ro"
    encoded = quote(posix, safe="/:")
    if not encoded.startswith("/"):
        encoded = "/" + encoded
    return f"file://{encoded}?mode=ro"


def _scrub_text(text: str) -> str:
    """Redact known secret patterns plus active runtime token and home path prefix."""
    if not text:
        return text
    cleaned = redact_secrets_text(text)
    runtime_token = os.getenv("BOBODAN_API_TOKEN", "").strip()
    if runtime_token and len(runtime_token) >= 8:
        cleaned = cleaned.replace(runtime_token, "[REDACTED_SESSION_TOKEN]")
    return cleaned


def _sanitize_path(path: Path | str) -> str:
    text = str(path)
    try:
        home = str(Path.home())
        if home and text.lower().startswith(home.lower()):
            text = "~" + text[len(home):]
    except Exception:
        pass
    return _scrub_text(text)


def _inspect_sqlite(db_path: Path, queries: dict[str, str]) -> dict[str, Any]:
    if not db_path.is_file():
        return {"status": "missing"}
    result: dict[str, Any] = {
        "status": "present",
        "size_bytes": db_path.stat().st_size,
        "integrity": "unknown",
        "counts": {},
    }
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(sqlite_readonly_uri(db_path), uri=True, timeout=3.0)
        try:
            rows = con.execute("PRAGMA quick_check").fetchall()
            messages = [str(row[0]) for row in rows if row]
            result["integrity"] = "ok" if messages == ["ok"] else _scrub_text("; ".join(messages))
        except Exception as exc:
            result["integrity"] = f"error: {_scrub_text(str(exc))}"

        counts: dict[str, Any] = {}
        for label, sql in queries.items():
            try:
                counts[label] = int(con.execute(sql).fetchone()[0])
            except Exception as exc:
                counts[label] = f"unavailable: {_scrub_text(str(exc))}"
        result["counts"] = counts
    except Exception as exc:
        result["status"] = "error"
        result["error"] = _scrub_text(str(exc))
    finally:
        if con is not None:
            con.close()
    return result


def _find_library_db(library_path: Path, filename: str) -> Path:
    authoritative_kb_dir = Path(knowledge_dir(str(library_path)))
    if filename == "knowledge.db":
        candidates = [
            authoritative_kb_dir / filename,
            library_path / ".bobodan" / filename,
            library_path / ".knowledge" / filename,
            library_path / filename,
        ]
    else:
        candidates = [
            library_path / ".bobodan" / filename,
            authoritative_kb_dir / filename,
            library_path / filename,
        ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def _read_tail_redacted(path: Path, max_bytes: int = MAX_LOG_BYTES_PER_FILE) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
            raw = handle.read(max_bytes)
        text = raw.decode("utf-8", errors="replace")
        if size > max_bytes:
            first_nl = text.find("\n")
            if first_nl >= 0:
                text = text[first_nl + 1:]
            text = f"[truncated to last {max_bytes // 1024} KiB]\n" + text
        return _scrub_text(text)
    except OSError as exc:
        return f"[unreadable log: {_scrub_text(str(exc))}]\n"


class DiagnosticsService:
    """Collects redacted runtime diagnostics and builds exportable ZIP bundles."""

    def __init__(
        self,
        *,
        home_dir: str | Path | None = None,
        logs_dir: str | Path | None = None,
    ) -> None:
        self._home_override = Path(home_dir) if home_dir is not None else None
        self._logs_override = Path(logs_dir) if logs_dir is not None else None

    @property
    def home_dir(self) -> Path:
        return self._home_override if self._home_override is not None else resolve_app_data_dir()

    @property
    def logs_dir(self) -> Path:
        return self._logs_override if self._logs_override is not None else resolve_logs_dir()

    def _collect_runtime(self) -> dict[str, Any]:
        server_info_data: dict[str, Any] | None = None
        server_info_path = self.home_dir / "server-info.json"
        if server_info_path.is_file():
            try:
                raw = json.loads(server_info_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    server_info_data = {
                        k: raw[k] for k in _SAFE_SERVER_INFO_KEYS if k in raw
                    }
            except Exception as exc:
                server_info_data = {"error": _scrub_text(str(exc))}

        return {
            "app_version": APP_VERSION,
            "python": sys.version.split()[0],
            "platform": platform.system(),
            "platform_release": platform.release(),
            "machine": platform.machine(),
            "frozen": is_frozen(),
            "bobodan_home": _sanitize_path(self.home_dir),
            "logs_dir": _sanitize_path(self.logs_dir),
            "server_info": server_info_data,
        }

    def _collect_providers(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        try:
            catalog_file = self.home_dir / "provider.json"
            if catalog_file.is_file():
                raw = json.loads(catalog_file.read_text(encoding="utf-8"))
                providers = raw.get("providers") if isinstance(raw, dict) else {}
            else:
                providers = {}
            if not isinstance(providers, dict):
                providers = {}
            for name, entry in providers.items():
                if not isinstance(entry, dict):
                    continue
                models = entry.get("models") or []
                model_list = models if isinstance(models, list) else []
                default_model = str(entry.get("model_default") or entry.get("model") or "").strip()
                has_key = bool(str(entry.get("api_key") or "").strip())
                if not has_key:
                    env_name = str(entry.get("api_key_env") or "").strip()
                    if env_name:
                        has_key = bool(os.getenv(env_name, "").strip())
                keyless_ready = bool(entry.get("keyless")) and bool(model_list or default_model)
                out[str(name)] = {
                    "type": str(entry.get("type") or ""),
                    "configured": has_key or keyless_ready,
                    "model_count": len(model_list),
                    "default_model": default_model,
                }
        except Exception as exc:
            out["_error"] = _scrub_text(str(exc))
        return out

    def _collect_libraries(self) -> list[dict[str, Any]]:
        libraries_out: list[dict[str, Any]] = []
        try:
            from service.library_service import LibraryService

            service = LibraryService(home=str(self.home_dir))
            registry = service.list_libraries()
            for record in registry.get("libraries", []):
                lib_id = str(record.get("library_id") or "")
                entry: dict[str, Any] = {
                    "library_id": lib_id,
                    "name": _scrub_text(str(record.get("name") or "")),
                    "available": bool(record.get("available")),
                    "active": bool(record.get("active")),
                    "stores": {},
                    "session_count": 0,
                }
                path_str: str | None = None
                try:
                    resolved = service.resolve(lib_id) if lib_id else None
                    if resolved and resolved.get("path"):
                        path_str = str(resolved["path"])
                except Exception as exc:
                    entry["resolve_error"] = _scrub_text(str(exc))

                if path_str:
                    lib_path = Path(path_str)
                    entry["path"] = _sanitize_path(lib_path)
                    for db_name, queries in _LIBRARY_DB_QUERIES.items():
                        db_path = _find_library_db(lib_path, db_name)
                        entry["stores"][db_name] = _inspect_sqlite(db_path, queries)
                    sessions_dir = lib_path / ".bobodan" / "sessions"
                    if not sessions_dir.is_dir():
                        sessions_dir = lib_path / ".session"
                    if sessions_dir.is_dir():
                        entry["session_count"] = len(list(sessions_dir.glob("*.json")))
                libraries_out.append(entry)
        except Exception as exc:
            libraries_out.append({"_error": _scrub_text(str(exc))})
        return libraries_out

    def _collect_global_stores(self) -> tuple[dict[str, Any], list[str]]:
        stores: dict[str, Any] = {}
        recent_errors: list[str] = []

        stores["personal-knowledge.db"] = _inspect_sqlite(
            self.home_dir / "personal-knowledge.db",
            {"items": "SELECT COUNT(*) FROM personal_knowledge"},
        )
        usage_db = self.home_dir / "usage.db"
        stores["usage.db"] = _inspect_sqlite(
            usage_db,
            {"requests": "SELECT COUNT(*) FROM llm_usage"},
        )
        if usage_db.is_file():
            con: sqlite3.Connection | None = None
            try:
                con = sqlite3.connect(sqlite_readonly_uri(usage_db), uri=True, timeout=3.0)
                rows = con.execute(
                    "SELECT occurred_at, subsystem, operation, provider, model, status, error_kind "
                    "FROM llm_usage "
                    "WHERE status != 'ok' OR (error_kind IS NOT NULL AND error_kind != '') "
                    "ORDER BY occurred_at DESC LIMIT 30"
                ).fetchall()
                for row in rows:
                    line = (
                        f"[usage] {row[0]} subsystem={row[1]} op={row[2]} "
                        f"provider={row[3]} model={row[4]} status={row[5]} error_kind={row[6]}"
                    )
                    recent_errors.append(_scrub_text(line))
            except Exception:
                pass
            finally:
                if con is not None:
                    con.close()
        return stores, recent_errors

    def _collect_logs(self) -> tuple[dict[str, str], list[str]]:
        logs_map: dict[str, str] = {}
        error_lines: list[str] = []
        if not self.logs_dir.is_dir():
            return logs_map, error_lines

        candidates = sorted(
            (p for p in self.logs_dir.iterdir() if p.is_file() and ".log" in p.name),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:MAX_LOG_FILES]

        for log_path in candidates:
            content = _read_tail_redacted(log_path)
            logs_map[log_path.name] = content
            for line in content.splitlines():
                upper = line.upper()
                if " ERROR " in upper or " CRITICAL " in upper or "TRACEBACK" in upper:
                    error_lines.append(f"[{log_path.name}] {line}")

        return logs_map, error_lines[-MAX_RECENT_ERRORS:]

    def collect_report(self) -> dict[str, Any]:
        global_stores, usage_errors = self._collect_global_stores()
        logs_map, log_errors = self._collect_logs()
        return {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "runtime": self._collect_runtime(),
            "providers": self._collect_providers(),
            "libraries": self._collect_libraries(),
            "global_stores": global_stores,
            "logs_included": sorted(logs_map.keys()),
            "recent_error_count": len(usage_errors) + len(log_errors),
            "redaction_guarantee": (
                "Excludes all raw user documents, chunks, personal notes, chat transcripts, "
                "API keys, Bearer tokens, and .env files."
            ),
        }

    def _format_summary(self, report: dict[str, Any]) -> str:
        rt = report["runtime"]
        lines = [
            "Bobodan Redacted Diagnostics Summary",
            "=" * 56,
            f"Generated At : {report['generated_at']}",
            f"App Version  : {rt['app_version']}",
            f"Python       : {rt['python']}",
            f"Platform     : {rt['platform']} {rt['platform_release']} ({rt['machine']})",
            f"Frozen       : {rt['frozen']}",
            f"Home         : {rt['bobodan_home']}",
            f"Logs Dir     : {rt['logs_dir']}",
            "",
            "Providers (configured flags only, no keys):",
        ]
        providers = report["providers"]
        if not providers:
            lines.append("  (none)")
        else:
            for name, info in sorted(providers.items()):
                if isinstance(info, dict):
                    lines.append(
                        f"  - {name}: configured={info.get('configured')} "
                        f"models={info.get('model_count')} default={info.get('default_model')}"
                    )
                else:
                    lines.append(f"  - {name}: {info}")

        lines.append("")
        lines.append(f"Libraries ({len(report['libraries'])}):")
        for lib in report["libraries"]:
            lines.append(f"  - {lib.get('name', '?')} (available={lib.get('available')}, sessions={lib.get('session_count')})")
            for db_name, stats in (lib.get("stores") or {}).items():
                lines.append(f"      {db_name}: status={stats.get('status')} integrity={stats.get('integrity', '-')} counts={stats.get('counts', {})}")

        lines.append("")
        lines.append(f"Included Logs: {', '.join(report['logs_included']) or '(none)'}")
        lines.append(f"Recent Errors: {report['recent_error_count']}")
        lines.append(f"Privacy Note : {report['redaction_guarantee']}")
        return _scrub_text("\n".join(lines) + "\n")

    def build_bundle_bytes(self) -> tuple[bytes, str]:
        """Build the redacted diagnostic ZIP in memory and return `(zip_bytes, filename)`."""
        global_stores, usage_errors = self._collect_global_stores()
        logs_map, log_errors = self._collect_logs()
        report = {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "runtime": self._collect_runtime(),
            "providers": self._collect_providers(),
            "libraries": self._collect_libraries(),
            "global_stores": global_stores,
            "logs_included": sorted(logs_map.keys()),
            "recent_error_count": len(usage_errors) + len(log_errors),
            "redaction_guarantee": (
                "Excludes all raw user documents, chunks, personal notes, chat transcripts, "
                "API keys, Bearer tokens, and .env files."
            ),
        }

        report_text = _scrub_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        summary_text = self._format_summary(report)
        errors_lines = (usage_errors + log_errors)[-MAX_RECENT_ERRORS:]
        errors_text = _scrub_text(
            "\n".join(errors_lines) + "\n" if errors_lines else "(no recent errors recorded)\n"
        )

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("REPORT.json", report_text.encode("utf-8"))
            zf.writestr("SUMMARY.txt", summary_text.encode("utf-8"))
            zf.writestr("RECENT_ERRORS.txt", errors_text.encode("utf-8"))
            for log_name, log_body in sorted(logs_map.items()):
                zf.writestr(f"logs/{log_name}", _scrub_text(log_body).encode("utf-8"))

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        filename = f"bobodan-diagnostics-{stamp}.zip"
        return buf.getvalue(), filename

    def write_bundle(self, output_path: str | Path) -> dict[str, Any]:
        """Write the redacted diagnostic ZIP atomically to `output_path`."""
        zip_bytes, suggested_name = self.build_bundle_bytes()
        target = Path(output_path)
        if target.is_dir():
            target = target / suggested_name
        atomic_write_bytes(target, zip_bytes)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            files = zf.namelist()
        return {
            "ok": True,
            "path": str(target.resolve()),
            "filename": target.name,
            "size_bytes": len(zip_bytes),
            "files": files,
        }
