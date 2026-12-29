"""Tests for LearningService — service layer for learning plans, progress, and reviews."""

import os
import pytest

from learning.schema import LearningPlan, Mastery
from learning.store import LearningStore
from quiz.schema import Question, QuizAttempt
from quiz.store import QuizStore
from service.learning_service import LearningService


@pytest.fixture
def workspace(tmp_path):
    return str(tmp_path)


@pytest.fixture
def svc(workspace):
    return LearningService(workspace)


@pytest.fixture
def store(workspace):
    return LearningStore(workspace)


def _make_plan(store, topics_per_step=None):
    if topics_per_step is None:
        topics_per_step = [
            (1, ["进程调度", "死锁"], ["学习进程调度算法", "做 3 道练习题"]),
            (2, ["内存管理"], ["学习虚拟内存", "做 3 道练习题"]),
        ]
    steps = []
    for day, topics, tasks in topics_per_step:
        steps.append({"day": day, "topics": topics, "tasks": tasks, "materials": [], "review": []})
    plan = LearningPlan(title="测试计划", goal="掌握操作系统", steps=steps)
    plan.id = store.save_plan(plan)
    return plan


# --- get_progress ---

def test_get_progress_overview_empty(svc):
    result = svc.get_progress()
    assert result["ok"]
    assert result["total_concepts"] == 0


def test_get_progress_overview_with_data(store, svc):
    store.upsert_mastery(Mastery(concept="A", status="mastered", score=1.0))
    store.upsert_mastery(Mastery(concept="B", status="learning", score=0.5))

    result = svc.get_progress()
    assert result["ok"]
    assert result["total_concepts"] == 2
    assert 0 < result["average_mastery"] < 1


def test_get_progress_concept_found(store, svc):
    store.upsert_mastery(Mastery(concept="进程调度", status="mastered", score=0.9))

    result = svc.get_progress(concept="进程调度")
    assert result["ok"]
    assert result["concept"] == "进程调度"
    assert result["status"] == "mastered"
    # E6.2：没有逐次历史 → 状态与分数都回退到存量，并如实标注来源。
    assert result["status_source"] == "stored"
    assert result["mastery"] == 0.9
    assert result["mastery_source"] == "stored"


def test_get_progress_concept_not_found(svc):
    result = svc.get_progress(concept="不存在")
    assert not result["ok"]
    assert "未找到" in result["error"]
    assert result["code"] == "mastery_not_found"


# --- get_due_reviews ---

def test_get_due_reviews_empty(svc):
    result = svc.get_due_reviews()
    assert result["ok"]
    assert result["count"] == 0
    assert result["concepts"] == []


def test_get_due_reviews_with_due(store, svc):
    from datetime import datetime, timezone, timedelta
    m = Mastery(
        concept="A", status="learning", score=0.5,
        next_review=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    )
    store.upsert_mastery(m)

    result = svc.get_due_reviews()
    assert result["ok"]
    assert result["count"] == 1
    assert result["concepts"][0]["concept"] == "A"


def test_get_review_queue_aggregates_learning_and_quiz_data(store, svc, monkeypatch):
    from datetime import datetime, timezone, timedelta
    store.upsert_mastery(Mastery(
        concept="A",
        status="learning",
        score=0.5,
        next_review=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    ))
    monkeypatch.setattr(
        "service.quiz_service.QuizService.get_wrong_answer_book",
        lambda self, limit: {"ok": True, "entries": [{"question_id": 1}]},
    )
    monkeypatch.setattr(
        "service.quiz_service.QuizService.get_weakness_analysis",
        lambda self: {"ok": True, "analysis": [{"concept": "A"}]},
    )
    question_id = QuizStore(svc.workspace).add_question(
        Question(question="A 是什么？", answer="答案", concepts=["A"]),
    )

    result = svc.get_review_queue()
    assert result["due_concepts"][0]["concept"] == "A"
    assert result["due_concepts"][0]["question_ids"] == [question_id]
    assert result["wrong_answers"] == [{"question_id": 1}]
    # W1 E9：队列要带上"最近一次答错是哪次"（这里没有作答历史 → None）。
    # W1 E6：还要带上推导出来的掌握度，并说明来源（这里是存量分数 → stored）。
    weakness = result["weaknesses"][0]
    assert weakness["concept"] == "A"
    assert weakness["question_ids"] == [question_id]
    assert weakness["last_attempt_id"] is None
    assert weakness["mastery"] == 0.0
    assert weakness["evidence"] == 0
    assert weakness["mastery_source"] == "stored"
    # E6.2：队列不再向界面透传旧口径的 score，避免两个"分数"并存。
    assert "score" not in weakness
    assert result["due_concepts"][0]["last_attempt_id"] is None
    assert result["due_concepts"][0]["mastery_source"] == "stored"


