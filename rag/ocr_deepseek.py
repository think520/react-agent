"""DeepSeek official OCR adapter (`POST /v1/tools/ocr`) for scanned PDFs, slides, and images.

Capability-aware contract (Plan A M3 / docs/AGENT_CACHE_AND_OCR_PLAN.md §4):
- Never invoked silently during library import or incremental sync. Callers must
  obtain explicit user confirmation before uploading any local file.
- Reuses the user's configured DeepSeek API key (`~/.bobodan/provider.json` or
  `DEEPSEEK_API_KEY` env fallback) so desktop installers add zero model weight.
- Never leaks API keys or local absolute paths in errors or status payloads.
"""

from __future__ import annotations

import mimetypes
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from core.cancellation import CancelToken, RunCancelled
from rag.parsers.report import ExtractionReport, ExtractionStatus
from rag.source_section import SourceSection

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
MAX_OCR_FILE_BYTES = 100 * 1024 * 1024  # 100 MiB DeepSeek API limit
MAX_OCR_PAGES = 1000
OCR_CONNECT_TIMEOUT_S = 15.0
OCR_WRITE_TIMEOUT_S = 120.0
OCR_READ_TIMEOUT_S = 180.0

SUPPORTED_OCR_EXTENSIONS = frozenset({
    ".pdf",
    ".docx",
    ".doc",
    ".pptx",
    ".ppt",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".bmp",
    ".tiff",
    ".tif",
})

LIBRARY_OCR_EXTENSIONS = frozenset({".pdf", ".docx", ".doc", ".pptx", ".ppt"})
IMAGE_OCR_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff", ".tif"})
VALID_OCR_PURPOSES = frozenset({"rich_layout_recognition", "text_recognition"})

# DeepSeek `/v1/tools/ocr` (`rich_layout_recognition`) emits layout grounding tokens using
# full-width vertical bars (`｜`, U+FF5C) or ASCII `|`, e.g.:
#   <｜ref｜>title<｜/ref｜><｜box｜>[[75,65,754,93]]<｜/box｜> Heading text
#   <｜ref｜>text<｜/ref｜><｜box｜>[[74,158,933,212]]<｜/box｜> Body text
_GROUNDING_LINE_RE = re.compile(
    r"^[ \t]*<[|｜]ref[|｜]>(?P<kind>[^<]+)<[|｜]/ref[|｜]>"
    r"(?:<[|｜](?:box|det)[|｜]>.*?<[|｜]/(?:box|det)[|｜]>)?[ \t]*(?P<rest>.*)$",
    re.IGNORECASE,
)
_INLINE_GROUNDING_RE = re.compile(
    r"<[|｜](?:ref|box|det)[|｜]>.*?<[|｜]/(?:ref|box|det)[|｜]>",
    re.IGNORECASE,
)


def clean_deepseek_ocr_text(raw: str) -> str:
    """Strip DeepSeek OCR grounding markup and convert title blocks into Markdown headings."""
    if not raw:
        return ""
    cleaned_lines: list[str] = []
    for raw_line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = _GROUNDING_LINE_RE.match(raw_line)
        if match:
            kind = match.group("kind").strip().lower()
            rest = _INLINE_GROUNDING_RE.sub("", match.group("rest")).strip()
            if not rest:
                # Drop empty container markers such as `<｜ref｜>list<｜/ref｜><｜box｜>...`
                continue
            if kind in {"title", "sub_title", "subtitle", "heading"} and not rest.startswith("#"):
                cleaned_lines.append(f"## {rest}")
            else:
                cleaned_lines.append(rest)
            continue
        stripped_inline = _INLINE_GROUNDING_RE.sub("", raw_line)
        cleaned_lines.append(stripped_inline.rstrip())

    merged = "\n".join(cleaned_lines)
    merged = re.sub(r"\n{3,}", "\n\n", merged)
    return merged.strip()


class OCRError(RuntimeError):
    """Structured OCR failure with stable machine code and safe user message."""

    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class OCRPage:
    index: int
    text: str
    finish_reason: str = "stop"


