"""Capability-aware lexical evidence gating for FTS5-only retrieval.

When semantic vector retrieval is unavailable (``fts_only`` mode), SQLite FTS5
uses an ``OR`` expansion over whitespace tokens and CJK 2-grams to maximize
recall. On out-of-domain queries, that expansion can still return chunks that
only share generic stopwords or boilerplate phrases (e.g. "根据我的资料"
matching "资料"). This module separates genuine lexical evidence (``found``)
from incidental weak lexical overlap (``weak_hit``) without sacrificing raw
FTS5 recall for search/evaluation callers.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Sequence

_CJK_RUN_RE = re.compile(r"[\u3400-\u9fff]{2,}")

#: Conversational meta-prefixes that name "my materials" rather than the topic.
_LEAD_IN_RE = re.compile(
    r"^(?:请(?:问|帮我)?|帮我)?(?:根据|基于|结合|查阅|按照)"
    r"(?:我(?:的)?|本地|当前|这份|课程)?(?:学习)?(?:资料|笔记|文档|材料)[库里中内上]?[，,、：:\s]*"
)

_ASCII_TERM_RE = re.compile(r"[a-z][a-z0-9_+#.-]{1,}")

_ASCII_STOP = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "what", "why", "how",
    "are", "was", "were", "have", "has", "can", "will", "not", "but", "into",
    "about", "which", "when", "where", "does", "use", "using", "used", "based",
    "explain", "describe", "compare", "define", "difference", "between",
    "according", "document", "documents", "material", "materials", "notes",
})

_CJK_STOP = frozenset({
    "根据", "我的", "资料", "课程", "文档", "笔记", "本地", "材料", "请问", "帮我",
    "什么", "为什", "如何", "怎么", "怎样", "分别", "主要", "哪些", "哪几",
    "以及", "可以", "能够", "是否", "意思", "时候", "条件", "方法", "方式",
    "原因", "作用", "原理", "机制", "特点", "区别", "比较", "对比", "说明", "解释",
    "介绍", "分析", "问题", "场景", "情况", "过程", "需要", "应该", "一般", "通常",
    "常见", "默认", "具体", "以下", "下列", "关于", "对于", "通过", "利用", "实现",
    "采用", "使用", "进行", "产生", "导致", "出现", "发生", "遇到", "处理", "解决",
    "优化", "提高", "减少", "增加", "影响", "关系", "联系", "结合", "综合", "梳理",
    "列举", "各自", "不同", "相同", "共同", "一样", "之间", "两者", "两个", "两种",
    "三个", "三种", "四个", "四种", "几个", "多少", "如果", "那么", "就是", "还是",
    "或者", "并且", "而且", "因为", "所以", "但是", "虽然", "直接", "无法", "不能",
    "不会", "没有", "存在", "包括", "包含", "属于", "称为", "叫做", "阶段", "步骤",
    "部分", "方面", "内容", "信息", "结果", "效果", "性能", "开销",
})

_STOP_CHARS = frozenset("的了是在和与为有不也就都而及对中上里把被让给向从到以于")


def _cjk_bigrams(text: str) -> list[str]:
    grams: list[str] = []
    for run in _CJK_RUN_RE.findall(text):
        grams.extend(run[i : i + 2] for i in range(len(run) - 1))
    return grams


def strip_retrieval_lead_in(query: str) -> str:
    """Strip leading boilerplate like '根据我的资料，' when substantive text remains."""
    raw = str(query or "")
    normalized = unicodedata.normalize("NFKC", raw).strip()
    stripped = normalized
    while True:
        candidate = _LEAD_IN_RE.sub("", stripped).strip()
        if candidate == stripped:
            break
        stripped = candidate
    return stripped if len(stripped) >= 2 else normalized


def _hit_text_and_score(hit: Any) -> tuple[str, float]:
    if isinstance(hit, dict):
        metadata = hit.get("metadata") or {}
        heading = hit.get("heading_text") or hit.get("heading") or metadata.get("heading_text") or ""
        title = hit.get("title") or metadata.get("title") or ""
        body = hit.get("text") or ""
        raw_score = hit.get("score")
        if raw_score is None:
            raw_score = hit.get("similarity")
        debug = hit.get("debug") or {}
        bm25 = debug.get("bm25_score")
        score = abs(float(bm25)) if bm25 is not None else float(raw_score or 0.0)
        return f"{title} {heading} {body}", score
    heading = getattr(hit, "heading_text", "") or ""
    body = getattr(hit, "text", "") or ""
    debug = getattr(hit, "debug", None) or {}
    bm25 = debug.get("bm25_score")
    score = abs(float(bm25)) if bm25 is not None else float(getattr(hit, "score", 0.0) or 0.0)
    return f"{heading} {body}", score


def assess_fts_evidence_strength(query: str, hits: Sequence[Any]) -> tuple[str, str]:
    """Classify FTS5-only hits into ('no_hit' | 'weak_hit' | 'found', reason).

    This check is domain-agnostic and only meant for ``fts_only`` mode where
    lexical overlap is the sole retrieval signal. Short queries (<= 2 substantive
    terms) are always accepted as ``found`` to protect brief keyword lookups.
    """
    if not hits:
        return "no_hit", "empty"

    cleaned = strip_retrieval_lead_in(query).casefold()
    ascii_terms = list(
        dict.fromkeys(
            term.rstrip(".,;:?!")
            for term in _ASCII_TERM_RE.findall(cleaned)
            if term.rstrip(".,;:?!") not in _ASCII_STOP
            and len(term.rstrip(".,;:?!")) >= 2
        )
    )
    raw_cjk = list(dict.fromkeys(_cjk_bigrams(cleaned)))
    content_cjk = [
        gram
        for gram in raw_cjk
        if gram not in _CJK_STOP and not any(ch in _STOP_CHARS for ch in gram)
    ]

    if len(ascii_terms) + len(content_cjk) <= 2:
        return "found", "short_query"

    sampled = [_hit_text_and_score(hit) for hit in hits[:5]]
    hit_texts = [unicodedata.normalize("NFKC", text).casefold() for text, _ in sampled]
    top_score = max((score for _, score in sampled), default=0.0)
    all_text = "\n".join(hit_texts)

    matched_ascii = [term for term in ascii_terms if term in all_text]
    per_hit_cjk = [
        sum(1 for gram in content_cjk if gram in set(_cjk_bigrams(text)))
        for text in hit_texts
    ]
    best_hit_cjk = max(per_hit_cjk, default=0)
    all_grams = set(_cjk_bigrams(all_text))
    total_cjk = sum(1 for gram in content_cjk if gram in all_grams)

    if ascii_terms:
        ascii_cov = len(matched_ascii) / len(ascii_terms)
        if not matched_ascii:
            # Only rescue an ASCII-miss query via strong CJK overlap when few ASCII
            # technical terms are missing; 0/2+ ASCII misses indicate an out-of-domain topic.
            if len(ascii_terms) <= 1 and (best_hit_cjk >= 3 or (total_cjk >= 4 and len(content_cjk) >= 4)):
                return "found", f"cjk_rescue(best={best_hit_cjk},tot={total_cjk})"
            return (
                "weak_hit",
                f"ascii_miss(0/{len(ascii_terms)},best_cjk={best_hit_cjk})",
            )
        if len(ascii_terms) >= 3 and ascii_cov <= 0.25 and best_hit_cjk <= 2:
            return (
                "weak_hit",
                f"ascii_sparse({len(matched_ascii)}/{len(ascii_terms)},best_cjk={best_hit_cjk})",
            )
        if (
            len(ascii_terms) >= 2
            and len(matched_ascii) == 1
            and len(content_cjk) >= 3
            and best_hit_cjk == 0
        ):
            return (
                "weak_hit",
                f"ascii_noisy(1/{len(ascii_terms)},best_cjk=0)",
            )
        return "found", f"ascii_ok({len(matched_ascii)}/{len(ascii_terms)},best_cjk={best_hit_cjk})"

    if len(content_cjk) >= 4 and best_hit_cjk < 2 and total_cjk < 2:
        return (
            "weak_hit",
            f"cjk_sparse(best={best_hit_cjk},tot={total_cjk}/{len(content_cjk)})",
        )
    if (
        len(content_cjk) >= 8
        and (best_hit_cjk / len(content_cjk)) < 0.25
        and total_cjk < 3
        and top_score < 6.0
    ):
        return (
            "weak_hit",
            f"cjk_noisy(best={best_hit_cjk},tot={total_cjk}/{len(content_cjk)})",
        )
    return "found", f"cjk_ok(best={best_hit_cjk},tot={total_cjk}/{len(content_cjk)})"
