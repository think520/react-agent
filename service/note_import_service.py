"""Handwritten note transcription, dual-engine routing (VLM + DeepSeek OCR), and visual proofread.

Design contract (Wave B+):
- Explicit user confirmation required before sending any local file to a cloud model or OCR API.
- Images (1..6 photos per merge batch) prefer a configured vision-capable LLM with an
  anti-hallucination prompt that marks illegible spots as `[模糊]`. When no vision model is
  configured, or when uploading a multi-page scanned PDF, routes transparently to DeepSeek OCR
  and reports `engine_used` + `fallback_reason` explicitly (never silent downgrade).
- Objective 3-tier quality grading (`high` | `review` | `low`) based strictly on verifiable
  signals (`[模糊]` count, image resolution < 800px, OCR warnings / low text) — never asks
  an LLM to invent a fake accuracy percentage.
- Original handwritten images are persisted to the note's private asset folder (`.knowledge/note_assets/`
  or `~/.bobodan/note_assets/`) so users can compare against original handwriting later and
  run visual-assisted formula proofreading ("原图 + 草稿" together).
"""

from __future__ import annotations

import base64
import os
import re
from pathlib import Path
from typing import Any

from service._result import err as _err
from service._result import ok as _ok

MAX_NOTE_IMAGES_PER_IMPORT = 6
MAX_NOTE_IMAGE_BYTES = 20 * 1024 * 1024
MAX_NOTE_PDF_BYTES = 100 * 1024 * 1024
MAX_NOTE_CONTENT_LENGTH = 20_000
LOW_RES_DIMENSION_THRESHOLD = 800

NOTE_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
NOTE_PDF_EXTENSIONS = frozenset({".pdf"})

_UNCLEAR_VARIANT_RE = re.compile(r"(?:\[\s*模糊\s*\]|【\s*模糊\s*】)")

_HANDWRITING_VISION_TRANSCRIBE_PROMPT = """\
你是手写学习笔记高保真转录助手。请逐字转录图片中的手写与印刷笔记：
1. 严格保留原有标题层级、列表结构、符号与公式，将数学公式转为规范 KaTeX/LaTeX 语法（行内 `$...$`、独立块 `$$...$$`）。
2. 遇到字迹潦草模糊、反光遮挡或无法确定的地方，请直接用 `[模糊]` 标出，不要自行猜测、脑补或扩写未出现的内容。
3. 已被划掉、涂改作废的草稿请直接忽略，不要转录。
4. 直接输出整理后的 Markdown 正文，不要外包 ```markdown 代码块，不要附加解释说明。
"""

_NOTE_VISUAL_POLISH_PROMPT = """\
你是学习笔记看图校对与公式排版助手。你会同时收到「用户的原始手写照片」和「当前识别草稿」：
1. 逐句对照原始照片修正草稿中的错别字、漏字与不规范数学公式（统一为 KaTeX/LaTeX 行内 `$...$`、独立块 `$$...$$`），并理顺 Markdown 标题与列表层级。
2. 若原图对应位置确实字迹模糊无法辨认，请保留或标出 `[模糊]`，严禁脑补原图中不存在的结论、定理或推导步骤。
3. 直接输出校对后的完整 Markdown 正文，不要外包 ```markdown 代码块，不要附加解释说明。
"""

_NOTE_TEXT_POLISH_PROMPT = """\
你是学习笔记排版校对助手。请对用户的学习笔记（可能来自手写照片识别）做轻量校对：
1. 只修正常见识别错别字、统一数学公式为规范 KaTeX/LaTeX 语法（行内 `$...$`、独立块 `$$...$$`），并理顺 Markdown 标题与列表层级。
2. 原文中的 `[模糊]` 标记请务必原样保留，不要自行猜测填字；严禁篡改原意、严禁编造原笔记中不存在的结论或定理、严禁删减解题步骤。
3. 直接输出整理后的完整 Markdown 正文，不要外包 ```markdown 代码块，不要附加解释说明。
"""


