"""Image sizing and byte-budget preparation for multimodal VLM calls (adapted from Alma read.ts).

Guarantees:
- Keeps sharp PNG handwriting/formula photos lossless whenever `max(w, h) <= 1600` and
  `bytes <= 320 KB` (avoids JPEG ringing artifacts blurring subscripts and symbols).
- Downscales oversized phone photos proportionally to <= 1600px longest side and <= 320 KB,
  stepping JPEG quality gracefully only when lossless PNG exceeds the byte budget.
- Fails gracefully to original bytes if Pillow cannot decode the buffer.
"""

from __future__ import annotations

import io

MAX_IMAGE_LONGEST_SIDE = 1600
MAX_MODEL_IMAGE_BYTES = 320 * 1024  # 320 KiB


def prepare_image_for_vision(
    content: bytes,
    mime_type: str = "image/png",
    *,
    max_longest_side: int = MAX_IMAGE_LONGEST_SIDE,
    max_bytes: int = MAX_MODEL_IMAGE_BYTES,
) -> tuple[bytes, str]:
    """Return `(prepared_bytes, resolved_mime)` fitted within vision token/payload budgets."""
    normalized_mime = (mime_type or "image/png").split(";")[0].strip().lower()
    if not content:
        return content, normalized_mime

    try:
        from PIL import Image, ImageOps
    except ImportError:
        return content, normalized_mime

    try:
        with Image.open(io.BytesIO(content)) as raw_img:
            img = ImageOps.exif_transpose(raw_img)
            w, h = img.size
            longest = max(w, h)
            is_png = (raw_img.format or "").upper() == "PNG" or normalized_mime == "image/png"

            # Fast path: sharp lossless PNG already within both dimension and byte budgets.
            if is_png and longest <= max_longest_side and len(content) <= max_bytes:
                return content, "image/png"

            # Fast path: non-PNG already within both budgets.
            if not is_png and longest <= max_longest_side and len(content) <= max_bytes:
                out_mime = "image/jpeg" if normalized_mime in {"image/jpg", "image/jpeg"} else normalized_mime
                return content, out_mime

            if longest > max_longest_side:
                scale = max_longest_side / float(longest)
                new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
                img = img.resize(new_size, Image.Resampling.LANCZOS)

            # Try lossless optimized PNG first when original was PNG so formulas/lines stay crisp.
            if is_png:
                png_buf = io.BytesIO()
                img.save(png_buf, format="PNG", optimize=True)
                png_bytes = png_buf.getvalue()
                if len(png_bytes) <= max_bytes:
                    return png_bytes, "image/png"

            # Convert to RGB on white paper background for JPEG encoding.
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                bg = Image.new("RGB", img.size, (255, 255, 255))
                rgba = img.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[-1])
                rgb = bg
            else:
                rgb = img.convert("RGB")

            for quality in (88, 78, 68, 58):
                jpg_buf = io.BytesIO()
                rgb.save(jpg_buf, format="JPEG", quality=quality, optimize=True)
                jpg_bytes = jpg_buf.getvalue()
                if len(jpg_bytes) <= max_bytes:
                    return jpg_bytes, "image/jpeg"

            # Final downscale pass for extremely dense high-frequency photos.
            cur = rgb
            for side in (1280, 1024):
                if max(cur.size) > side:
                    scale = side / float(max(cur.size))
                    cur = cur.resize(
                        (max(1, int(round(cur.size[0] * scale))), max(1, int(round(cur.size[1] * scale)))),
                        Image.Resampling.LANCZOS,
                    )
                jpg_buf = io.BytesIO()
                cur.save(jpg_buf, format="JPEG", quality=72, optimize=True)
                jpg_bytes = jpg_buf.getvalue()
                if len(jpg_bytes) <= max_bytes:
                    return jpg_bytes, "image/jpeg"

            return jpg_bytes, "image/jpeg"
    except Exception:
        return content, normalized_mime