def test_review_queue_reports_the_next_future_review(store, svc):
    from datetime import datetime, timezone, timedelta

    next_review = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    store.upsert_mastery(Mastery(
        concept="未来知识点",
        status="learning",
        score=0.5,
        next_review=next_review,
    ))

    result = svc.get_review_queue()

    assert result["next_review"]["concept"] == "未来知识点"
    assert result["next_review"]["next_review"] == next_review


def test_review_queue_wrong_answers_match_the_bank(store, svc):
    """E18/D5: "wrong" means the same thing in Review and in the question bank."""
    quiz_store = QuizStore(svc.workspace)
    qid = quiz_store.add_question(Question(
        question="贪心算法成立的条件？", answer="最优子结构", concepts=["贪心"],
    ))
    session = quiz_store.create_session([qid])
    quiz_store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=qid, user_answer="不知道",
        is_correct=False, verdict="incorrect",
    ))

    queue = svc.get_review_queue()
    assert [entry["question_id"] for entry in queue["wrong_answers"]] == [qid]
    assert [item["id"] for item in quiz_store.list_bank_questions(state="incorrect")] == [qid]

    # Recovering the question removes it from both views at once.
    quiz_store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=qid, user_answer="最优子结构",
        is_correct=True, verdict="correct",
    ))
    assert svc.get_review_queue()["wrong_answers"] == []
    assert quiz_store.list_bank_questions(state="incorrect") == []


def test_review_queue_ignores_partial_answers(store, svc):
    """E15/E18: a partial short answer is progress, not a wrong answer."""
    quiz_store = QuizStore(svc.workspace)
    qid = quiz_store.add_question(Question(question="解释 RRF", answer="倒数排名融合"))
    session = quiz_store.create_session([qid])
    quiz_store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=qid, user_answer="把排名倒数相加",
        is_correct=False, verdict="partial",
    ))

    assert svc.get_review_queue()["wrong_answers"] == []
    assert [item["state"] for item in quiz_store.list_bank_questions()] == ["partial"]


def test_review_queue_reports_the_whole_wrong_set(store, svc):
    """D5: Review must not silently truncate the wrong set at 20 rows."""
    quiz_store = QuizStore(svc.workspace)
    ids = [
        quiz_store.add_question(Question(question=f"Q{index}", answer="A", concepts=["c"]))
        for index in range(25)
    ]
    session = quiz_store.create_session(ids)
    for qid in ids:
        quiz_store.record_attempt(QuizAttempt(
            session_id=session.id, question_id=qid, user_answer="x",
            is_correct=False, verdict="incorrect",
        ))

    queue = svc.get_review_queue()
    assert queue["wrong_total"] == 25
    assert len(queue["wrong_answers"]) == 25
    # The number Review shows is the same number the bank filters to.
    assert quiz_store.count_bank_questions(state="incorrect") == 25
    assert len(quiz_store.list_bank_questions(state="incorrect", limit=100)) == 25


# --- mark_mastery ---

def test_mark_mastery(svc):
    result = svc.mark_mastery("新知识点", "mastered")
    assert result["ok"]
    assert result["concept"] == "新知识点"
    assert result["status"] == "mastered"
    assert result["status_source"] == "manual"
    assert result["mastery"] >= 0.8


def test_mark_mastery_learning(svc):
    result = svc.mark_mastery("另一个知识点", "learning")
    assert result["ok"]
    assert result["status"] == "learning"


def test_mark_mastery_invalid_status(svc):
    result = svc.mark_mastery("X", "invalid")
    assert not result["ok"]
    assert "Invalid status" in result["error"]


