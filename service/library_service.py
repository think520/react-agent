"""Portable local library registration and initialization."""

from __future__ import annotations

import ctypes
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from core.atomic_io import atomic_write_json, path_lock, workspace_write_lock


LIBRARY_SCHEMA_VERSION = 1
LIBRARY_DESCRIPTOR = "BOBODAN_LIBRARY.yaml"
_FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
_FOLDERID_PROFILE = "{5E6C858F-0E22-4760-9AFE-EA3317B67173}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(path, payload)


def _windows_known_folder_path(folder_id: str) -> str | None:
    """Resolve a Windows Shell Known Folder via ``SHGetKnownFolderPath``."""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        parsed = uuid.UUID(folder_id)
        guid = _GUID(
            parsed.time_low,
            parsed.time_mid,
            parsed.time_hi_version,
            (ctypes.c_ubyte * 8)(*parsed.bytes[8:]),
        )
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        ptr = ctypes.c_void_p()
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr))
        try:
            if hr != 0 or not ptr.value:
                return None
            resolved = ctypes.wstring_at(ptr.value)
            return resolved or None
        finally:
            if ptr.value:
                ole32.CoTaskMemFree(ptr)
    except Exception:
        return None


def _windows_documents_dir() -> str | None:
    """Return Windows Documents path via Known Folder API (OneDrive-aware).

    Honors explicit ``USERPROFILE`` overrides (e.g. isolated test environments)
    by verifying the current ``USERPROFILE`` matches ``FOLDERID_Profile`` before
    consulting ``FOLDERID_Documents``.
    """
    if os.name != "nt":
        return None
    env_profile = os.environ.get("USERPROFILE", "").strip()
    real_profile = _windows_known_folder_path(_FOLDERID_PROFILE)
    if env_profile and real_profile:
        if os.path.normcase(os.path.abspath(env_profile)) != os.path.normcase(os.path.abspath(real_profile)):
            return None
    return _windows_known_folder_path(_FOLDERID_DOCUMENTS)


def _safe_folder_name(name: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name.strip()).strip(" .")
    return value or "Bobodan Library"


def _relative_source_root(root: Path, value: str | Path) -> str | None:
    """Return an existing library-internal source directory as a portable path."""
    candidate = Path(value).expanduser()
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        # Older libraries stored absolute top-level course paths. After the
        # library moves, recover them by their directory name when unambiguous.
        fallback = (root / candidate.name).resolve()
        if not fallback.is_dir():
            return None
        resolved = fallback
        try:
            relative = resolved.relative_to(root)
        except ValueError:
            return None
    if not resolved.is_dir() or relative == Path("."):
        return None
    return relative.as_posix()


WIKI_SCHEMA = """# Bobodan LLM Wiki Schema

This file is the shared source of truth for people and AI models maintaining this library.

## Three layers

1. `raw/` contains original material. AI may read it but must never modify, move, rename, or delete it.
2. `wiki/` contains AI-organized pages. Every write requires an explicit user-confirmed plan.
3. This schema defines the rules. AI may propose changes, but may update it only after confirmation.

## Workflow

- Upload and sync create an original-material index only. They never generate Wiki pages.
- Wiki work follows: summarize sources, confirm focus, create a plan, confirm, write, checkpoint.
- Queries may use Wiki pages for navigation, then return to original material to verify facts.
- Maintenance and migration always produce a preview or repair plan before changing files.

## Page requirements

Valid types: `wiki_source`, `wiki_entity`, `wiki_concept`, `wiki_analysis`, `wiki_question`.

Every page has YAML frontmatter containing: `type`, `title`, `summary`, `schema_version`,
`generated_by`, `created`, `updated`, `sources`, `source_refs`, `status`, and `indexable`.

Use Chinese for prose, preserve specialist terms in their original language on first mention,
and use Obsidian `[[double links]]` for relationships.
"""


