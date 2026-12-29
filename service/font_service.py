"""User-uploaded custom reading font storage under ~/.bobodan/fonts/."""

from __future__ import annotations

import hashlib
import os
import re
import struct
from pathlib import Path
from typing import Any

from core.atomic_io import atomic_write_bytes

MAX_FONT_BYTES = 35 * 1024 * 1024  # 35 MB (covers full CJK TTF files such as LXGW WenKai)

_ALLOWED_EXTENSIONS: dict[str, tuple[str, str]] = {
    ".woff2": ("woff2", "font/woff2"),
    ".woff": ("woff", "font/woff"),
    ".ttf": ("truetype", "font/ttf"),
    ".otf": ("opentype", "font/otf"),
}
_SAFE_FONT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")
_STEM_CLEAN_RE = re.compile(r"[^A-Za-z0-9\u4e00-\u9fff_-]+")


def _home() -> Path:
    configured = os.getenv("BOBODAN_HOME")
    return Path(configured).expanduser().resolve() if configured else Path.home() / ".bobodan"


def _is_valid_font_magic(ext: str, data: bytes) -> bool:
    if len(data) < 12:
        return False
    head = data[:4]
    if ext == ".woff2":
        return head == b"wOF2"
    if ext == ".woff":
        return head == b"wOFF"
    if ext == ".otf":
        return head in (b"OTTO", b"\x00\x01\x00\x00", b"true")
    if ext == ".ttf":
        return head in (b"\x00\x01\x00\x00", b"true", b"ttcf", b"OTTO")
    return False


def _extract_sfnt_family(data: bytes) -> str:
    """Best-effort extract font family name from an SFNT (TTF/OTF) name table."""
    if len(data) < 12 or data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        return ""
    try:
        num_tables = struct.unpack(">H", data[4:6])[0]
        name_offset = 0
        for idx in range(num_tables):
            entry = 12 + idx * 16
            if entry + 16 > len(data):
                break
            tag, _, off, _ = struct.unpack(">4sIII", data[entry : entry + 16])
            if tag == b"name":
                name_offset = off
                break
        if not name_offset or name_offset + 6 > len(data):
            return ""
        _, count, str_off = struct.unpack(">HHH", data[name_offset : name_offset + 6])
        preferred = ""
        fallback = ""
        for idx in range(count):
            rec = name_offset + 6 + idx * 12
            if rec + 12 > len(data):
                break
            pid, _, _, nid, length, off = struct.unpack(">HHHHHH", data[rec : rec + 12])
            if nid not in (1, 16):
                continue
            start = name_offset + str_off + off
            end = start + length
            if end > len(data) or length <= 0:
                continue
            raw = data[start:end]
            text = raw.decode("utf-16-be" if pid in (0, 3) else "latin1", errors="ignore").strip()
            text = re.sub(r"[\x00-\x1f;{}<>\"'\\]+", "", text).strip()
            if not text:
                continue
            if nid == 16 and not preferred:
                preferred = text
            elif nid == 1 and not fallback:
                fallback = text
        return (preferred or fallback)[:80]
    except Exception:
        return ""


def _display_family(path: Path, data: bytes | None = None) -> str:
    if data is not None and path.suffix.lower() in {".ttf", ".otf"}:
        extracted = _extract_sfnt_family(data)
        if extracted:
            return extracted
    stem = path.stem
    if "_" in stem:
        prefix, rest = stem.split("_", 1)
        if len(prefix) == 8 and all(ch in "0123456789abcdef" for ch in prefix.lower()) and rest:
            stem = rest
    return stem[:80] or "自定义字体"


class FontService:
    """Stores user-uploaded reading fonts locally under ~/.bobodan/fonts/."""

    def __init__(self, home: str | None = None):
        self.home = Path(home).expanduser().resolve() if home else _home()
        self.fonts_dir = self.home / "fonts"

    def list_fonts(self) -> list[dict[str, Any]]:
        if not self.fonts_dir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for entry in sorted(self.fonts_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not entry.is_file():
                continue
            ext = entry.suffix.lower()
            if ext not in _ALLOWED_EXTENSIONS:
                continue
            fmt, mime = _ALLOWED_EXTENSIONS[ext]
            head = b""
            try:
                if ext in {".ttf", ".otf"}:
                    head = entry.read_bytes()
            except OSError:
                continue
            items.append({
                "id": entry.name,
                "filename": entry.name,
                "family": _display_family(entry, head if head else None),
                "format": fmt,
                "mime_type": mime,
                "size_bytes": entry.stat().st_size,
                "url": f"/api/settings/fonts/{entry.name}",
            })
        return items

    def save_font(self, filename: str, data: bytes) -> dict[str, Any]:
        if not data:
            raise ValueError("字体文件为空")
        if len(data) > MAX_FONT_BYTES:
            raise ValueError(f"字体文件不能超过 {MAX_FONT_BYTES // (1024 * 1024)} MB")
        base_name = Path(filename or "custom.ttf").name
        ext = Path(base_name).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            raise ValueError("仅支持 .woff2、.woff、.ttf 或 .otf 字体文件")
        if not _is_valid_font_magic(ext, data):
            raise ValueError("文件头校验未通过，请确认上传的是有效的字体文件")

        stem = _STEM_CLEAN_RE.sub("-", Path(base_name).stem).strip("-_")[:60] or "custom-font"
        # Restrict on-disk filename to ASCII so URLs and filesystems stay portable
        ascii_stem = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-_")[:48] or "font"
        digest = hashlib.sha256(data).hexdigest()[:8]
        font_id = f"{digest}_{ascii_stem}{ext}"
        self.fonts_dir.mkdir(parents=True, exist_ok=True)
        target = self.fonts_dir / font_id
        atomic_write_bytes(str(target), data)
        fmt, mime = _ALLOWED_EXTENSIONS[ext]
        family = _extract_sfnt_family(data) or stem[:80] or ascii_stem
        return {
            "id": font_id,
            "filename": base_name,
            "family": family,
            "format": fmt,
            "mime_type": mime,
            "size_bytes": len(data),
            "url": f"/api/settings/fonts/{font_id}",
        }

    def resolve_font_path(self, font_id: str) -> tuple[Path, str]:
        if not font_id or not _SAFE_FONT_ID_RE.fullmatch(font_id) or "/" in font_id or "\\" in font_id or ".." in font_id:
            raise FileNotFoundError("Font not found")
        ext = Path(font_id).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            raise FileNotFoundError("Font not found")
        target = (self.fonts_dir / font_id).resolve()
        if target.parent != self.fonts_dir.resolve() or not target.is_file():
            raise FileNotFoundError("Font not found")
        return target, _ALLOWED_EXTENSIONS[ext][1]

    def delete_font(self, font_id: str) -> bool:
        try:
            target, _ = self.resolve_font_path(font_id)
        except FileNotFoundError:
            return False
        target.unlink(missing_ok=True)
        return True