# --- list_plans ---

def test_list_plans_empty(svc):
    result = svc.list_plans()
    assert result["ok"]
    assert result["plans"] == []


def test_list_plans_with_data(store, svc):
    _make_plan(store)
    result = svc.list_plans()
    assert result["ok"]
    assert len(result["plans"]) == 1
    p = result["plans"][0]
    assert p["title"] == "测试计划"
    assert p["days"] == 2
    assert p["status"] == "active"


def test_list_plans_shows_completed(store, svc):
    plan = _make_plan(store)
    store.update_plan_status(plan.id, status="completed")
    result = svc.list_plans()
    assert result["plans"][0]["status"] == "completed"


# --- get_today_tasks ---

def test_get_today_tasks_empty(svc):
    result = svc.get_today_tasks()
    assert result["ok"]
    assert result["plans"] == []
    assert result["reviews"] == []


def test_get_today_tasks_shows_incomplete(store, svc):
    _make_plan(store)
    store.mark_task_done(1, 1, 0, source="manual")

    result = svc.get_today_tasks()
    assert result["ok"]
    assert len(result["plans"]) == 1
    # Step 1: 1 remaining, Step 2: 2 remaining
    assert len(result["plans"][0]["steps"]) == 2


def test_get_today_tasks_empty_when_all_done(store, svc):
    plan = _make_plan(store)
    store.mark_step_done(plan.id, 1, 2)
    store.mark_step_done(plan.id, 2, 2)

    result = svc.get_today_tasks()
    assert result["ok"]
    assert len(result["plans"]) == 0


# --- get_plan_progress ---

def test_get_plan_progress(store, svc):
    plan = _make_plan(store)
    store.mark_task_done(plan.id, 1, 0, source="manual")

    result = svc.get_plan_progress(plan.id)
    assert result["ok"]
    assert result["total_tasks"] == 4
    assert result["done_tasks"] == 1
    assert result["progress_pct"] == 25


def test_get_plan_progress_nonexistent(svc):
    result = svc.get_plan_progress(999)
    assert not result["ok"]
    assert "未找到" in result["error"]


# --- complete_task ---

def test_complete_task(store, svc):
    plan = _make_plan(store)
    result = svc.complete_task(plan.id, 1, 0)
    assert result["ok"]
    assert store.is_task_done(plan.id, 1, 0)


def test_complete_task_nonexistent_plan(svc):
    result = svc.complete_task(999, 1, 0)
    assert not result["ok"]
    assert "未找到" in result["error"]


def test_complete_task_invalid_day(store, svc):
    plan = _make_plan(store)
    result = svc.complete_task(plan.id, 99, 0)
    assert not result["ok"]
    assert "没有第 99 天" in result["error"]


def test_complete_task_invalid_index(store, svc):
    plan = _make_plan(store)
    result = svc.complete_task(plan.id, 1, 99)
    assert not result["ok"]
    assert "越界" in result["error"]


def test_complete_task_marks_plan_completed_on_last(store, svc):
    plan = _make_plan(store)
    store.mark_task_done(plan.id, 1, 0, source="manual")
    store.mark_task_done(plan.id, 1, 1, source="manual")
    store.mark_task_done(plan.id, 2, 0, source="manual")
    # Last task
    result = svc.complete_task(plan.id, 2, 1)
    assert result["ok"]
    assert store.get_plan(plan.id).status == "completed"


# --- complete_step ---

def test_complete_step(store, svc):
    plan = _make_plan(store)
    result = svc.complete_step(plan.id, 1)
    assert result["ok"]
    assert store.is_task_done(plan.id, 1, 0)
    assert store.is_task_done(plan.id, 1, 1)


def test_complete_step_nonexistent_plan(svc):
    result = svc.complete_step(999, 1)
    assert not result["ok"]
    assert "未找到" in result["error"]


def test_complete_step_invalid_day(store, svc):
    plan = _make_plan(store)
    result = svc.complete_step(plan.id, 99)
    assert not result["ok"]
    assert "没有第 99 天" in result["error"]


