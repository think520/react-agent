"""Format search results for LLM consumption.

Handles both legacy (dict-based) and new (RetrievalHit-based) result formats.

W2-EVID-01：每条证据有一个**引用标签**（``[S3fa9c1]``）。标签只由 source_id 决定，
所以同一片段在一轮里被检索多次、或既出现在预检索又出现在工具结果里，标签都一样；
运行时门禁（``service.evidence_policy.CitationPolicy``）据此核对回答里的引用
是否都来自本轮真实拿到的证据。
"""

import hashlib
import re

# 引用标签的**确切形状**：S + 6 位小写十六进制（与 cite_label 一致），后面不能紧跟 "(" ——
# 那是 Markdown 链接文字。2026-11-11 合并前审查：旧的宽松形状把数学记号 [S3]、代码里的
# List[String]、步骤编号 [Step1] 都当成伪造引用剥掉。代价是模型自编的 [S1] 不再按形状被抓，
# 但它与数学记号无法区分；形状正确而不在本轮证据里的标签仍然会被门禁拦下。
CITATION_MARKER = re.compile(r"\[(S[0-9a-f]{6})\](?!\()")

def _mask_code(text: str) -> str:
    """Mask Markdown fenced code blocks and inline code spans preserving exact indices.

    Follows CommonMark backtick-run and line-start fence rules so multi-backtick
    inline spans (e.g. `` ` ``) or fenced tokens inside inline code cannot swallow
    subsequent prose citations and bypass CitationPolicy.
    """
    src = text or ""
    n = len(src)
    if not src or ("`" not in src and "~" not in src):
        return src

    out = list(src)
    i = 0
    at_line_start = True
    while i < n:
        ch = src[i]
        # 1. Line-start fenced code block (up to 3 leading spaces + >=3 ` or ~)
        if at_line_start:
            j = i
            spaces = 0
            while j < n and src[j] == " " and spaces < 3:
                j += 1
                spaces += 1
            if j < n and src[j] in ("`", "~"):
                fence_char = src[j]
                k = j
                while k < n and src[k] == fence_char:
                    k += 1
                fence_len = k - j
                if fence_len >= 3:
                    # CommonMark: backtick info string cannot contain backticks
                    line_end = src.find("\n", k)
                    info_end = n if line_end == -1 else line_end
                    info_str = src[k:info_end]
                    if fence_char == "~" or "`" not in info_str:
                        pos = info_end + 1 if line_end != -1 else n
                        close_end = n
                        while pos < n:
                            nl = src.find("\n", pos)
                            end_of_line = n if nl == -1 else nl
                            s = pos
                            sp = 0
                            while s < end_of_line and src[s] == " " and sp < 3:
                                s += 1
                                sp += 1
                            c = s
                            while c < end_of_line and src[c] == fence_char:
                                c += 1
                            if (c - s) >= fence_len and src[c:end_of_line].strip() == "":
                                close_end = end_of_line + 1 if nl != -1 else n
                                break
                            pos = end_of_line + 1 if nl != -1 else n
                        for idx in range(i, close_end):
                            out[idx] = " "
                        i = close_end
                        at_line_start = True
                        continue

        # 2. Inline code span: exact matching run of N backticks
        if ch == "`":
            k = i
            while k < n and src[k] == "`":
                k += 1
            run_len = k - i
            search_pos = k
            found_end = -1
            while search_pos < n:
                nxt = src.find("`", search_pos)
                if nxt == -1:
                    break
                m = nxt
                while m < n and src[m] == "`":
                    m += 1
                if (m - nxt) == run_len:
                    found_end = m
                    break
                search_pos = m
            if found_end != -1:
                for idx in range(i, found_end):
                    out[idx] = " "
                i = found_end
                at_line_start = False
                continue
            # Unmatched backtick run: literal text, advance past whole run.
            i = k
            at_line_start = False
            continue

        at_line_start = ch == "\n"
        i += 1

    return "".join(out)


def citation_matches(text: str) -> list[re.Match]:
    """正文里（代码之外）的引用标签匹配，位置对应原文。"""
    return list(CITATION_MARKER.finditer(_mask_code(text)))


CITATION_INSTRUCTION = (
    "引用规则：句子依据了某条资料，就在句末原样照抄它的方括号引用标签（形如 [S 加 6 位字符]，见每条资料开头）。"
    "只能使用本轮给出的标签，不要自己编号；通用知识、概念地图和个人知识不加标签。"
)


def cite_label(source_id: str) -> str:
    """source_id → 引用标签。确定性：同一个 source_id 永远得到同一个标签。"""
    digest = hashlib.sha1(str(source_id or "").encode("utf-8")).hexdigest()[:6]
    return f"S{digest}"


def hit_source_id(hit: dict) -> str:
    """检索命中的稳定身份：优先 chunk_id，旧数据退回 source（与界面来源一致）。"""
    return str(hit.get("chunk_id") or hit.get("source") or "")


def cited_labels(text: str) -> list[str]:
    """按出现顺序列出回答里的引用标签（去重）。"""
    seen: list[str] = []
    for match in citation_matches(text):
        label = match.group(1)
        if label not in seen:
            seen.append(label)
    return seen


def format_search_results(results: list[dict]) -> str:
    """Format search results for an LLM tool response.

    Each result dict may contain:
    - text, source, score (legacy)
    - metadata.heading_text, metadata.page_start, metadata.slide_start (new)
    - retrievers (new)
    - match_context (grep results)
    """
    if not results:
        return "No matching knowledge chunks found."

    lines = []
    for result in results:
        source = str(result.get("source") or "")
        score = float(result.get("score") or 0.0)
        text = str(result.get("text") or "").strip()
        retrievers = result.get("retrievers") or []
        match_context = result.get("match_context")

        # Build header — only emit citation tag when source_id is non-empty so every
        # emitted label is guaranteed accepted by CitationPolicy (round-trip invariant).
        sid = hit_source_id(result)
        prefix = f"[{cite_label(sid)}] " if sid else ""
        header_parts = [f"{prefix}source={source} score={score:.3f}"]

        # Add heading info from metadata
        meta = result.get("metadata") or {}
        heading_text = meta.get("heading_text", "")
        if heading_text:
            header_parts.append(f"heading={heading_text}")

        # Page/slide info
        page_start = meta.get("page_start")
        page_end = meta.get("page_end")
        if page_start:
            page_str = f"p{page_start}"
            if page_end and page_end != page_start:
                page_str += f"-p{page_end}"
            header_parts.append(f"page={page_str}")

        slide_start = meta.get("slide_start")
        slide_end = meta.get("slide_end")
        if slide_start:
            slide_str = f"slide {slide_start}"
            if slide_end and slide_end != slide_start:
                slide_str += f"-{slide_end}"
            header_parts.append(slide_str)

        # Retriever info
        if retrievers:
            header_parts.append(f"via={','.join(retrievers)}")

        header = " ".join(header_parts)

        # Build body
        body_parts = [text]

        # Add grep match context if available
        if match_context and match_context != text:
            body_parts.append(f"\n[match context]\n{match_context}")

        body = "\n".join(body_parts)
        lines.append(f"{header}\n{body}")

    return CITATION_INSTRUCTION + "\n\n" + "\n\n".join(lines)
