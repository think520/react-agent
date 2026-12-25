"""Read-only paged slice reader for spilled large tool outputs (Alma overflowStore pattern)."""

from __future__ import annotations

from core.tool_overflow import read_tool_overflow_slice
from .base import ToolResult, register_tool


def read_overflow_slice(
    archive_id: str,
    offset: int = 0,
    limit: int = 6000,
    workspace: str = ".",
) -> ToolResult:
    """Read a character slice from a previously spilled tool output archive in the current library."""
    chunk, total = read_tool_overflow_slice(workspace, archive_id, offset=offset, limit=limit)
    if chunk is None:
        return ToolResult(
            ok=False,
            content=f"找不到归档片段 `{archive_id}`（可能已过期清理或不属于当前资料库）。",
            data={"code": "overflow_not_found", "archive_id": archive_id},
        )
    safe_offset = max(0, min(int(offset or 0), total))
    end = safe_offset + len(chunk)
    remaining = max(0, total - end)
    header = (
        f"[归档片段 archive_id={archive_id} | 区间 {safe_offset}..{end} / 共 {total} 字符"
        + (f" | 剩余 {remaining} 字符]" if remaining > 0 else " | 已到末尾]")
    )
    return ToolResult(
        ok=True,
        content=f"{header}\n\n{chunk}",
        data={
            "archive_id": archive_id,
            "offset": safe_offset,
            "end": end,
            "total_chars": total,
            "has_more": remaining > 0,
        },
    )


register_tool(
    name="read_overflow_slice",
    description=(
        "当某次工具返回内容过长被自动归档（提示 archive_id）时，按字符偏移分页回读完整内容。"
        "只读且按当前资料库严格隔离。"
    ),
    params_schema={
        "type": "object",
        "properties": {
            "archive_id": {
                "type": "string",
                "description": "截断提示中给出的 16 位十六进制 archive_id。",
            },
            "offset": {
                "type": "integer",
                "description": "起始字符偏移量（默认 0）。",
            },
            "limit": {
                "type": "integer",
                "description": "本次读取的字符数上限（默认 6000，最大 16000）。",
            },
        },
        "required": ["archive_id"],
    },
    func=read_overflow_slice,
)