def strip_outer_markdown_fence(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```") and cleaned.endswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2:
            return "\n".join(lines[1:-1]).strip()
    return cleaned


def normalize_unclear_markers(text: str) -> str:
    if not text:
        return ""
    return _UNCLEAR_VARIANT_RE.sub("[模糊]", text)


def count_unclear_markers(text: str) -> int:
    if not text:
        return 0
    return len(_UNCLEAR_VARIANT_RE.findall(text))


def assess_transcription_quality(
    markdown: str,
    *,
    warnings: list[str] | None = None,
    low_res_files: list[str] | None = None,
) -> dict[str, Any]:
    """Return an objective 3-tier quality report without fake LLM accuracy percentages."""
    normalized = normalize_unclear_markers(markdown or "")
    unclear_count = count_unclear_markers(normalized)
    body_without_markers = normalized.replace("[模糊]", "")
    compact_len = len(re.sub(r"\s+", "", body_without_markers))

    merged_warnings: list[str] = []
    for warning in warnings or []:
        text = str(warning or "").strip()
        if text and text not in merged_warnings:
            merged_warnings.append(text)
    if low_res_files:
        names = "、".join(low_res_files[:3])
        extra = f" 等 {len(low_res_files)} 张" if len(low_res_files) > 3 else ""
        merged_warnings.append(
            f"检测到「{names}{extra}」分辨率偏低（宽或高不足 {LOW_RES_DIMENSION_THRESHOLD}px），若细节偏糊建议分上半页、下半页近拍重传。"
        )

    has_severe_warning = any(
        token in warning
        for warning in merged_warnings
        for token in ("截断", "空白", "未识别", "length", "empty")
    )

    if compact_len < 15 or unclear_count >= 5 or has_severe_warning:
        level = "low"
        if compact_len < 15:
            summary = "识别出的有效文字偏少，建议检查光线与对焦后重拍或分半页重传。"
        elif unclear_count >= 5:
            summary = f"标出 {unclear_count} 处 [模糊]，字迹较密集或偏模糊，建议对照原图逐处核对或分半页重拍。"
        else:
            summary = "识别过程中触发告警，建议对照原图仔细复核内容。"
    elif unclear_count > 0 or merged_warnings:
        level = "review"
        if unclear_count > 0:
            summary = f"已标出 {unclear_count} 处 [模糊]，建议点击跳转并对照原图确认后再保存。"
        else:
            summary = "识别完成，但存在轻微图像/解析提醒，建议快速浏览核对。"
    else:
        level = "high"
        summary = "识别完整且未发现 [模糊] 标记，可快速浏览公式后直接保存。"

    return {
        "level": level,
        "unclear_count": unclear_count,
        "summary": summary,
        "warnings": merged_warnings,
    }


def _parse_provider_ref(value: str | None) -> tuple[str | None, str | None]:
    raw = (value or "").strip()
    if not raw:
        return None, None
    if "::" in raw:
        provider_name, model_name = raw.split("::", 1)
        return provider_name.strip() or None, model_name.strip() or None
    return raw, None


def list_note_import_capabilities(
    config: dict[str, Any] | None = None,
    preferences: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect configured vision-capable models and DeepSeek OCR readiness."""
    from rag.ocr_deepseek import ocr_capability_status
    from service.agent_service import AgentService

    default_ref = str(((preferences or {}).get("ai") or {}).get("default_provider") or "").strip()
    default_provider, default_model = _parse_provider_ref(default_ref)

    vision_models: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    providers_result = AgentService.list_providers(config or {})
    for entry in providers_result.get("providers") or []:
        if not isinstance(entry, dict) or not entry.get("configured"):
            continue
        provider_name = str(entry.get("name") or "").strip()
        if not provider_name:
            continue
        provider_default_model = str(entry.get("model") or "").strip()
        raw_models = entry.get("models") or []
        added_for_provider = False
        for item in raw_models:
            if not isinstance(item, dict) or not item.get("supports_vision"):
                continue
            model_id = str(item.get("id") or "").strip()
            if not model_id:
                continue
            ref = f"{provider_name}::{model_id}"
            if ref in seen_refs:
                continue
            seen_refs.add(ref)
            display_name = str(item.get("name") or model_id).strip()
            is_default = (
                provider_name == default_provider
                and (default_model == model_id or (not default_model and model_id == provider_default_model))
            )
            vision_models.append({
                "ref": ref,
                "provider": provider_name,
                "model": model_id,
                "label": f"{provider_name} · {display_name}",
                "is_default": is_default,
            })
            added_for_provider = True
        if not added_for_provider and entry.get("supports_vision") and provider_default_model:
            ref = f"{provider_name}::{provider_default_model}"
            if ref not in seen_refs:
                seen_refs.add(ref)
                is_default = provider_name == default_provider
                vision_models.append({
                    "ref": ref,
                    "provider": provider_name,
                    "model": provider_default_model,
                    "label": f"{provider_name} · {provider_default_model}",
                    "is_default": is_default,
                })

    vision_models.sort(key=lambda item: (0 if item["is_default"] else 1, item["provider"], item["model"]))
    ocr_status = ocr_capability_status(config)
    recommended_image_engine = (
        "vision" if vision_models
        else ("deepseek_ocr" if ocr_status.get("available") else "unavailable")
    )
    recommended_pdf_engine = "deepseek_ocr" if ocr_status.get("available") else "unavailable"
    return {
        "vision_available": bool(vision_models),
        "vision_models": vision_models,
        "recommended_image_engine": recommended_image_engine,
        "recommended_pdf_engine": recommended_pdf_engine,
        "max_images": MAX_NOTE_IMAGES_PER_IMPORT,
        "max_content_length": MAX_NOTE_CONTENT_LENGTH,
        "low_res_threshold": LOW_RES_DIMENSION_THRESHOLD,
        "ocr": ocr_status,
    }


def _select_vision_model(
    capabilities: dict[str, Any],
    requested_ref: str | None = None,
) -> dict[str, Any] | None:
    vision_models = capabilities.get("vision_models") or []
    if not vision_models:
        return None
    req_provider, req_model = _parse_provider_ref(requested_ref)
    if req_provider:
        for item in vision_models:
            if item["provider"] == req_provider and (not req_model or item["model"] == req_model):
                return item
        for item in vision_models:
            if item["provider"] == req_provider:
                return item
    return vision_models[0]


def _encode_data_url(content: bytes, mime_type: str) -> str:
    from core.image_budget import prepare_image_for_vision

    prepared_bytes, resolved_mime = prepare_image_for_vision(content, mime_type)
    encoded = base64.b64encode(prepared_bytes).decode("ascii")
    return f"data:{resolved_mime};base64,{encoded}"


def _stem_title(filename: str) -> str:
    stem = Path(os.path.basename(filename or "")).stem.strip()
    return stem or "手写笔记"


def transcribe_note_files(
    files: list[tuple[str, bytes, str]],
    *,
    engine: str = "auto",
    provider_ref: str | None = None,
    scope: str = "library",
    confirmed: bool = False,
    config: dict[str, Any] | None = None,
    preferences: dict[str, Any] | None = None,
    runtime: Any = None,
    memory_service: Any = None,
) -> dict[str, Any]:
    """Transcribe 1..6 handwritten photos or 1 scanned PDF into a proofread-ready note draft."""
    if not confirmed:
        return _err("请先确认将手写笔记发送至云端模型进行识别。", code="note_import_confirmation_required")
    if not files:
        return _err("请至少选择一张手写照片或一份扫描 PDF。", code="empty_upload")

    resolved_scope = scope if scope in {"library", "global"} else "library"
    normalized_engine = (engine or "auto").strip().lower()
    if normalized_engine not in {"auto", "vision", "deepseek_ocr"}:
        return _err("不支持的识别引擎选项。", code="invalid_engine")

    image_items: list[tuple[str, bytes, str]] = []
    pdf_items: list[tuple[str, bytes, str]] = []
    for raw_name, content, mime_type in files:
        safe_name = os.path.basename((raw_name or "").strip()) or "handwriting.png"
        ext = Path(safe_name).suffix.lower()
        norm_mime = (mime_type or "").split(";")[0].strip().lower()
        if not content:
            return _err(f"「{safe_name}」为空文件，无法识别。", code="empty_file")
        if ext in NOTE_PDF_EXTENSIONS or norm_mime == "application/pdf":
            if len(content) > MAX_NOTE_PDF_BYTES:
                return _err(f"「{safe_name}」超过 100 MB 上限，请压缩或拆分后再试。", code="file_too_large")
            pdf_items.append((safe_name, content, "application/pdf"))
        elif ext in NOTE_IMAGE_EXTENSIONS or norm_mime.startswith("image/"):
            if len(content) > MAX_NOTE_IMAGE_BYTES:
                return _err(f"「{safe_name}」超过单张 20 MB 图片上限。", code="file_too_large")
            image_items.append((safe_name, content, norm_mime))
        else:
            return _err(
                f"暂不支持将「{safe_name}」作为手写/扫描笔记识别（支持 PNG/JPG/WEBP 图片与 PDF）。",
                code="unsupported_file_type",
            )

    if image_items and pdf_items:
        return _err("单次识别请勿混选图片与 PDF；多张手写照片可一起合并，扫描 PDF 请单独导入。", code="mixed_file_types")
    if len(pdf_items) > 1:
        return _err("扫描 PDF 请逐份导入识别。", code="too_many_pdfs")
    if len(image_items) > MAX_NOTE_IMAGES_PER_IMPORT:
        return _err(f"单篇笔记最多支持合并 {MAX_NOTE_IMAGES_PER_IMPORT} 张手写照片。", code="too_many_images")

    capabilities = list_note_import_capabilities(config, preferences)
    ocr_available = bool((capabilities.get("ocr") or {}).get("available"))
    selected_vision = _select_vision_model(capabilities, provider_ref)

    fallback_reason = ""
    if pdf_items:
        if normalized_engine == "vision":
            return _err(
                "多页扫描 PDF 请使用 DeepSeek OCR 解析；单张或多张手写照片支持视觉模型防脑补转录。",
                code="vision_not_supported_for_pdf",
            )
        if not ocr_available:
            return _err(
                "尚未配置 DeepSeek API Key，暂不可使用 DeepSeek OCR 解析扫描 PDF。",
                code="ocr_not_configured",
            )
        effective_engine = "deepseek_ocr"
    else:
        if normalized_engine == "vision":
            if not selected_vision:
                return _err(
                    "尚未配置支持视觉的多模态模型，请先在「设置 → AI 与模型」配置，或改用 DeepSeek OCR。",
                    code="vision_not_configured",
                )
            effective_engine = "vision"
        elif normalized_engine == "deepseek_ocr":
            if not ocr_available:
                return _err(
                    "尚未配置 DeepSeek API Key，暂不可使用 DeepSeek OCR。",
                    code="ocr_not_configured",
                )
            effective_engine = "deepseek_ocr"
        else:
            if selected_vision:
                effective_engine = "vision"
            elif ocr_available:
                effective_engine = "deepseek_ocr"
                fallback_reason = "当前未配置支持视觉的多模态模型，已透明切换至 DeepSeek OCR（如需自动标出 [模糊]，可在设置中添加视觉模型）。"
            else:
                return _err(
                    "尚未配置支持视觉的模型或 DeepSeek OCR，请先在「设置 → AI 与模型」完成配置。",
                    code="no_recognition_engine",
                )

    saved_assets: list[dict[str, Any]] = []
    low_res_files: list[str] = []
    if image_items and memory_service is not None:
        for safe_name, content, mime_type in image_items:
            saved = memory_service.save_note_asset(
                scope=resolved_scope,
                filename=safe_name,
                content=content,
                mime_type=mime_type,
            )
            if not saved.get("ok"):
                for prev in saved_assets:
                    memory_service.delete_note_asset(prev["asset_id"], scope=resolved_scope)
                return saved
            asset = saved["asset"]
            saved_assets.append(asset)
            width = asset.get("width")
            height = asset.get("height")
            if (width and width < LOW_RES_DIMENSION_THRESHOLD) or (height and height < LOW_RES_DIMENSION_THRESHOLD):
                low_res_files.append(safe_name)

    def _cleanup_saved_assets() -> None:
        if memory_service is None:
            return
        for asset in saved_assets:
            memory_service.delete_note_asset(asset["asset_id"], scope=resolved_scope)

    sections: list[str] = []
    warnings: list[str] = []
    model_label = "DeepSeek OCR"

    if effective_engine == "vision":
        assert selected_vision is not None
        if runtime is None:
            _cleanup_saved_assets()
            return _err("视觉模型运行时不可用。", code="provider_unavailable")
        try:
            provider = runtime.create_provider(selected_vision["provider"], model=selected_vision["model"])
        except Exception as exc:
            _cleanup_saved_assets()
            return _err(f"无法初始化视觉模型（{selected_vision['label']}）：{exc}", code="provider_unavailable")

        model_label = selected_vision["label"]
        total_images = len(image_items)
        for index, (safe_name, content, mime_type) in enumerate(image_items, start=1):
            resolved_mime = (
                saved_assets[index - 1]["mime_type"]
                if index - 1 < len(saved_assets)
                else (mime_type or "image/png")
            )
            data_url = _encode_data_url(content, resolved_mime)
            prompt_text = (
                f"这是同一篇手写笔记的第 {index}/{total_images} 张局部特写（文件名：{safe_name}），请忠实逐字转录本张内容："
                if total_images > 1
                else f"请忠实逐字转录这张手写笔记照片（文件名：{safe_name}）："
            )
            try:
                response = provider.complete([
                    {"role": "system", "content": _HANDWRITING_VISION_TRANSCRIBE_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt_text},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    },
                ])
            except Exception as exc:
                _cleanup_saved_assets()
                return _err(f"视觉模型识别「{safe_name}」失败：{exc}", code="vision_transcribe_failed")

            piece = normalize_unclear_markers(strip_outer_markdown_fence(str(getattr(response, "content", "") or "")))
            if piece:
                sections.append(piece)
            else:
                warnings.append(f"第 {index} 张图片「{safe_name}」未识别出文字内容。")
    else:
        from rag.ocr_deepseek import OCRError, recognize_bytes_with_deepseek_ocr

        target_items = pdf_items or image_items
        for index, (safe_name, content, _mime) in enumerate(target_items, start=1):
            try:
                ocr_result = recognize_bytes_with_deepseek_ocr(
                    safe_name,
                    content,
                    purpose="rich_layout_recognition",
                    config=config,
                )
            except OCRError as exc:
                _cleanup_saved_assets()
                return _err(exc.message, code=exc.code)
            except Exception as exc:
                _cleanup_saved_assets()
                return _err(f"DeepSeek OCR 识别「{safe_name}」失败：{exc}", code="ocr_failed")

            warnings.extend(ocr_result.warnings or [])
            page_parts: list[str] = []
            for page in ocr_result.pages:
                body = page.text.strip()
                if not body:
                    continue
                if len(ocr_result.pages) > 1:
                    page_parts.append(f"## 第 {page.index + 1} 页\n{body}")
                else:
                    page_parts.append(body)
            joined = "\n\n".join(page_parts).strip()
            if joined:
                sections.append(normalize_unclear_markers(joined))
            else:
                warnings.append(f"「{safe_name}」未提取出可读取文字。")

    merged_body = "\n\n".join(sections).strip()
    if not merged_body:
        _cleanup_saved_assets()
        return _err("未能从上传内容中识别出可读取文字，请检查光线、对焦后重试。", code="note_transcribe_empty")

    first_name = (pdf_items or image_items)[0][0]
    default_title = _stem_title(first_name)
    first_line = (merged_body.splitlines()[0] if merged_body.splitlines() else "").strip()
    if first_line.startswith("# "):
        title = first_line[2:].strip() or default_title
        markdown = merged_body
    else:
        title = default_title
        markdown = f"# {default_title}\n\n{merged_body}"

    truncated = len(markdown) > MAX_NOTE_CONTENT_LENGTH + 150
    if truncated:
        warnings.append(f"识别正文超过单篇 {MAX_NOTE_CONTENT_LENGTH} 字上限，保存前请适当精简或拆分笔记。")

    quality = assess_transcription_quality(
        markdown,
        warnings=warnings,
        low_res_files=low_res_files,
    )
    return _ok(
        title=title,
        markdown=markdown,
        engine_used=effective_engine,
        model_label=model_label,
        fallback_reason=fallback_reason,
        assets=saved_assets,
        quality=quality,
        truncated=truncated,
    )


def polish_note_with_optional_vision(
    markdown: str,
    *,
    asset_ids: list[str] | None = None,
    scope: str = "library",
    provider_ref: str | None = None,
    config: dict[str, Any] | None = None,
    preferences: dict[str, Any] | None = None,
    runtime: Any = None,
    memory_service: Any = None,
) -> dict[str, Any]:
    """Proofread formulas & OCR typos, sending original handwriting photos to VLM when available."""
    resolved_scope = scope if scope in {"library", "global"} else "library"
    capabilities = list_note_import_capabilities(config, preferences)

    loaded_images: list[tuple[str, bytes, str]] = []
    if asset_ids and memory_service is not None:
        for asset_id in asset_ids[:MAX_NOTE_IMAGES_PER_IMPORT]:
            loaded = memory_service.read_note_asset(asset_id, scope=resolved_scope)
            if loaded.get("ok"):
                loaded_images.append((asset_id, loaded["content"], loaded["mime_type"]))

    vision_target = _select_vision_model(capabilities, provider_ref) if loaded_images else None
    used_vision = False
    model_label = ""
    mode_note = ""

    if loaded_images and vision_target and runtime is not None:
        try:
            provider = runtime.create_provider(vision_target["provider"], model=vision_target["model"])
        except Exception as exc:
            return _err(f"视觉模型不可用：{exc}", code="provider_unavailable")
        content_parts: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    "以下是当前笔记识别草稿，请严格对照附带的原始手写照片核对错字与数学公式排版，"
                    "确实模糊看不清处保留或标出 [模糊]：\n\n" + markdown
                ),
            }
        ]
        for _aid, img_bytes, mime_type in loaded_images:
            content_parts.append({
                "type": "image_url",
                "image_url": {"url": _encode_data_url(img_bytes, mime_type)},
            })
        try:
            response = provider.complete([
                {"role": "system", "content": _NOTE_VISUAL_POLISH_PROMPT},
                {"role": "user", "content": content_parts},
            ])
        except Exception as exc:
            return _err(f"看图复核公式暂时不可用：{exc}", code="note_polish_failed")
        used_vision = True
        model_label = vision_target["label"]
        mode_note = f"已结合原始手写照片通过「{model_label}」完成看图校对与公式排版。"
    else:
        requested = provider_ref or str(((preferences or {}).get("ai") or {}).get("default_provider") or "")
        provider_name, model_name = _parse_provider_ref(requested)
        try:
            provider = runtime.create_provider(provider_name, model=model_name)
        except Exception as exc:
            return _err(str(exc), code="provider_unavailable")
        try:
            response = provider.complete([
                {"role": "system", "content": _NOTE_TEXT_POLISH_PROMPT},
                {"role": "user", "content": markdown},
            ])
        except Exception as exc:
            return _err(f"公式排版修正暂时不可用：{exc}", code="note_polish_failed")
        model_label = f"{provider_name or 'default'} · {getattr(provider, 'model', None) or model_name or ''}".strip(" ·")
        if loaded_images:
            mode_note = "当前未配置支持视觉的模型，已按纯文本完成公式排版校对（保留所有 [模糊] 标记）。"
        else:
            mode_note = "已完成公式与排版校对（仅修语法不改原意，可随时撤回）。"

    polished = normalize_unclear_markers(strip_outer_markdown_fence(str(getattr(response, "content", "") or ""))) or markdown
    quality = assess_transcription_quality(polished)
    return _ok(
        markdown=polished,
        used_vision=used_vision,
        model_label=model_label,
        mode_note=mode_note,
        quality=quality,
    )