def test_complete_step_marks_plan_completed_on_last(store, svc):
    plan = _make_plan(store)
    store.mark_step_done(plan.id, 1, 2, source="manual")
    # Last step
    result = svc.complete_step(plan.id, 2)
    assert result["ok"]
    assert store.get_plan(plan.id).status == "completed"


# --- Data contract ---

def test_all_results_have_ok_field(svc, store):
    _make_plan(store)
    store.upsert_mastery(Mastery(concept="X", status="mastered", score=1.0))

    methods = [
        svc.get_progress(),
        svc.get_progress(concept="X"),
        svc.get_due_reviews(),
        svc.mark_mastery("Y", "learning"),
        svc.list_plans(),
        svc.get_today_tasks(),
        svc.get_plan_progress(1),
        svc.complete_task(1, 1, 0),
    ]
    for r in methods:
        assert "ok" in r, f"Missing 'ok' in {r}"

def test_due_concept_carries_the_last_wrong_attempt_for_variants(store, svc):
    """W1 E9：到期复习要走 **E3 已交付的变式通道**，而不是把原题重放一遍。

    变式通道（generate_wrong_answer_variant）只认 attempt_id，所以队列必须把
    "这个概念最近一次答错是哪次"带出去；没有作答历史的新概念照旧按概念出题。
    """
    from datetime import datetime, timezone, timedelta
    from quiz.schema import Question, QuizAttempt
    from quiz.store import QuizStore

    store.upsert_mastery(Mastery(
        concept="最短路径",
        status="learning",
        score=0.4,
        next_review=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
    ))
    quiz_store = QuizStore(svc.workspace)
    question_id = quiz_store.add_question(
        Question(question="为什么需要松弛操作？", answer="答案", concepts=["最短路径"]),
    )
    session = quiz_store.create_session([question_id])
    wrong_id = quiz_store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=question_id,
        user_answer="B", is_correct=False, verdict="incorrect", feedback="wrong",
    ))
    # 后来又答对一次：最近一次答错仍是上面那次（变式针对的是那个误区）。
    quiz_store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=question_id,
        user_answer="A", is_correct=True, verdict="correct", feedback="ok",
    ))

    due = svc.get_review_queue()["due_concepts"]
    item = next(entry for entry in due if entry["concept"] == "最短路径")

    assert item["last_attempt_id"] == wrong_id, item


# --- W1-GRAPH-01 / W1-GRAPH-02 ---

def test_get_mastery_map_returns_contract_states(store, svc):
    from datetime import datetime, timedelta, timezone

    day1 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    day2 = day1 + timedelta(days=1)
    # Stale snapshot says mastered=0.9, but attempts show wrong -> contract derives needs_review.
    store.upsert_mastery(Mastery(concept="Dijkstra", status="mastered", score=0.9))
    store.record_mastery_attempt("Dijkstra", is_correct=False, verdict="incorrect", created_at=day2.isoformat())
    store.upsert_mastery(Mastery(concept="BFS", status="unseen", score=0.0))
    store.record_mastery_attempt("BFS", is_correct=True, verdict="correct", created_at=day1.isoformat())
    store.record_mastery_attempt("BFS", is_correct=True, verdict="correct", created_at=day2.isoformat())

    result = svc.get_mastery_map()
    assert result["ok"] is True
    states = result["states"]
    assert states["dijkstra"]["status"] == "needs_review"
    assert states["bfs"]["status"] == "mastered"