RAW_README = """# Original Material

Files under `raw/` are the immutable evidence layer of this Bobodan library.

- Uploads are placed in `raw/inbox/`.
- AI may read and index these files but cannot edit, move, rename, or delete them.
- A user deletion archives the file under `.bobodan/archive/raw/`.
- Uploading or syncing does not automatically generate Wiki content.
"""


TEMPLATES = {
    "source.md": "wiki_source",
    "entity.md": "wiki_entity",
    "concept.md": "wiki_concept",
    "analysis.md": "wiki_analysis",
    "question.md": "wiki_question",
}

MATERIAL_EXTENSIONS = {".md", ".pdf", ".docx", ".pptx"}
INTERNAL_DIRECTORIES = {"raw", "wiki", ".bobodan", ".obsidian", ".git", "__pycache__"}


class LibraryService:
    """Manage the user-level registry without exposing paths in public summaries."""

    def __init__(self, home: str | None = None):
        configured = home or os.getenv("BOBODAN_HOME")
        self.home = Path(configured).expanduser().resolve() if configured else Path.home() / ".bobodan"
        self.registry_path = self.home / "libraries.json"

    def _load(self) -> dict[str, Any]:
        if not self.registry_path.exists():
            return {"version": 1, "active_library_id": None, "libraries": []}
        try:
            value = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "active_library_id": None, "libraries": []}
        return {
            "version": 1,
            "active_library_id": value.get("active_library_id"),
            "libraries": value.get("libraries") or [],
        }

    def _save(self, registry: dict[str, Any]) -> None:
        _atomic_json(self.registry_path, registry)

    @staticmethod
    def _normalize_source_roots(root: Path, additional: list[Path] | None = None) -> None:
        source_roots = root / ".bobodan" / "source_roots.json"
        existing: dict[str, Any] = {}
        if source_roots.exists():
            try:
                existing = json.loads(source_roots.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = {}
        candidates: list[str | Path] = list(existing.get("course_dirs") or [])
        candidates.extend(additional or [])
        normalized = []
        for item in candidates:
            relative = _relative_source_root(root, item)
            if relative and relative not in normalized:
                normalized.append(relative)
        _atomic_json(source_roots, {
            "version": 2,
            "vault_path": None,
            "course_dirs": normalized,
        })

    @staticmethod
    def _descriptor(root: Path) -> dict[str, Any]:
        path = root / LIBRARY_DESCRIPTOR
        if not path.is_file():
            raise ValueError("This folder is not a Bobodan library")
        try:
            value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ValueError("The library descriptor is invalid") from exc
        library_id = str(value.get("library_id") or "")
        if not re.fullmatch(r"[0-9a-f-]{36}", library_id):
            raise ValueError("The library descriptor has no valid library ID")
        return value

    @staticmethod
    def _public(record: dict[str, Any], active_id: str | None) -> dict[str, Any]:
        return {
            "library_id": record["library_id"],
            "name": record["name"],
            "created_at": record.get("created_at", ""),
            "last_opened_at": record.get("last_opened_at", ""),
            "active": record["library_id"] == active_id,
            "available": Path(record["path"]).is_dir(),
        }

    def list_libraries(self) -> dict[str, Any]:
        registry = self._load()
        return {
            "active_library_id": registry.get("active_library_id"),
            "libraries": [self._public(item, registry.get("active_library_id")) for item in registry["libraries"]],
        }

    def preview_migration(self, root: str) -> dict[str, Any]:
        path = Path(root).expanduser().resolve()
        if not path.is_dir():
            raise ValueError("The selected folder does not exist")
        already_initialized = (path / LIBRARY_DESCRIPTOR).is_file()
        material_count = 0
        total_bytes = 0
        wiki_pages = 0
        legacy_directories = []
        skip_dirs = {
            ".bobodan", ".knowledge", ".git", "__pycache__",
            "node_modules", ".venv", "venv", "dist", "build",
            ".session", "backups", ".tox", ".mypy_cache", ".pytest_cache",
        }
        max_scan_entries = 20_000
        scanned_entries = 0
        scan_truncated = False

        for child in path.iterdir():
            if child.is_dir() and child.name not in INTERNAL_DIRECTORIES and child.name not in skip_dirs and not child.name.startswith("."):
                legacy_directories.append(child.name)

        # Alma PM-288: prune dependency/build dirs in-place and bound walk entries
        # so selecting a large code repository never stalls preview_migration.
        for walk_root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            rel_root = Path(walk_root).relative_to(path)
            for filename in files:
                scanned_entries += 1
                if scanned_entries > max_scan_entries:
                    scan_truncated = True
                    break
                file_path = Path(walk_root) / filename
                relative_parts = (*rel_root.parts, filename) if rel_root.parts else (filename,)
                try:
                    total_bytes += file_path.stat().st_size
                except OSError:
                    pass
                if file_path.suffix.lower() in MATERIAL_EXTENSIONS:
                    material_count += 1
                if relative_parts and relative_parts[0] == "wiki" and file_path.suffix.lower() == ".md":
                    if filename not in {"index.md", "log.md"} and "templates" not in relative_parts:
                        wiki_pages += 1
            if scan_truncated:
                break
        return {
            "folder_name": path.name,
            "already_initialized": already_initialized,
            "material_count": material_count,
            "size_bytes": total_bytes,
            "wiki_pages": wiki_pages,
            "legacy_source_count": len(legacy_directories),
            "scan_truncated": scan_truncated,
        }

    def default_library_path(self) -> str:
        """The default "throw files in here" folder (2026-08-12 design):
        `Documents/Bobodan 资料库` on Windows (OneDrive-aware via
        ``SHGetKnownFolderPath(FOLDERID_Documents)`` with safe fallback),
        `~/Documents/Bobodan 资料库` elsewhere. Appends a number if it exists.
        """
        if os.name == "nt":
            documents = _windows_documents_dir() or os.path.join(
                os.path.expanduser("~"), "Documents"
            )
        else:
            documents = os.path.expanduser("~/Documents")
        base = os.path.join(documents, "Bobodan 资料库")
        if not os.path.exists(base):
            return base
        for index in range(2, 100):
            candidate = f"{base} {index}"
            if not os.path.exists(candidate):
                return candidate
        return base

    def resolve(self, library_id: str | None = None) -> dict[str, Any] | None:
        registry = self._load()
        selected_id = library_id or registry.get("active_library_id")
        if not selected_id:
            return None
        for record in registry["libraries"]:
            if record.get("library_id") != selected_id:
                continue
            root = Path(record["path"]).resolve()
            descriptor = self._descriptor(root)
            if descriptor.get("library_id") != selected_id:
                raise ValueError("The registered library identity no longer matches its folder")
            return {**record, "path": str(root)}
        raise ValueError("Unknown or unregistered Bobodan library")

    def initialize(
        self,
        root: str,
        name: str | None = None,
        activate: bool = True,
    ) -> dict[str, Any]:
        path = Path(root).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        with workspace_write_lock(str(path)):
            legacy_source_dirs = [
                child.resolve() for child in path.iterdir()
                if child.is_dir()
                and child.name not in INTERNAL_DIRECTORIES
                and not child.name.startswith(".")
            ]
            descriptor_path = path / LIBRARY_DESCRIPTOR
            if descriptor_path.exists():
                descriptor = self._descriptor(path)
            else:
                descriptor = {
                    "schema_version": LIBRARY_SCHEMA_VERSION,
                    "library_id": str(uuid.uuid4()),
                    "name": (name or path.name).strip() or path.name,
                    "created_at": _now(),
                }
                descriptor_path.write_text(
                    yaml.safe_dump(descriptor, allow_unicode=True, sort_keys=False),
                    encoding="utf-8",
                )

            for relative in (
                "raw/inbox", "raw/assets", "raw/articles", "raw/papers", "raw/books", "raw/misc",
                "wiki/templates", "wiki/sources", "wiki/entities", "wiki/concepts", "wiki/analyses", "wiki/questions",
                ".bobodan/checkpoints", ".bobodan/archive/raw", ".bobodan/archive/wiki",
            ):
                (path / relative).mkdir(parents=True, exist_ok=True)

            schema_path = path / "WIKI_SCHEMA.md"
            if not schema_path.exists():
                schema_path.write_text(WIKI_SCHEMA, encoding="utf-8")
            raw_readme = path / "raw" / "README.md"
            if not raw_readme.exists():
                raw_readme.write_text(RAW_README, encoding="utf-8")
            index_path = path / "wiki" / "index.md"
            if not index_path.exists():
                index_path.write_text("# Wiki Index\n\n", encoding="utf-8")
            log_path = path / "wiki" / "log.md"
            if not log_path.exists():
                log_path.write_text(f"# Wiki Log\n\n## [{_now()}] 初始化 | 创建资料库结构\n\n", encoding="utf-8")
            for filename, page_type in TEMPLATES.items():
                template = path / "wiki" / "templates" / filename
                if not template.exists():
                    template.write_text(
                        "---\n"
                        f"type: {page_type}\n"
                        "title: \"\"\nsummary: \"\"\nschema_version: 1\ngenerated_by: bobodan\n"
                        "created: \"\"\nupdated: \"\"\nsources: []\nsource_refs: []\n"
                        "status: draft\nindexable: true\n---\n\n# 页面标题\n",
                        encoding="utf-8",
                    )
            manifest = path / ".bobodan" / "manifest.json"
            if not manifest.exists():
                _atomic_json(manifest, {"schema_version": 1, "last_sync": None, "sources": []})
            self._normalize_source_roots(path, legacy_source_dirs)
        return self.register(str(path), activate=activate)

    def migrate(self, root: str, name: str | None = None, config: dict[str, Any] | None = None) -> dict[str, Any]:
        import shutil
        from core.db import clear_schema_migrated_cache
        from rag.retriever import clear_retrieval_cache

        preview = self.preview_migration(root)
        path = Path(root).expanduser().resolve()
        registry_before = self._load()
        already_initialized = preview["already_initialized"]
        scaffold_files = [
            LIBRARY_DESCRIPTOR,
            "WIKI_SCHEMA.md",
            "raw/README.md",
            "wiki/index.md",
            "wiki/log.md",
            *(f"wiki/templates/{filename}" for filename in TEMPLATES),
        ]
        scaffold_dirs = [
            "raw/inbox", "raw/assets", "raw/articles", "raw/papers", "raw/books", "raw/misc", "raw",
            "wiki/templates", "wiki/sources", "wiki/entities", "wiki/concepts", "wiki/analyses", "wiki/questions", "wiki",
        ]
        existed_files = {rel for rel in scaffold_files if (path / rel).exists()}
        existed_dirs = {rel for rel in scaffold_dirs if (path / rel).exists()}
        bobodan_existed = (path / ".bobodan").exists()

        try:
            staged = self.initialize(
                root,
                name=name or preview["folder_name"],
                activate=False,
            )
            sync = self.sync(staged["library_id"], config=config)
            library = self.activate(staged["library_id"])
        except Exception:
            self._save(registry_before)
            clear_retrieval_cache()
            clear_schema_migrated_cache(str(path))
            if not already_initialized:
                for rel in scaffold_files:
                    if rel in existed_files:
                        continue
                    target = path / rel
                    if target.is_file():
                        try:
                            target.unlink()
                        except OSError:
                            pass
                if not bobodan_existed and (path / ".bobodan").is_dir():
                    shutil.rmtree(path / ".bobodan", ignore_errors=True)
                for rel in scaffold_dirs:
                    if rel in existed_dirs:
                        continue
                    target = path / rel
                    if target.is_dir():
                        try:
                            target.rmdir()  # Only removes if empty — never touches user files.
                        except OSError:
                            pass
            raise
        return {"library": library, "preview": preview, "sync": sync}

    @staticmethod
    def resolve_root(name: str, parent_path: str) -> Path:
        """「父目录 + 名称」→ 根目录的**唯一**算法（创建与预览共用，W1 E2）。

        以前前端自己拼默认路径、后端另有一套，用户看到的预填位置和真正创建的位置不是一处。
        把规则收在这里，界面只能问后端"将来会建在哪"。
        """
        return Path(parent_path).expanduser().resolve() / _safe_folder_name(name)

    def preview_root(self, name: str, parent_path: str) -> str:
        """将来会创建在哪（不创建任何东西）。"""
        return str(self.resolve_root(name, parent_path))

    def default_library_defaults(self) -> dict[str, str]:
        """新建资料库时的默认「名称 / 父目录 / 根目录」三件套 —— **唯一来源**（W1 E2）。"""
        root = Path(self.default_library_path())
        return {
            "name": root.name,
            "parent_path": str(root.parent),
            "root_path": str(root),
        }

    def create(self, name: str, parent_path: str) -> dict[str, Any]:
        root = self.resolve_root(name, parent_path)
        if root.exists() and any(root.iterdir()) and not (root / LIBRARY_DESCRIPTOR).exists():
            # W1 E2：这条会直接显示在界面上，必须是中文并给出下一步（旧文案是英文的）。
            raise ValueError(
                "目标文件夹已存在且不是空的资料库。换个名称或目录，或改用「接入已有资料库」。"
            )
        return self.initialize(str(root), name=name)

    def register(self, root: str, activate: bool = True) -> dict[str, Any]:
        path = Path(root).expanduser().resolve()
        descriptor = self._descriptor(path)
        with workspace_write_lock(str(path)):
            self._normalize_source_roots(path)
        with path_lock(self.registry_path):
            registry = self._load()
            now = _now()
            record = {
                "library_id": descriptor["library_id"],
                "name": str(descriptor.get("name") or path.name),
                "path": str(path),
                "created_at": str(descriptor.get("created_at") or now),
                "last_opened_at": now,
            }
            registry["libraries"] = [
                item for item in registry["libraries"]
                if item.get("library_id") != record["library_id"] and Path(item.get("path", "")) != path
            ] + [record]
            if activate:
                registry["active_library_id"] = record["library_id"]
            self._save(registry)
            return self._public(record, registry.get("active_library_id"))

    def activate(self, library_id: str) -> dict[str, Any]:
        record = self.resolve(library_id)
        if record is None:
            raise ValueError("Library not found")
        with path_lock(self.registry_path):
            registry = self._load()
            registry["active_library_id"] = library_id
            now = _now()
            for item in registry["libraries"]:
                if item.get("library_id") == library_id:
                    item["last_opened_at"] = now
                    record = item
                    break
            self._save(registry)
            return self._public(record, library_id)

    def unregister(self, library_id: str) -> bool:
        with path_lock(self.registry_path):
            registry = self._load()
            before = len(registry["libraries"])
            registry["libraries"] = [item for item in registry["libraries"] if item.get("library_id") != library_id]
            if len(registry["libraries"]) == before:
                return False
            if registry.get("active_library_id") == library_id:
                registry["active_library_id"] = registry["libraries"][0]["library_id"] if registry["libraries"] else None
            self._save(registry)
            return True

    def sync_status(self, library_id: str) -> dict[str, Any]:
        from service.kb_service import KBService

        record = self.resolve(library_id)
        if record is None:
            raise ValueError("Library not found")
        return KBService(record["path"]).sync_status()

    def sync(self, library_id: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
        from service.kb_service import KBService

        record = self.resolve(library_id)
        if record is None:
            raise ValueError("Library not found")
        with workspace_write_lock(record["path"]):
            result = KBService(record["path"]).sync(record["path"], mode="incremental", config=config or {})
            if not result.get("ok"):
                raise ValueError(result.get("error") or "Library sync failed")
            manifest_path = Path(record["path"]) / ".bobodan" / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
            manifest["last_sync"] = _now()
            _atomic_json(manifest_path, manifest)
        return {
            key: value for key, value in result.items()
            if key not in {"rag_index_path", "graph_store_path"}
        }
