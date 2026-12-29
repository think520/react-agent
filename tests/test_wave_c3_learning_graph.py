"""Regression tests for Wave C3 Author 2 (`c3-learning-graph`).

Covers:
1. SM-2 same-day cooldown lock, LearningPlan.deadline compression, mark_manual needs_review=now
2. Mastery weighted-window/v2 (version bump, overdue decay, cross-session threshold, D9 normalization)
3. D1 learning/path.py {today} injection & course scoping, learning/workflow.py normalized match & task_index
4. Exam study-guide Markdown export (`GET /api/learning/study-guide/export`)
5. ConceptExtractor per-section quotas & filter-before-relations
6. ConceptService cross-document prerequisite candidate suggestions (never bypass review)
7. PersonalKnowledgeStore FTS BM25 rank ASC ordering & confirmed-item deduplication
8. LibraryService stops creating retired `wiki/` & `WIKI_SCHEMA.md` while keeping preview_migration detection
9. Skill `short_description` frontmatter parsing and `/api/settings` exposure
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from core.skills import load_skills_from_dir
from graph.extractor import ConceptExtractor
from learning.contract import mastery_state
from providers.types import LLMResponse
from tests.llm_fake import ScriptedProvider
from learning.engine import (
    MASTERY_ALGORITHM_VERSION,
    concept_match_key,
    derived_status,
    normalize_concept_name,
    weighted_mastery,
)
from learning.path import LearningPathGenerator, PATH_GENERATION_PROMPT
from learning.progress import ProgressTracker
from learning.scheduler import ReviewScheduler
from learning.schema import LearningPlan, Mastery
from learning.store import LearningStore
from learning.workflow import PlanWorkflowTracker
from memory.personal_store import PersonalKnowledgeStore
from service.concept_service import ConceptService
from service.learning_service import LearningService
from service.library_service import LibraryService


# --- 1. SM-2 Scheduler ---


def test_sm2_same_day_correct_answers_do_not_compound_interval(tmp_path):
    store = LearningStore(str(tmp_path))
    scheduler = ReviewScheduler(store)
    base = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)

    first = scheduler.record_review("Dijkstra", True, evidence_key="q:1", now=base)
    assert first.interval_days == 1
    assert first.consecutive_correct == 1

    # 5 more correct answers within the same calendar day must NOT compound!
    for i in range(2, 7):
        m = scheduler.record_review(
            "Dijkstra",
            True,
            evidence_key=f"q:{i}",
            now=base + timedelta(minutes=i * 5),
        )
        assert m.interval_days == 1
        assert m.consecutive_correct == 1
        assert m.ease_factor == first.ease_factor
        assert m.next_review == first.next_review


def test_sm2_caps_interval_by_active_plan_deadline(tmp_path):
    store = LearningStore(str(tmp_path))
    now = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    deadline = (now + timedelta(days=3)).date().isoformat()
    store.save_plan(LearningPlan(title="考前冲刺", deadline=deadline, status="active"))

    scheduler = ReviewScheduler(store)
    # Day 1 -> interval 1, Day 2 -> normally 6, must be capped at 2 remaining days!
    scheduler.record_review("动态规划", True, evidence_key="q:1", now=now)
    m = scheduler.record_review("动态规划", True, evidence_key="q:2", now=now + timedelta(days=1))

    assert m.interval_days == 2
    due_date = datetime.fromisoformat(m.next_review).date()
    assert due_date <= datetime.fromisoformat(deadline).date()


def test_sm2_mark_manual_needs_review_enters_today_queue(tmp_path):
    store = LearningStore(str(tmp_path))
    scheduler = ReviewScheduler(store)

    m = scheduler.mark_manual("红黑树", "needs_review")
    assert m.interval_days == 0
    due = scheduler.get_due_concepts()
    assert any(item.concept == "红黑树" for item in due)


# --- 2. Mastery weighted-window/v2 ---


def test_mastery_algorithm_version_bumped_to_v2():
    assert MASTERY_ALGORITHM_VERSION == "weighted-window/v2"


def test_mastery_v2_overdue_decay_and_demotion():
    now = datetime(2026, 12, 29, 0, 0, tzinfo=timezone.utc)
    day1 = (now - timedelta(days=40)).isoformat()
    day2 = (now - timedelta(days=39)).isoformat()
    day3 = (now - timedelta(days=38)).isoformat()
    attempts = [
        {"is_correct": 1, "verdict": "correct", "created_at": day3},
        {"is_correct": 1, "verdict": "correct", "created_at": day2},
        {"is_correct": 1, "verdict": "correct", "created_at": day1},
    ]
    fresh_due = (now + timedelta(days=2)).isoformat()
    very_overdue_due = (now - timedelta(days=31)).isoformat()

    assert weighted_mastery(attempts, next_review=fresh_due, now=now) == 1.0
    decayed = weighted_mastery(attempts, next_review=very_overdue_due, now=now)
    assert 0.35 <= decayed < 0.6
    assert derived_status(attempts, next_review=fresh_due, now=now) == "mastered"
    assert derived_status(attempts, next_review=very_overdue_due, now=now) == "needs_review"


def test_mastery_v2_same_day_burst_cannot_reach_mastered():
    day = "2026-12-10T10:00:00+00:00"
    day_later = "2026-12-10T10:05:00+00:00"
    same_day = [
        {"is_correct": 1, "verdict": "correct", "created_at": day_later},
        {"is_correct": 1, "verdict": "correct", "created_at": day},
    ]
    cross_day = [
        {"is_correct": 1, "verdict": "correct", "created_at": "2026-12-11T10:00:00+00:00"},
        {"is_correct": 1, "verdict": "correct", "created_at": day},
    ]
    assert derived_status(same_day) == "learning"
    assert derived_status(cross_day) == "mastered"


def test_mastery_v2_d9_normalization_lookup(tmp_path):
    assert normalize_concept_name("  Dijkstra　Algorithm  ") == "Dijkstra Algorithm"
    assert concept_match_key("  Dijkstra， ") == concept_match_key("dijkstra")
    assert concept_match_key("C++") != concept_match_key("C")

    store = LearningStore(str(tmp_path))
    store.record_mastery_attempt("Dijkstra", True, "correct", created_at="2026-12-01T09:00:00+00:00")
    store.record_mastery_attempt("Dijkstra", True, "correct", created_at="2026-12-02T09:00:00+00:00")

    state = mastery_state(store, "  dijkstra。 ")
    assert state.status == "mastered"
    assert state.evidence == 2


# --- 3. D1 Plan Backend ---


def test_path_prompt_uses_today_placeholder_not_hardcoded_date():
    assert "{today}" in PATH_GENERATION_PROMPT
    assert "2026-05-20" not in PATH_GENERATION_PROMPT


def test_path_filters_mastery_by_course_scope(tmp_path):
    store = LearningStore(str(tmp_path))
    store.record_mastery_attempt("OS-Deadlock", False, "incorrect")
    store.record_mastery_attempt("Algo-Dijkstra", False, "incorrect")
    gen = LearningPathGenerator(store, ProgressTracker(store, ReviewScheduler(store)), llm_provider=None)

    summary = gen._get_mastery_summary(course="OS", course_concept_keys={"os-deadlock"})
    assert "OS-Deadlock" in summary
    assert "Algo-Dijkstra" not in summary


def test_workflow_normalized_topic_match_and_task_index(tmp_path):
    store = LearningStore(str(tmp_path))
    store.record_mastery_attempt("Dijkstra", True, "correct", created_at="2026-12-01T09:00:00+00:00")
    store.record_mastery_attempt("Dijkstra", True, "correct", created_at="2026-12-02T09:00:00+00:00")
    plan_id = store.save_plan(LearningPlan(
        title="图论计划",
        steps=[{"day": 1, "topics": ["  dijkstra。 "], "tasks": ["看讲义", "做练习"]}],
    ))
    store.mark_task_done(plan_id, 1, 0, source="manual")

    tracker = PlanWorkflowTracker(store)
    assert tracker._is_topic_mastered("  dijkstra。 ") is True
    today = tracker.get_today_tasks(str(tmp_path))
    tasks = today["plans"][0]["steps"][0]["tasks"]
    assert tasks == [{"task_index": 1, "text": "做练习"}]


# --- 4. Study-Guide Markdown Export ---


def test_export_study_guide_markdown_contains_all_sections(tmp_path):
    store = LearningStore(str(tmp_path))
    now = datetime.now(timezone.utc)
    store.upsert_mastery(Mastery(
        concept="Dijkstra",
        status="learning",
        score=0.5,
        next_review=(now - timedelta(hours=2)).isoformat(),
    ))
    store.record_mastery_attempt("Dijkstra", False, "incorrect", created_at=now.isoformat())
    store.save_plan(LearningPlan(
        title="算法期末冲刺",
        deadline=(now + timedelta(days=5)).date().isoformat(),
        steps=[{"day": 1, "topics": ["Dijkstra"], "tasks": ["复习松弛操作"]}],
    ))
    csvc = ConceptService(str(tmp_path))
    c_pre = csvc.upsert_concept(name="优先队列", level="core")["concept"]
    c_tgt = csvc.upsert_concept(name="Dijkstra", level="core")["concept"]
    csvc.add_relationship(from_id=c_pre["concept_id"], to_id=c_tgt["concept_id"], rel_type="前置知识")

    svc = LearningService(str(tmp_path))
    result = svc.export_study_guide()
    assert result["ok"] is True
    md = result["content"]
    assert "# 考前复习手册" in md
    assert "算法期末冲刺" in md
    assert "复习松弛操作" in md
    assert "Dijkstra" in md
    assert "优先队列" in md


# --- 5. ConceptExtractor quotas & filter-before-relations ---


def test_concept_extractor_applies_section_quotas_before_relation_calls():
    relation_prompts: list[str] = []
    concept_idx = 0

    def handler(messages, tools):
        del tools
        nonlocal concept_idx
        prompt = messages[0]["content"]
        if "只扫描当前章节" in prompt:
            concept_idx += 1
            idx = concept_idx
            # 5 sections, each emitting 4 core concepts -> 20 total before quota of 12
            return LLMResponse(content=json.dumps({
                "core_concepts": [
                    {
                        "name": f"Sec{idx}Concept{j}",
                        "definition": f"def {idx}-{j}",
                        "excerpt": f"excerpt {idx}-{j}",
                        "confidence": "high" if j == 1 else "low",
                    }
                    for j in range(1, 5)
                ],
                "detail_concepts": [],
                "tags": [],
            }, ensure_ascii=False))
        if "只判断下面这些已识别概念之间" in prompt:
            relation_prompts.append(prompt)
            return LLMResponse(content='{"relationships": []}')
        return LLMResponse(content='{"relationships": []}')

    provider = ScriptedProvider([handler] * 20)
    sections = [{"title": f"第 {i} 节", "text": f"content {i}"} for i in range(1, 6)]
    res = ConceptExtractor(provider).extract(
        document_id="doc-1",
        document_title="测试讲义",
        document_path="test.md",
        content="",
        sections=sections,
    )
    core_names = {c["name"] for c in res["core_concepts"]}
    # Fair round-robin quota: EVERY section (including section 5!) must be represented
    assert len(core_names) == 12
    assert "Sec5Concept1" in core_names
    # Dropped low-confidence concepts must NOT be sent into relation extraction calls
    for rel_prompt in relation_prompts:
        assert "Sec1Concept4" not in rel_prompt
        assert "Sec5Concept4" not in rel_prompt


# --- 6. Cross-document prerequisite candidate suggestions ---


def test_concept_service_cross_document_prereq_candidates_do_not_bypass_review(tmp_path):
    svc = ConceptService(str(tmp_path))
    c1 = svc._store.add_candidate(
        name="优先队列",
        level="core",
        definition="支持快速取出最小元素的数据结构。",
        source_doc_id="doc-heap",
    )
    svc.confirm_candidate(c1["candidate_id"])
    c2 = svc._store.add_candidate(
        name="Dijkstra算法",
        level="core",
        definition="使用优先队列优化的单源最短路算法。",
        source_doc_id="doc-graph",
    )
    svc.confirm_candidate(c2["candidate_id"])

    before_rels = svc._store.list_relationships()
    result = svc.suggest_cross_document_prerequisites()
    after_rels = svc._store.list_relationships()

    assert result["ok"] is True
    assert result["requires_review"] is True
    assert result["count"] == 1
    suggestion = result["suggestions"][0]
    assert suggestion["from_name"] == "优先队列"
    assert suggestion["to_name"] == "Dijkstra算法"
    assert suggestion["status"] == "candidate"
    assert suggestion["requires_review"] is True
    # Confirmed graph must remain completely untouched!
    assert after_rels == before_rels == []


# --- 7. PersonalKnowledgeStore FTS rank ASC & confirmed deduplication ---


def test_personal_knowledge_fts_dedupes_confirmed_items(tmp_path):
    store = PersonalKnowledgeStore(str(tmp_path / "lib"), home=str(tmp_path / "home"))
    store.create_item(
        scope="library",
        kind="course_insight",
        title="Dijkstra 适用条件",
        content="边权必须非负，否则贪心松弛不成立。",
    )
    # Exact duplicate against confirmed personal_knowledge must be dropped
    dup = store.add_candidate(
        scope="library",
        kind="course_insight",
        operation="create",
        title="Dijkstra 适用条件",
        content="边权必须非负，否则贪心松弛不成立。",
        confidence=0.9,
        reason="dup",
    )
    assert dup is None

    # Distinct content should still be accepted
    fresh = store.add_candidate(
        scope="library",
        kind="course_insight",
        operation="create",
        title="Bellman-Ford 适用条件",
        content="可以处理负权边并检测负权环。",
        confidence=0.8,
        reason="new",
    )
    assert fresh is not None


def test_personal_knowledge_fts_orders_by_bm25_rank():
    from pathlib import Path

    source = Path("memory/personal_store.py").read_text(encoding="utf-8")
    assert "personal_knowledge_fts.rank ASC" in source


# --- 8. Retired wiki/ cleanup ---


def test_library_initialize_does_not_create_wiki_but_preview_detects_legacy(tmp_path):
    svc = LibraryService(str(tmp_path / "home"))
    fresh = tmp_path / "fresh"
    svc.initialize(str(fresh), name="Fresh")
    assert not (fresh / "wiki").exists()
    assert not (fresh / "WIKI_SCHEMA.md").exists()

    legacy = tmp_path / "legacy"
    (legacy / "wiki" / "concepts").mkdir(parents=True)
    (legacy / "wiki" / "concepts" / "Old.md").write_text("# Old", encoding="utf-8")
    preview = svc.preview_migration(str(legacy))
    assert preview["wiki_pages"] == 1


# --- 9. Skill short_description ---


def test_all_builtin_skills_have_concise_short_description():
    skills = load_skills_from_dir("skills")
    assert len(skills) >= 5
    for skill in skills:
        assert skill.short_description, f"{skill.name} missing short_description"
        assert len(skill.short_description) <= 30, f"{skill.name} short_description too long: {skill.short_description}"