@dataclass
class DeepSeekOCRResult:
    ocr_id: str
    purpose: str
    page_count: int
    pages: list[OCRPage]
    usage: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _normalize_ocr_endpoint(base_url: str) -> str:
    cleaned = (base_url or DEFAULT_DEEPSEEK_BASE_URL).strip().rstrip("/")
    if not cleaned:
        cleaned = DEFAULT_DEEPSEEK_BASE_URL
    lower = cleaned.lower()
    if lower.endswith("/tools/ocr"):
        return cleaned
    if lower.endswith("/v1"):
        return f"{cleaned}/tools/ocr"
    return f"{cleaned}/v1/tools/ocr"


def _is_deepseek_provider_entry(name: str, entry: dict[str, Any]) -> bool:
    if name.strip().lower() == "deepseek":
        return True
    if str(entry.get("type") or "").strip().lower() == "deepseek":
        return True
    if str(entry.get("preset") or "").strip().lower() == "deepseek":
        return True
    base_url = str(entry.get("base_url") or "").strip().lower()
    return "api.deepseek.com" in base_url


def resolve_deepseek_ocr_config(config: dict[str, Any] | None = None) -> tuple[str, str]:
    """Return ``(api_key, ocr_endpoint_url)`` from config/provider.json or env fallback."""
    from providers.catalog import apply_to_config, resolve_api_key

    effective_cfg = apply_to_config(config) if config is not None else apply_to_config({})
    providers_cfg = (effective_cfg.get("llm") or {}).get("providers") or {}

    preferred_base = DEFAULT_DEEPSEEK_BASE_URL
    # Prioritize the canonical "deepseek" entry first, then any other deepseek-typed entry.
    ordered_names = [
        name for name in ("deepseek", *sorted(k for k in providers_cfg if k != "deepseek"))
        if name in providers_cfg and isinstance(providers_cfg[name], dict)
    ]
    for name in ordered_names:
        entry = providers_cfg[name]
        if not _is_deepseek_provider_entry(name, entry):
            continue
        base_url = str(entry.get("base_url") or "").strip()
        if base_url:
            preferred_base = base_url
        api_key = resolve_api_key(entry).strip()
        if api_key:
            return api_key, _normalize_ocr_endpoint(preferred_base)

    env_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    return env_key, _normalize_ocr_endpoint(preferred_base)