def test_review_queue_attaches_weak_prerequisites_and_skips_mastered(store, svc):
    from datetime import datetime, timezone, timedelta
    from service.concept_service import ConceptService

    # Without concept_graph.db, review queue succeeds and does not create an empty DB.
    empty_queue = svc.get_review_queue()
    assert empty_queue["ok"] is True
    assert not os.path.exists(os.path.join(svc.workspace, ".knowledge", "concept_graph.db"))

    concept_svc = ConceptService(svc.workspace)
    c_base = concept_svc.upsert_concept(name="基础矩阵", level="core")["concept"]
    c_mid = concept_svc.upsert_concept(name="特征值", level="core")["concept"]
    c_pca = concept_svc.upsert_concept(name="主成分分析", level="core")["concept"]
    concept_svc.add_relationship(from_id=c_base["concept_id"], to_id=c_mid["concept_id"], rel_type="前置知识")
    concept_svc.add_relationship(from_id=c_mid["concept_id"], to_id=c_pca["concept_id"], rel_type="前置知识")

    # 基础矩阵 is mastered (cross-day evidence) -> must NOT appear in weak_prerequisites.
    day1 = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    day2 = datetime.now(timezone.utc).isoformat()
    store.record_mastery_attempt("基础矩阵", is_correct=True, verdict="correct", created_at=day1)
    store.record_mastery_attempt("基础矩阵", is_correct=True, verdict="correct", created_at=day2)
    # 特征值 needs review -> MUST appear as weak prerequisite.
    store.record_mastery_attempt("特征值", is_correct=False, verdict="incorrect")
    # 主成分分析 is due and has a wrong answer in quiz.
    store.upsert_mastery(Mastery(
        concept="主成分分析",
        status="needs_review",
        score=0.2,
        next_review=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    ))
    quiz_store = QuizStore(svc.workspace)
    qid = quiz_store.add_question(Question(question="PCA 的投影方向是什么？", answer="特征向量", concepts=["主成分分析"]))
    session = quiz_store.create_session([qid])
    quiz_store.record_attempt(QuizAttempt(
        session_id=session.id,
        question_id=qid,
        user_answer="随机方向",
        is_correct=False,
        verdict="incorrect",
        feedback="错误",
    ))

    queue = svc.get_review_queue()
    due_item = next(item for item in queue["due_concepts"] if item["concept"] == "主成分分析")
    weak_item = next(item for item in queue["weaknesses"] if item["concept"] == "主成分分析")
    wrong_item = queue["wrong_answers"][0]

    for entry in (due_item, weak_item, wrong_item):
        names = [p["concept"] for p in entry["weak_prerequisites"]]
        assert "特征值" in names
        assert "基础矩阵" not in names


def test_generate_path_injects_prerequisite_order_and_orders_fallback(store, svc, monkeypatch):
    from service.concept_service import ConceptService
    from tests.llm_fake import ScriptedProvider

    concept_svc = ConceptService(svc.workspace)
    c_a = concept_svc.upsert_concept(name="矩阵乘法", level="core")["concept"]
    c_b = concept_svc.upsert_concept(name="注意力机制", level="core")["concept"]
    concept_svc.add_relationship(from_id=c_a["concept_id"], to_id=c_b["concept_id"], rel_type="前置知识")

    # Offline fallback orders prerequisite "矩阵乘法" before "注意力机制".
    monkeypatch.setattr("service.learning_service._get_llm_provider", lambda _cfg: (_ for _ in ()).throw(RuntimeError("offline")))
    offline = svc.generate_path(goal="学习 注意力机制")
    assert offline["ok"] is True
    assert offline["prerequisite_order"] == ["矩阵乘法", "注意力机制"]
    assert offline["prerequisite_cycles"] == []
    topics_seq = [t for step in offline["steps"] for t in step["topics"]]
    assert topics_seq.index("矩阵乘法") < topics_seq.index("注意力机制")

    # Online LLM receives the topological prerequisite order in the prompt.
    fake_llm = ScriptedProvider([
        '{"title":"注意力学习计划","steps":[{"day":1,"topics":["矩阵乘法"],"tasks":["复习矩阵"]},{"day":2,"topics":["注意力机制"],"tasks":["推导 QKV"]}]}'
    ])
    monkeypatch.setattr("service.learning_service._get_llm_provider", lambda _cfg: fake_llm)
    online = svc.generate_path(goal="学习 注意力机制")
    assert online["ok"] is True
    assert online["prerequisite_order"] == ["矩阵乘法", "注意力机制"]
    sent_prompt = fake_llm.last_messages()[0]["content"]
    assert "建议前置学习顺序：矩阵乘法 → 注意力机制" in sent_prompt

    # Cycle in prerequisite edges is reported cleanly without crashing.
    concept_svc.add_relationship(from_id=c_b["concept_id"], to_id=c_a["concept_id"], rel_type="前置知识")
    cycled = svc.generate_path(goal="学习 注意力机制")
    assert cycled["ok"] is True
    assert set(cycled["prerequisite_cycles"]) == {"矩阵乘法", "注意力机制"}
