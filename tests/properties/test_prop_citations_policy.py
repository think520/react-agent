"""Property-based tests for citations, code masking, evidence policies, and turn policy.

Covers historical fix cluster: 2454ea5, 280499a, 17d8513, 08cd2bb, b4e8b87.
"""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from rag.citations import _mask_code, cite_label, cited_labels, format_search_results
from service.evidence_policy import (
    CitationPolicy,
    CombinedResponsePolicy,
    ConceptMapPolicy,
    InlineQuestionPolicy,
    LocalEvidencePolicy,
)
from service.turn_policy import (
    _BYPASS_PHRASES,
    paused_turn_evidence,
    requires_local_evidence,
    wants_concept_map_seed,
    wants_kb_seed,
)

_HEX6 = st.text(alphabet="0123456789abcdef", min_size=6, max_size=6)
_MD_ATOMS = st.sampled_from(["`", "``", "```", "~~~", "\n", " ", "x", "中文", "[Sdeadbe]", "(http://a)"])


@settings(max_examples=80, deadline=None)
@given(text=st.lists(_MD_ATOMS, min_size=0, max_size=40).map("".join))
def test_mask_code_always_preserves_exact_length(text: str):
    masked = _mask_code(text)
    assert len(masked) == len(text)


@settings(max_examples=60, deadline=None)
@given(
    hex_id=_HEX6,
    inner=st.text(alphabet="abc`~ \t", min_size=1, max_size=12),
    ticks=st.integers(min_value=1, max_value=4),
)
def test_prose_citation_after_balanced_inline_code_is_always_detected(
    hex_id: str, inner: str, ticks: int
):
    # Pick a backtick fence length strictly larger than any run inside inner
    delim = "`" * (ticks + 4)
    label = f"S{hex_id}"
    # Ensure inner doesn't contain delim
    safe_inner = inner.replace(delim, "x")
    prose = f"前文 {delim} {safe_inner} {delim} 结论 [{label}] 结束 `tail`"
    assert label in cited_labels(prose)


@settings(max_examples=50, deadline=None)
@given(
    hits=st.lists(
        st.fixed_dictionaries(
            {
                "chunk_id": st.one_of(st.none(), st.just(""), st.text(min_size=1, max_size=16)),
                "source": st.one_of(st.none(), st.just(""), st.text(min_size=1, max_size=16)),
                "text": st.one_of(st.none(), st.text(max_size=40)),
                "score": st.one_of(st.none(), st.floats(min_value=0.0, max_value=10.0, allow_nan=False)),
                "metadata": st.one_of(st.none(), st.just({}), st.just({"heading_text": "H1", "page_start": 1})),
            }
        ),
        min_size=1,
        max_size=6,
    )
)
def test_format_search_results_and_citation_policy_round_trip(hits: list[dict]):
    formatted = format_search_results(hits)
    emitted = cited_labels(formatted)
    policy = CitationPolicy()
    tool_history = [{"name": "rag_search", "ok": True, "data": {"results": hits}}]
    answer = " ".join(f"[{lbl}]" for lbl in emitted)
    assert policy.unknown_labels(tool_history, answer) == []


@settings(max_examples=40, deadline=None)
@given(
    bypass=st.sampled_from(_BYPASS_PHRASES),
    question=st.text(min_size=1, max_size=40),
    has_scope=st.booleans(),
)
def test_bypass_phrases_disable_local_evidence_and_both_seeds(
    bypass: str, question: str, has_scope: bool
):
    msg = f"{bypass}，{question}？什么是原理"
    assert requires_local_evidence(msg, has_document_scope=has_scope) is False
    assert wants_kb_seed(msg, has_document_scope=has_scope) is False
    assert wants_concept_map_seed(msg) is False


@settings(max_examples=30, deadline=None)
@given(
    letter=st.sampled_from(["A", "B", "C", "D"]),
    body1=st.text(alphabet="中文abc", min_size=1, max_size=10),
    body2=st.text(alphabet="中文xyz", min_size=1, max_size=10),
)
def test_inline_question_normalizes_case_and_fullwidth_option_labels(
    letter: str, body1: str, body2: str
):
    fullwidth = chr(ord(letter) + 0xFEE0)
    text = f"{letter}. {body1}\n{letter.lower()}. {body2}\n{fullwidth}. {body1}"
    assert InlineQuestionPolicy.looks_like_inline_question(text, strict=False) is False


def test_policies_handle_null_data_and_per_policy_retry_budgets():
    null_history = [
        {"name": "rag_search", "ok": True, "data": None},
        {"name": "concept_map_query", "ok": True, "data": None},
    ]
    assert LocalEvidencePolicy().is_satisfied(null_history) is False
    assert LocalEvidencePolicy._has_no_hit(null_history) is False
    assert ConceptMapPolicy("neighbors")._is_satisfied(null_history) is False

    # Per-policy budget: policy 1 exhausting its 1 retry does NOT burn policy 2's retry
    combined = CombinedResponsePolicy(LocalEvidencePolicy(), CitationPolicy())
    d0 = combined.validate([], "无证据回答 [Sdeadbe]", 0)
    assert not d0.allow and d0.correction_prompt
    # On retry 1, LocalEvidencePolicy has used its own budget (1) -> falls back instead of burning CitationPolicy's retry
    d1 = combined.validate([], "仍无证据 [Sdeadbe]", 1)
    assert not d1.allow and d1.fallback_content

    # When LocalEvidencePolicy succeeds on retry 1, CitationPolicy STILL gets its own retry
    combined2 = CombinedResponsePolicy(LocalEvidencePolicy(), CitationPolicy())
    assert combined2.validate([], "先缺检索", 0).correction_prompt
    rag_ok = [{"name": "rag_search", "ok": True, "data": {"results": [{"chunk_id": "c1", "text": "t"}]}}]
    d_cite = combined2.validate(rag_ok, "伪造 [Sdeadbe]", 1)
    assert not d_cite.allow and d_cite.correction_prompt and "[Sdeadbe]" in d_cite.correction_prompt


@settings(max_examples=30, deadline=None)
@given(hex_id=_HEX6)
def test_paused_turn_evidence_excludes_concept_map_labels(hex_id: str):
    fake_label = f"S{hex_id}"
    real_label = cite_label("chunk-real-1")
    messages = [
        {"role": "user", "content": "问题"},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "call_map", "name": "concept_map_query"},
                {"id": "call_rag", "name": "rag_search"},
            ],
        },
        {"role": "tool", "tool_call_id": "call_map", "content": f"图谱摘要 [{fake_label}]"},
        {"role": "tool", "tool_call_id": "call_rag", "content": f"[{real_label}] 原文片段"},
    ]
    evidence = paused_turn_evidence(messages)
    assert real_label in evidence
    if fake_label != real_label:
        assert fake_label not in evidence