def ocr_capability_status(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Capability-aware self-knowledge payload for UI and service checks (no secret leaked)."""
    api_key, endpoint = resolve_deepseek_ocr_config(config)
    host = urlparse(endpoint).netloc or "api.deepseek.com"
    if api_key:
        return {
            "available": True,
            "provider": "deepseek",
            "endpoint_host": host,
            "reason_code": "ready",
            "reason": "已检测到 DeepSeek API Key，可在你确认后解析扫描版 PDF、课件与图片。",
            "action": "",
            "supported_extensions": sorted(SUPPORTED_OCR_EXTENSIONS),
            "max_file_bytes": MAX_OCR_FILE_BYTES,
            "max_pages": MAX_OCR_PAGES,
        }
    return {
        "available": False,
        "provider": "deepseek",
        "endpoint_host": host,
        "reason_code": "ocr_not_configured",
        "reason": "尚未配置 DeepSeek API Key，暂不可使用 DeepSeek OCR 云端解析。",
        "action": "前往「设置 → AI 与模型」配置 DeepSeek 供应商密钥后再试。",
        "supported_extensions": sorted(SUPPORTED_OCR_EXTENSIONS),
        "max_file_bytes": MAX_OCR_FILE_BYTES,
        "max_pages": MAX_OCR_PAGES,
    }


def _guess_mime_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    known = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".doc": "application/msword",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".ppt": "application/vnd.ms-powerpoint",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
    }
    if ext in known:
        return known[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def recognize_bytes_with_deepseek_ocr(
    filename: str,
    content: bytes,
    *,
    purpose: str = "rich_layout_recognition",
    config: dict[str, Any] | None = None,
    api_key: str | None = None,
    endpoint_url: str | None = None,
    cancel_token: CancelToken | None = None,
) -> DeepSeekOCRResult:
    """Upload raw file bytes to DeepSeek `/v1/tools/ocr` and return structured pages."""
    if cancel_token is not None and cancel_token.is_cancelled():
        raise RunCancelled(cancel_token.reason)

    safe_name = os.path.basename((filename or "").strip())
    ext = Path(safe_name).suffix.lower()
    if not safe_name or ext not in SUPPORTED_OCR_EXTENSIONS:
        raise OCRError(
            "ocr_unsupported_format",
            f"暂不支持对该格式执行 DeepSeek OCR（支持 PDF、Word、PPT 与常见图片格式）。",
        )
    if not content:
        raise OCRError("ocr_empty_result", "文件内容为空，无法执行 OCR 识别。")
    if len(content) > MAX_OCR_FILE_BYTES:
        raise OCRError(
            "ocr_file_too_large",
            "文件体积超过 DeepSeek OCR 单次 100 MB 上限，请压缩或拆分后再试。",
            status_code=413,
        )

    resolved_purpose = purpose if purpose in VALID_OCR_PURPOSES else "rich_layout_recognition"
    resolved_key, resolved_endpoint = resolve_deepseek_ocr_config(config)
    final_key = (api_key if api_key is not None else resolved_key).strip()
    final_endpoint = _normalize_ocr_endpoint(endpoint_url) if endpoint_url else resolved_endpoint
    if not final_key:
        raise OCRError(
            "ocr_not_configured",
            "尚未配置 DeepSeek API Key，请先在「设置 → AI 与模型」填写 DeepSeek 密钥。",
            status_code=409,
        )

    timeout = httpx.Timeout(
        connect=OCR_CONNECT_TIMEOUT_S,
        write=OCR_WRITE_TIMEOUT_S,
        read=OCR_READ_TIMEOUT_S,
        pool=OCR_CONNECT_TIMEOUT_S,
    )
    headers = {"Authorization": f"Bearer {final_key}"}
    mime_type = _guess_mime_type(safe_name)

    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                final_endpoint,
                headers=headers,
                data={"purpose": resolved_purpose},
                files={"file": (safe_name, content, mime_type)},
            )
    except httpx.TimeoutException as exc:
        raise OCRError(
            "ocr_timeout",
            "DeepSeek OCR 处理超时（单次最长 180 秒），请稍后重试或拆分较长文档。",
            status_code=504,
        ) from exc
    except httpx.HTTPError as exc:
        raise OCRError(
            "ocr_provider_error",
            "无法连接 DeepSeek OCR 服务，请检查网络或代理设置。",
            status_code=502,
        ) from exc

    if cancel_token is not None and cancel_token.is_cancelled():
        raise RunCancelled(cancel_token.reason)

    if response.status_code in (401, 403):
        raise OCRError(
            "ocr_auth_failed",
            "DeepSeek API Key 无效或无 OCR 权限，请在「设置 → AI 与模型」核对密钥。",
            status_code=401,
        )
    if response.status_code == 413:
        raise OCRError(
            "ocr_file_too_large",
            "文件体积超过 DeepSeek OCR 100 MB 上限。",
            status_code=413,
        )
    if response.status_code == 429:
        raise OCRError(
            "ocr_rate_limited",
            "DeepSeek OCR 请求过于频繁，请稍后重试。",
            status_code=429,
        )
    if response.status_code >= 400:
        raise OCRError(
            "ocr_provider_error",
            f"DeepSeek OCR 返回异常状态（HTTP {response.status_code}），请稍后重试。",
            status_code=502,
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise OCRError(
            "ocr_provider_error",
            "DeepSeek OCR 返回了无法解析的响应格式。",
            status_code=502,
        ) from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("pages"), list):
        raise OCRError(
            "ocr_provider_error",
            "DeepSeek OCR 响应缺少逐页识别结果。",
            status_code=502,
        )

    pages: list[OCRPage] = []
    warnings: list[str] = []
    for pos, raw_page in enumerate(payload.get("pages") or []):
        if not isinstance(raw_page, dict):
            continue
        raw_index = raw_page.get("index")
        page_index = int(raw_index) if isinstance(raw_index, int) else pos
        text = clean_deepseek_ocr_text(str(raw_page.get("text") or ""))
        finish_reason = str(raw_page.get("finish_reason") or "stop").strip() or "stop"
        if finish_reason == "length" and "ocr_page_truncated" not in warnings:
            warnings.append("ocr_page_truncated")
        pages.append(OCRPage(index=page_index, text=text, finish_reason=finish_reason))

    pages.sort(key=lambda p: p.index)
    page_count = int(payload.get("page_count") or len(pages))
    raw_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    usage = {
        "input_tokens": int(raw_usage.get("input_tokens") or 0),
        "output_tokens": int(raw_usage.get("output_tokens") or 0),
    }

    return DeepSeekOCRResult(
        ocr_id=str(payload.get("id") or ""),
        purpose=str(payload.get("purpose") or resolved_purpose),
        page_count=page_count,
        pages=pages,
        usage=usage,
        warnings=warnings,
    )


def recognize_file_with_deepseek_ocr(
    path: str | Path,
    *,
    purpose: str = "rich_layout_recognition",
    config: dict[str, Any] | None = None,
    api_key: str | None = None,
    endpoint_url: str | None = None,
    cancel_token: CancelToken | None = None,
) -> DeepSeekOCRResult:
    """Read a local file and send it to DeepSeek `/v1/tools/ocr`."""
    file_path = Path(path)
    if not file_path.is_file():
        raise OCRError("document_not_found", "找不到原始文件，无法执行 OCR 识别。", status_code=404)
    size = file_path.stat().st_size
    if size > MAX_OCR_FILE_BYTES:
        raise OCRError(
            "ocr_file_too_large",
            "文件体积超过 DeepSeek OCR 单次 100 MB 上限，请压缩或拆分后再试。",
            status_code=413,
        )
    return recognize_bytes_with_deepseek_ocr(
        file_path.name,
        file_path.read_bytes(),
        purpose=purpose,
        config=config,
        api_key=api_key,
        endpoint_url=endpoint_url,
        cancel_token=cancel_token,
    )


def _ocr_cache_path(workspace: str, content_hash: str, purpose: str) -> Path:
    import hashlib
    from knowledge.paths import knowledge_dir

    safe_hash = re.sub(r"[^a-fA-F0-9]", "", str(content_hash or ""))[:64]
    purpose_tag = hashlib.sha256(str(purpose or "").encode("utf-8")).hexdigest()[:8]
    cache_dir = Path(knowledge_dir(workspace)) / "ocr_cache"
    return cache_dir / f"{safe_hash}_{purpose_tag}.json"


def load_ocr_cache(workspace: str, content_hash: str, purpose: str = "rich_layout_recognition") -> DeepSeekOCRResult | None:
    """Load cached page-level DeepSeek OCR result for a document hash, if present."""
    import json

    if not workspace or not content_hash:
        return None
    cache_path = _ocr_cache_path(workspace, content_hash, purpose)
    if not cache_path.is_file():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        pages = [
            OCRPage(
                index=int(p["index"]),
                text=str(p.get("text") or ""),
                finish_reason=str(p.get("finish_reason") or "stop"),
            )
            for p in (payload.get("pages") or [])
            if isinstance(p, dict) and "index" in p
        ]
        if not pages:
            return None
        return DeepSeekOCRResult(
            ocr_id=str(payload.get("ocr_id") or f"cache:{content_hash[:12]}"),
            purpose=str(payload.get("purpose") or purpose),
            page_count=int(payload.get("page_count") or len(pages)),
            pages=pages,
            usage=payload.get("usage") if isinstance(payload.get("usage"), dict) else {},
            warnings=[str(w) for w in (payload.get("warnings") or [])],
        )
    except Exception:
        return None


def save_ocr_cache(
    workspace: str,
    content_hash: str,
    purpose: str,
    result: DeepSeekOCRResult,
) -> Path | None:
    """Persist page-level DeepSeek OCR output under ``.knowledge/ocr_cache/``."""
    import json

    if not workspace or not content_hash or not result.pages:
        return None
    cache_path = _ocr_cache_path(workspace, content_hash, purpose)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "content_hash": content_hash,
            "ocr_id": result.ocr_id,
            "purpose": result.purpose or purpose,
            "page_count": result.page_count or len(result.pages),
            "warnings": list(result.warnings),
            "usage": dict(result.usage or {}),
            "pages": [
                {
                    "index": int(p.index),
                    "text": str(p.text or ""),
                    "finish_reason": str(p.finish_reason or "stop"),
                }
                for p in result.pages
            ],
        }
        tmp_path = cache_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, cache_path)
        return cache_path
    except Exception:
        return None


def ocr_result_to_sections(
    result: DeepSeekOCRResult,
    *,
    source: str,
    doc_title: str,
    file_type: str,
    existing_page_texts: dict[int, str] | None = None,
) -> tuple[list[SourceSection], ExtractionReport]:
    """Convert page-level DeepSeek OCR output into Bobodan SourceSections and ExtractionReport."""
    normalized_type = (file_type or "pdf").lower().lstrip(".")
    is_slide = normalized_type in {"pptx", "ppt"}
    unit_type = "slide" if is_slide else "page"
    fallback_pages = existing_page_texts or {}

    sections: list[SourceSection] = []
    extracted_units = 0
    extracted_chars = 0
    warnings = list(result.warnings)

    for page in result.pages:
        page_num = page.index + 1
        text = page.text.strip()
        method = "deepseek_ocr"
        if not text and page_num in fallback_pages and fallback_pages[page_num].strip():
            text = fallback_pages[page_num].strip()
            method = "local_text_fallback"

        if text:
            extracted_units += 1
            extracted_chars += len(text)

        metadata: dict[str, Any] = {
            "file_type": normalized_type,
            "extraction_method": method,
        }
        if is_slide:
            metadata["slide_start"] = page_num
            metadata["slide_end"] = page_num
            unit_range = f"slide {page_num}"
        else:
            metadata["page_start"] = page_num
            metadata["page_end"] = page_num
            unit_range = f"p{page_num}"

        heading_path: list[str] = []
        if text:
            first_line = text.splitlines()[0].strip()
            if first_line.startswith("#"):
                clean_heading = first_line.lstrip("#").strip()
                if clean_heading and len(clean_heading) <= 100:
                    heading_path = [clean_heading]

        sections.append(
            SourceSection(
                source=source,
                doc_title=doc_title,
                unit_type=unit_type,
                unit_range=unit_range,
                heading_path=heading_path,
                text=text,
                metadata=metadata,
            )
        )

    total_units = max(len(sections), int(result.page_count or 0))
    empty_units = max(0, total_units - extracted_units)
    if total_units == 0 or extracted_units == 0:
        status: ExtractionStatus = "empty"
        if "no_searchable_text" not in warnings:
            warnings.append("no_searchable_text")
    elif empty_units == 0:
        status = "complete"
    else:
        status = "partial"
        if is_slide and "slides_without_text" not in warnings:
            warnings.append("slides_without_text")
        elif not is_slide and "scanned_or_empty_pages" not in warnings:
            warnings.append("scanned_or_empty_pages")

    report = ExtractionReport(
        file_type=normalized_type,
        parser="deepseek_ocr",
        status=status,
        total_units=total_units,
        extracted_units=extracted_units,
        empty_units=empty_units,
        extracted_characters=extracted_chars,
        image_count=0,
        warnings=sorted(set(warnings)),
    )
    return sections, report
