"""Extract text and persist content-addressed (SHA-256 writeOnce) chat attachments.

Files attached in the chat composer are scoped to the active library's
``.bobodan/attachments/`` directory (never silently copied into ``raw/``,
preserving the original-material boundary). Session transcripts persist only
lightweight ``attachment_id`` references and hydrate image/file payloads on
demand before calling an LLM provider, while staying backwards-compatible with
legacy inline base64 sessions.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from core.atomic_io import atomic_write_bytes, path_lock
from knowledge.paths import knowledge_path
from rag.parsers import SUPPORTED_EXTENSIONS as PARSER_EXTENSIONS
from rag.parsers import parse_document
from service._result import err as _err
from service._result import ok as _ok

MAX_CHAT_FILE_BYTES = 10 * 1024 * 1024
MAX_EXTRACTED_CHARS = 24_000

ATTACHMENTS_DIRNAME = "attachments"
_ATTACHMENT_ID_RE = re.compile(r"^[a-f0-9]{64}$")
_DATA_IMAGE_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)
_ATTACHMENT_URL_RE = re.compile(r"/api/chat/attachments/([a-f0-9]{64})(?:/raw)?(?:\?.*)?$")

_IMAGE_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}
_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".txt": "text/plain; charset=utf-8",
}

_PLAIN_TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".html", ".htm", ".css", ".scss", ".less", ".svg", ".xml",
    ".sql", ".sh", ".bash", ".zsh", ".bat", ".ps1",
    ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs",
    ".go", ".rs", ".rb", ".php", ".swift", ".r", ".tex", ".log",
})


def attachments_dir(workspace: str) -> Path:
    """Library-scoped directory for SHA-256 writeOnce chat attachments."""
    return Path(knowledge_path(workspace, ATTACHMENTS_DIRNAME))


def is_valid_attachment_id(value: str | None) -> bool:
    return bool(value and _ATTACHMENT_ID_RE.fullmatch(str(value).strip().lower()))


def extract_attachment_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = _ATTACHMENT_URL_RE.search(str(url).strip())
    return match.group(1).lower() if match else None


def _resolve_image_ext_and_mime(mime_type: str, filename: str) -> tuple[str, str]:
    normalized = (mime_type or "").split(";", 1)[0].strip().lower()
    if normalized in _IMAGE_EXT_BY_MIME:
        canonical_mime = "image/jpeg" if normalized == "image/jpg" else normalized
        return _IMAGE_EXT_BY_MIME[normalized], canonical_mime
    ext = Path(filename or "").suffix.lower()
    if ext in _MIME_BY_EXT and ext != ".txt":
        return (".jpg" if ext == ".jpeg" else ext), _MIME_BY_EXT[ext]
    return ".png", "image/png"


def store_chat_attachment_bytes(
    workspace: str,
    content: bytes,
    name: str,
    mime_type: str = "",
    *,
    kind: str = "image",
) -> dict[str, Any]:
    """Persist ``content`` once (SHA-256 writeOnce) under ``<knowledge_dir>/attachments/``."""
    if not content:
        raise ValueError("Attachment content is empty")
    if len(content) > MAX_CHAT_FILE_BYTES:
        raise ValueError("Attachment exceeds maximum size limit")

    safe_name = os.path.basename((name or "").strip()) or ("image.png" if kind == "image" else "file.txt")
    sha256 = hashlib.sha256(content).hexdigest()

    if kind == "image":
        ext, resolved_mime = _resolve_image_ext_and_mime(mime_type, safe_name)
    else:
        ext = ".txt"
        resolved_mime = (mime_type or "text/plain").strip()

    directory = attachments_dir(workspace)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{sha256}{ext}"

    # writeOnce: identical content already on disk is never rewritten.
    with path_lock(target):
        if not target.is_file():
            atomic_write_bytes(target, content)

    return {
        "type": kind,
        "name": safe_name,
        "mime_type": resolved_mime,
        "attachment_id": sha256,
        "size": len(content),
    }


def read_chat_attachment(workspace: str, attachment_id: str) -> tuple[bytes, str] | None:
    """Read raw bytes and MIME type for a stored chat attachment strictly within ``workspace``."""
    cleaned = str(attachment_id or "").strip().lower()
    if not _ATTACHMENT_ID_RE.fullmatch(cleaned):
        return None
    directory = attachments_dir(workspace)
    if not directory.is_dir():
        return None
    for ext, mime_type in _MIME_BY_EXT.items():
        candidate = directory / f"{cleaned}{ext}"
        if candidate.is_file():
            try:
                return candidate.read_bytes(), mime_type
            except OSError:
                return None
    return None


def store_chat_attachments(
    workspace: str,
    attachments: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Store incoming chat image/file attachments as SHA-256 writeOnce files and return lightweight refs."""
    if not attachments:
        return []
    stored: list[dict[str, Any]] = []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        att_type = item.get("type")
        name = str(item.get("name") or ("image.png" if att_type == "image" else "file.txt"))
        mime_type = str(item.get("mime_type") or "")

        existing_id = str(item.get("attachment_id") or "").strip().lower()
        if not existing_id and att_type == "image":
            existing_id = extract_attachment_id_from_url(item.get("data_url")) or ""

        if att_type == "image":
            data_url = str(item.get("data_url") or "").strip()
            match = _DATA_IMAGE_RE.match(data_url)
            if match:
                data_mime = match.group(1).lower()
                b64_payload = match.group(2).strip()
                try:
                    raw = base64.b64decode(b64_payload, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise ValueError(f"图片「{name}」Base64 编码无效。") from exc
                ref = store_chat_attachment_bytes(
                    workspace, raw, name, mime_type or data_mime, kind="image"
                )
                stored.append(ref)
            elif is_valid_attachment_id(existing_id) and read_chat_attachment(workspace, existing_id) is not None:
                ref = {
                    "type": "image",
                    "name": name,
                    "mime_type": mime_type or "image/png",
                    "attachment_id": existing_id,
                }
                if item.get("size") is not None:
                    ref["size"] = int(item["size"])
                stored.append(ref)
            else:
                raise ValueError(f"图片「{name}」数据不可用。")
        elif att_type == "file":
            text = str(item.get("text") or "")
            if text:
                raw_bytes = text.encode("utf-8")
                ref = store_chat_attachment_bytes(
                    workspace, raw_bytes, name, mime_type or "text/plain", kind="file"
                )
                ref["char_count"] = int(item.get("char_count") or len(text))
                ref["truncated"] = bool(item.get("truncated"))
                stored.append(ref)
            elif is_valid_attachment_id(existing_id) and read_chat_attachment(workspace, existing_id) is not None:
                ref = {
                    "type": "file",
                    "name": name,
                    "mime_type": mime_type or "text/plain",
                    "attachment_id": existing_id,
                    "char_count": int(item.get("char_count") or 0),
                    "truncated": bool(item.get("truncated")),
                }
                if item.get("size") is not None:
                    ref["size"] = int(item["size"])
                stored.append(ref)
            else:
                raise ValueError(f"文件「{name}」内容为空。")
    return stored


def hydrate_chat_attachments(
    workspace: str,
    attachments: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Hydrate stored ``attachment_id`` refs into inline ``data_url`` / ``text`` for LLM provider calls.

    Backwards-compatible: legacy inline base64 images and inline file texts are
    preserved untouched.
    """
    if not attachments:
        return []
    hydrated: list[dict[str, Any]] = []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        copy = dict(item)
        att_type = copy.get("type")
        att_id = str(copy.get("attachment_id") or "").strip().lower()
        if not att_id and att_type == "image":
            att_id = extract_attachment_id_from_url(copy.get("data_url")) or ""

        if att_type == "image":
            data_url = str(copy.get("data_url") or "")
            if not data_url.startswith("data:image/") and is_valid_attachment_id(att_id):
                loaded = read_chat_attachment(workspace, att_id)
                if loaded is not None:
                    raw, detected_mime = loaded
                    mime = str(copy.get("mime_type") or detected_mime or "image/png").split(";", 1)[0].strip()
                    copy["attachment_id"] = att_id
                    copy["data_url"] = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        elif att_type == "file":
            if not copy.get("text") and is_valid_attachment_id(att_id):
                loaded = read_chat_attachment(workspace, att_id)
                if loaded is not None:
                    raw, _detected_mime = loaded
                    copy["attachment_id"] = att_id
                    copy["text"] = raw.decode("utf-8", errors="replace")
        hydrated.append(copy)
    return hydrated


def dehydrate_chat_attachments(
    attachments: list[dict[str, Any]] | None,
    *,
    workspace: str | None = None,
) -> list[dict[str, Any]]:
    """Strip bulky ``data_url`` / ``text`` from stored references before writing ``.session/*.json``."""
    if not attachments:
        return []
    lightweight: list[dict[str, Any]] = []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        copy = dict(item)
        att_id = str(copy.get("attachment_id") or "").strip().lower()
        if is_valid_attachment_id(att_id):
            copy["attachment_id"] = att_id
            copy.pop("data_url", None)
            copy.pop("text", None)
            copy.pop("url", None)
            lightweight.append(copy)
        elif workspace is not None and (
            (copy.get("type") == "image" and str(copy.get("data_url") or "").startswith("data:image/"))
            or (copy.get("type") == "file" and copy.get("text"))
        ):
            try:
                lightweight.extend(store_chat_attachments(workspace, [copy]))
            except ValueError:
                lightweight.append(copy)
        else:
            lightweight.append(copy)
    return lightweight


def hydrate_session_messages(workspace: str, messages: list[dict[str, Any]]) -> None:
    """Hydrate attachment references across a session's message history in memory."""
    for msg in messages:
        if msg.get("role") == "user" and isinstance(msg.get("attachments"), list):
            msg["attachments"] = hydrate_chat_attachments(workspace, msg["attachments"])


def dehydrate_session_messages(
    messages: list[dict[str, Any]],
    *,
    workspace: str | None = None,
) -> None:
    """Strip hydrated payloads back to lightweight refs before persisting session JSON."""
    for msg in messages:
        if msg.get("role") == "user" and isinstance(msg.get("attachments"), list):
            msg["attachments"] = dehydrate_chat_attachments(msg["attachments"], workspace=workspace)


def attachment_serve_url(attachment_id: str, *, library_id: str | None = None) -> str:
    base = f"/api/chat/attachments/{attachment_id}/raw"
    if library_id:
        return f"{base}?library={quote(str(library_id), safe='')}"
    return base


def public_chat_attachments(
    raw: Any,
    *,
    library_id: str | None = None,
) -> list[dict[str, Any]]:
    """Serialize session attachments for HTTP responses (supports both stored refs and legacy inline base64)."""
    if not isinstance(raw, list):
        return []
    public: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        att_type = item.get("type")
        att_id = str(item.get("attachment_id") or "").strip().lower()
        if att_type == "image":
            if is_valid_attachment_id(att_id):
                url = attachment_serve_url(att_id, library_id=library_id)
                entry: dict[str, Any] = {
                    "type": "image",
                    "name": str(item.get("name") or "image.png"),
                    "mime_type": str(item.get("mime_type") or "image/png"),
                    "attachment_id": att_id,
                    "url": url,
                    # Keep data_url pointing to the serve endpoint so existing <img src={item.data_url}> renders seamlessly.
                    "data_url": url,
                }
                if item.get("size") is not None:
                    entry["size"] = int(item["size"])
                public.append(entry)
            elif isinstance(item.get("data_url"), str) and item["data_url"]:
                public.append({
                    "type": "image",
                    "name": str(item.get("name") or "image.png"),
                    "mime_type": str(item.get("mime_type") or "image/png"),
                    "data_url": item["data_url"],
                })
        elif att_type == "file":
            entry = {
                "type": "file",
                "name": str(item.get("name") or "file"),
                "mime_type": str(item.get("mime_type") or ""),
                "char_count": int(item.get("char_count") or len(str(item.get("text") or ""))),
                "truncated": bool(item.get("truncated")),
            }
            if is_valid_attachment_id(att_id):
                entry["attachment_id"] = att_id
                entry["url"] = attachment_serve_url(att_id, library_id=library_id)
            public.append(entry)
    return public


def _decode_plain_text(raw: bytes) -> str | None:
    if b"\x00" in raw[:4096]:
        return None
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def extract_chat_file(
    filename: str,
    content: bytes,
    mime_type: str = "",
) -> dict[str, Any]:
    """Extract readable text from an uploaded chat attachment without touching the library."""
    safe_name = os.path.basename((filename or "").strip())
    if not safe_name:
        return _err("文件名不能为空。", code="invalid_attachment")
    if not content:
        return _err(f"「{safe_name}」是空文件，无法读取内容。", code="empty_attachment")
    if len(content) > MAX_CHAT_FILE_BYTES:
        return _err(
            f"「{safe_name}」超过 10 MB 聊天附件上限；大文档建议先导入资料库再提问。",
            code="attachment_too_large",
        )

    ext = Path(safe_name).suffix.lower()
    extracted = ""

    if ext in PARSER_EXTENSIONS and ext not in {".md", ".txt"}:
        with tempfile.TemporaryDirectory(prefix="bobodan_chat_att_") as tmp_dir:
            tmp_path = Path(tmp_dir) / safe_name
            tmp_path.write_bytes(content)
            sections, report = parse_document(tmp_path, tmp_dir)
            parts: list[str] = []
            for section in sections:
                text = (section.text or "").strip()
                if not text:
                    continue
                if section.heading:
                    parts.append(f"## {section.heading}\n{text}")
                else:
                    parts.append(text)
            extracted = "\n\n".join(parts).strip()
            if not extracted:
                hint = "可能是扫描件或空白文档，暂无可提取文字。" if report.status != "error" else "文档解析失败。"
                return _err(f"无法从「{safe_name}」提取正文：{hint}", code="attachment_extract_empty")
    elif ext in _PLAIN_TEXT_EXTENSIONS or (mime_type or "").startswith("text/"):
        decoded = _decode_plain_text(content)
        if decoded is None or not decoded.strip():
            return _err(f"「{safe_name}」不包含可读取的纯文本内容。", code="attachment_extract_empty")
        extracted = decoded.strip()
    else:
        return _err(
            f"暂不支持直接读取「{safe_name}」（支持图片、PDF、Word、PPT、Markdown、文本与常见代码文件）。",
            code="unsupported_attachment_type",
        )

    truncated = len(extracted) > MAX_EXTRACTED_CHARS
    if truncated:
        extracted = extracted[:MAX_EXTRACTED_CHARS]

    return _ok(
        attachment={
            "type": "file",
            "name": safe_name,
            "mime_type": mime_type or "",
            "text": extracted,
            "char_count": len(extracted),
            "truncated": truncated,
        }
    )


def ocr_chat_attachment(
    filename: str,
    content: bytes,
    mime_type: str = "",
    *,
    confirmed: bool = False,
    purpose: str = "rich_layout_recognition",
    config: dict[str, Any] | None = None,
    cancel_token=None,
) -> dict[str, Any]:
    """Explicit user-confirmed DeepSeek OCR for a scanned PDF or image attached in chat."""
    if not confirmed:
        return _err(
            "请先确认将附件上传至 DeepSeek OCR 进行文字识别。",
            code="ocr_confirmation_required",
        )
    safe_name = os.path.basename((filename or "").strip())
    if not safe_name:
        return _err("文件名不能为空。", code="invalid_attachment")
    if not content:
        return _err(f"「{safe_name}」是空文件，无法读取内容。", code="empty_attachment")

    from core.cancellation import RunCancelled
    from rag.ocr_deepseek import OCRError, recognize_bytes_with_deepseek_ocr

    try:
        ocr_result = recognize_bytes_with_deepseek_ocr(
            safe_name,
            content,
            purpose=purpose,
            config=config,
            cancel_token=cancel_token,
        )
    except RunCancelled:
        return _err("OCR 识别已取消。", code="ocr_cancelled")
    except OCRError as exc:
        return _err(exc.message, code=exc.code)

    parts: list[str] = []
    for page in ocr_result.pages:
        body = page.text.strip()
        if not body:
            continue
        if len(ocr_result.pages) > 1:
            parts.append(f"## 第 {page.index + 1} 页\n{body}")
        else:
            parts.append(body)
    extracted = "\n\n".join(parts).strip()
    if not extracted:
        return _err(
            f"DeepSeek OCR 未从「{safe_name}」识别出可读取文字。",
            code="ocr_empty_result",
        )

    truncated = len(extracted) > MAX_EXTRACTED_CHARS
    if truncated:
        extracted = extracted[:MAX_EXTRACTED_CHARS]

    return _ok(
        attachment={
            "type": "file",
            "name": safe_name,
            "mime_type": mime_type or "",
            "text": extracted,
            "char_count": len(extracted),
            "truncated": truncated,
            "ocr_method": "deepseek_ocr",
            "page_count": ocr_result.page_count,
            "warnings": list(ocr_result.warnings),
        }
    )
