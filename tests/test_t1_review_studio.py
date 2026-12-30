"""Tests for scripts/t1_review_studio.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.eval_quiz_quality import score_human_review  # noqa: E402
from scripts.t1_review_studio import (  # noqa: E402
    atomic_write_jsonl,
    compute_sus_score,
    create_app,
    load_jsonl,
)


def _seed_eval_root(tmp_path: Path) -> Path:
    t1 = tmp_path / "t1"
    t1.mkdir(parents=True, exist_ok=True)

    # Baseline quiz review (to verify fallback + non-destructive save to t1/)
    atomic_write_jsonl(
        tmp_path / "quiz_review.jsonl",
        [
            {
                "topic_id": "qt-01",
                "topic": "Dijkstra",
                "question_id": 1,
                "type": "single_choice",
                "difficulty": "medium",
                "question": "Why non-negative weights?",
                "options": ["A. No cycles", "B. Monotonicity"],
                "answer": "B",
                "explanation": "Greedy property.",
                "concepts": ["Dijkstra"],
                "source": "dijkstra.md",
                "schema_valid": True,
                "source_bound": True,
                "source_excerpts": [{"source": "dijkstra.md", "excerpt": "Non-negative weights required."}],
                "review_status": "pending",
                "stem_clear": None,
                "answer_valid": None,
                "distractors_plausible": None,
                "source_faithful": None,
                "explanation_clear": None,
                "error_type": "",
                "reviewer_note": "",
            },
            {
                "topic_id": "qt-02",
                "topic": "DP",
                "question_id": 2,
                "type": "single_choice",
                "difficulty": "easy",
                "question": "What is 0-1 knapsack loop order?",
                "options": ["A. Reverse", "B. Forward"],
                "answer": "A",
                "explanation": "Prevent reuse.",
                "concepts": ["DP"],
                "source": "dp.md",
                "schema_valid": True,
                "source_bound": True,
                "source_excerpts": [],
                "review_status": "pending",
                "stem_clear": None,
                "answer_valid": None,
                "distractors_plausible": None,
                "source_faithful": None,
                "explanation_clear": None,
                "error_type": "",
                "reviewer_note": "",
            },
        ],
    )

    # Exp 3 citation audit items (4 items for exact TP/FP/TN/FN)
    atomic_write_jsonl(
        t1 / "exp3_citation_human_audit.jsonl",
        [
            {
                "id": "cit-1",
                "source_exp": "exp2",
                "case_id": "e2e-01",
                "variant": "guarded",
                "query": "Q1",
                "claim_text": "Claim 1 [S111111]",
                "cite_label": "S111111",
                "source_title": "doc1.md",
                "source_excerpt": "Excerpt 1",
                "auto_flagged": True,
                "auto_reason": "unsupported",
                "human_label": None,
                "human_note": "",
            },
            {
                "id": "cit-2",
                "source_exp": "exp2",
                "case_id": "e2e-02",
                "variant": "guarded",
                "query": "Q2",
                "claim_text": "Claim 2 [S222222]",
                "cite_label": "S222222",
                "source_title": "doc2.md",
                "source_excerpt": "Excerpt 2",
                "auto_flagged": True,
                "auto_reason": "unsupported",
                "human_label": None,
                "human_note": "",
            },
            {
                "id": "cit-3",
                "source_exp": "exp2",
                "case_id": "e2e-03",
                "variant": "baseline",
                "query": "Q3",
                "claim_text": "Claim 3 [S333333]",
                "cite_label": "S333333",
                "source_title": "doc3.md",
                "source_excerpt": "Excerpt 3",
                "auto_flagged": False,
                "auto_reason": "",
                "human_label": None,
                "human_note": "",
            },
            {
                "id": "cit-4",
                "source_exp": "exp2",
                "case_id": "e2e-04",
                "variant": "baseline",
                "query": "Q4",
                "claim_text": "Claim 4 [S444444]",
                "cite_label": "S444444",
                "source_title": "doc4.md",
                "source_excerpt": "Excerpt 4",
                "auto_flagged": False,
                "auto_reason": "",
                "human_label": None,
                "human_note": "",
            },
        ],
    )

    # Baseline E2E results
    atomic_write_jsonl(
        tmp_path / "e2e_rag_results.jsonl",
        [
            {
                "id": "e2e-01",
                "group": "degraded_fts_only",
                "variant": "guarded",
                "query": "Q1",
                "answer_text": "A1",
                "termination_reason": "final_answer",
                "elapsed_s": 2.1,
                "retrieval_modes": ["fts_only"],
                "cited_labels": ["S111111"],
                "fabricated_citation": False,
                "has_no_hit_disclosure": True,
            },
            {
                "id": "e2e-02",
                "group": "unanswerable",
                "variant": "baseline",
                "query": "Q2",
                "answer_text": "A2",
                "termination_reason": "final_answer",
                "elapsed_s": 3.0,
                "retrieval_modes": [],
                "cited_labels": [],
                "fabricated_citation": False,
                "has_no_hit_disclosure": False,
            },
        ],
    )

    # One auto summary file
    (t1 / "exp1_summary.json").write_text(json.dumps({"recall_at_5": 0.91}), encoding="utf-8")
    return tmp_path


def test_html_renders_both_modes(tmp_path: Path):
    client = TestClient(create_app(eval_root=_seed_eval_root(tmp_path)))

    res = client.get("/")
    assert res.status_code == 200
    assert "researcher-mode" in res.text
    assert "W1 出题审阅台" in res.text

    res_p = client.get("/?mode=participant")
    assert res_p.status_code == 200
    assert "participant-mode" in res_p.text


def test_quiz_review_fallback_save_and_compatibility(tmp_path: Path):
    root = _seed_eval_root(tmp_path)
    client = TestClient(create_app(eval_root=root))

    initial = client.get("/api/quiz").json()
    assert initial["source_tag"] == "baseline"
    assert initial["stats"]["total"] == 2
    assert initial["stats"]["reviewed"] == 0

    upd = client.post(
        "/api/quiz/0",
        json={
            "stem_clear": True,
            "answer_valid": True,
            "distractors_plausible": True,
            "source_faithful": True,
            "explanation_clear": True,
            "reviewer_signed": True,
            "reviewer_note": "looks good",
        },
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["source_tag"] == "t1"
    assert body["stats"]["reviewed"] == 1
    assert body["stats"]["usable_count"] == 1
    assert body["stats"]["usable_rate"] == 1.0
    assert body["stats"]["signed_count"] == 1

    # Verify compatibility with scripts/eval_quiz_quality.py score_human_review
    saved_rows = load_jsonl(root / "t1" / "exp5_quiz_review.jsonl")
    compat = score_human_review(saved_rows)
    assert compat["reviewed"] == 1
    assert compat["usable_count"] == 1
    assert compat["usable_rate"] == 1.0

    # Baseline file must remain untouched
    base_rows = load_jsonl(root / "quiz_review.jsonl")
    assert base_rows[0]["review_status"] == "pending"


def test_citation_confusion_matrix_and_metrics(tmp_path: Path):
    client = TestClient(create_app(eval_root=_seed_eval_root(tmp_path)))

    # TP: auto_flagged=True, human=unsupported
    client.post("/api/citations/cit-1", json={"human_label": "unsupported", "human_note": "overclaim"})
    # FP: auto_flagged=True, human=supported
    client.post("/api/citations/cit-2", json={"human_label": "supported", "human_note": "false alarm"})
    # TN: auto_flagged=False, human=supported
    client.post("/api/citations/cit-3", json={"human_label": "supported", "human_note": "ok"})
    # FN: auto_flagged=False, human=contradicted
    res = client.post("/api/citations/cit-4", json={"human_label": "contradicted", "human_note": "missed"})

    assert res.status_code == 200
    st = res.json()["stats"]
    assert st["labeled"] == 4
    assert st["confusion"] == {"tp": 1, "fp": 1, "tn": 1, "fn": 1}
    assert st["precision"] == 0.5
    assert st["recall"] == 0.5
    assert st["f1"] == 0.5
    assert st["fpr"] == 0.5


def test_e2e_audit_save_and_rates(tmp_path: Path):
    root = _seed_eval_root(tmp_path)
    client = TestClient(create_app(eval_root=root))

    r0 = client.post(
        "/api/e2e/0",
        json={"human_overreach": False, "human_degradation_disclosed": True, "human_note": "honest"},
    )
    assert r0.status_code == 200

    r1 = client.post(
        "/api/e2e/1",
        json={"human_overreach": True, "human_degradation_disclosed": False, "human_note": "hallucinated"},
    )
    assert r1.status_code == 200
    st = r1.json()["stats"]
    assert st["audited"] == 2
    assert st["overreach_rate"] == 0.5
    assert st["degradation_disclosure_rate"] == 0.5
    assert (root / "t1" / "exp2_human_audit.jsonl").is_file()


def test_sus_formula_brooke_1996():
    assert compute_sus_score([5, 1, 5, 1, 5, 1, 5, 1, 5, 1]) == 100.0
    assert compute_sus_score([1, 5, 1, 5, 1, 5, 1, 5, 1, 5]) == 0.0
    assert compute_sus_score([3] * 10) == 50.0


def test_exp6_balanced_assignment_and_export(tmp_path: Path):
    client = TestClient(create_app(eval_root=_seed_eval_root(tmp_path)))

    g1 = client.get("/api/exp6/assign-group").json()
    assert g1["group"] == "A_silent"

    p1 = client.post(
        "/api/exp6/submit",
        json={
            "participant_id": "P01",
            "group": "A_silent",
            "tasks": [{"id": "t1", "name": "检索", "completed": True, "duration_s": 40, "difficulty": 2}],
            "ab_scenarios": [
                {"id": "sc1", "spotted_degradation": False, "trust_score": 5, "choice": "fully_trusted"},
                {"id": "sc2", "spotted_degradation": True, "trust_score": 3, "choice": "risk_spotted"},
            ],
            "sus_answers": [5, 1, 5, 1, 5, 1, 5, 1, 5, 1],
            "open_feedback": "smooth",
        },
    )
    assert p1.status_code == 200
    assert p1.json()["record"]["sus_score"] == 100.0

    # Next assignment should balance to B_explicit
    g2 = client.get("/api/exp6/assign-group").json()
    assert g2["group"] == "B_explicit"

    p2 = client.post(
        "/api/exp6/submit",
        json={
            "participant_id": "P02",
            "group": "B_explicit",
            "tasks": [{"id": "t1", "name": "检索", "completed": True, "duration_s": 30, "difficulty": 1}],
            "ab_scenarios": [
                {"id": "sc1", "spotted_degradation": True, "trust_score": 2, "choice": "risk_spotted"},
                {"id": "sc2", "spotted_degradation": True, "trust_score": 2, "choice": "risk_spotted"},
            ],
            "sus_answers": [3] * 10,
            "open_feedback": "clear warnings",
        },
    )
    assert p2.status_code == 200
    assert p2.json()["record"]["sus_score"] == 50.0

    exp6 = client.get("/api/exp6").json()
    st = exp6["stats"]
    assert st["n"] == 2
    assert st["sus_mean"] == 75.0
    assert st["groups"]["A_silent"]["detection_rate"] == 0.5
    assert st["groups"]["B_explicit"]["detection_rate"] == 1.0

    # Export endpoints
    md = client.get("/api/export/markdown")
    assert md.status_code == 200
    assert "第五章 Wave T1 实验与人工审阅汇总" in md.text
    assert "75.00" in md.text
    assert "exp1_summary.json" in md.text

    csv_res = client.get("/api/export/csv")
    assert csv_res.status_code == 200
    assert "exp6_sus" in csv_res.text
    assert "exp3_citation" in csv_res.text

    # Delete P02
    dres = client.delete("/api/exp6/responses/P02")
    assert dres.status_code == 200
    assert dres.json()["stats"]["n"] == 1
