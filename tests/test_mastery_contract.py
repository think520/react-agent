"""E6.2：掌握度统一消费契约的回归。

这一组用例锁住五件事：

1. **可回放** —— 同一份作答历史，无论算多少次都得到同一个状态与分数，且带算法版本。
2. **三件事分开** —— 事实（证据）、估计（掌握度/状态）、调度（下次复习）各归各的；
   同一次作答只产生一条证据，反复答同一道题不会把掌握度推上去。
3. **手动与推断分开** —— 用户标记优先，但之后出现新证据时推导结果接管，并且说清是谁说的。
4. **一个结论** —— 进度、复习队列、手动标记、计划完成判定读到的是同一个判断。
5. **能升级、不互相覆盖** —— 旧库（没有 ``evidence_key`` 列）原地迁移成功；一道多概念题的同一次作答，每个概念各留一条证据。
"""

from __future__ import annotations

import os
import sqlite3

from datetime import datetime, timedelta, timezone

from learning.contract import mastery_state, mastery_states
from learning.engine import MASTERY_ALGORITHM_VERSION
from learning.progress import ProgressTracker
from learning.scheduler import ReviewScheduler
from learning.schema import LearningPlan, Mastery
from learning.store import LearningStore


def _store(tmp_path) -> LearningStore:
    return LearningStore(str(tmp_path))


def _answer(store: LearningStore, concept: str, correct: bool, verdict: str = "", key: str | None = None, *, now: datetime | None = None):
    scheduler = ReviewScheduler(store)
    return scheduler.record_review(concept, correct, verdict, evidence_key=key, now=now)


def _due(store: LearningStore, concept: str, *, score: float = 0.9, status: str = "learning") -> None:
    store.upsert_mastery(Mastery(
        concept=concept,
        status=status,
        score=score,
        next_review=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    ))


# --- 1. 可回放 ---

def test_the_same_history_always_derives_the_same_state(tmp_path):
    store = _store(tmp_path)
    for correct, verdict in ((True, "correct"), (False, "partial"), (True, "correct")):
        _answer(store, "极限", correct, verdict)

    first = mastery_state(store, "极限")
    second = mastery_state(store, "极限")

    assert first == second, (first, second)
    assert first.algorithm == MASTERY_ALGORITHM_VERSION
    assert first.evidence == 3


def test_derivation_can_be_replayed_on_a_copied_history(tmp_path):
    """把历史搬到另一份库里，**推导部分**必须一模一样（不依赖写入时的中间值）。

    调度字段（next_review / 间隔 / 复习次数）不在比较范围内 —— 它们是另一件事。
    """
    source = _store(tmp_path / "source")
    for correct, verdict in ((True, "correct"), (True, "correct"), (False, "incorrect")):
        _answer(source, "堆", correct, verdict)

    target = _store(tmp_path / "target")
    for row in reversed(source.recent_mastery_attempts("堆", limit=5)):
        target.record_mastery_attempt("堆", bool(row["is_correct"]), row["verdict"])

    first, second = mastery_state(source, "堆"), mastery_state(target, "堆")
    derived = ("status", "status_source", "mastery", "mastery_source", "evidence", "attempts_total", "algorithm")
    assert {key: getattr(first, key) for key in derived} == {key: getattr(second, key) for key in derived}


# --- 2. 事实、估计、调度分开 ---

def test_one_correct_answer_is_not_mastery(tmp_path):
    store = _store(tmp_path)
    m = _answer(store, "二叉树", True)

    state = mastery_state(store, "二叉树")
    assert state.status == "learning"
    assert state.mastery == 0.5  # 一次证据被置信缩放打折
    assert state.evidence == 1
    # 调度照旧：明天再来一次。
    assert m.interval_days == 1 and state.next_review


def test_two_separate_evidence_rows_make_it_mastered(tmp_path):
    store = _store(tmp_path)
    now = datetime.now(timezone.utc)
    day1 = now - timedelta(days=1)
    day2 = now
    _answer(store, "堆", True, key="quiz:1:10", now=day1)
    _answer(store, "堆", True, key="quiz:1:11", now=day2)

    state = mastery_state(store, "堆")
    assert state.status == "mastered"
    assert state.evidence == 2
    assert state.mastery == 0.8


def test_wrong_then_right_stays_in_learning(tmp_path):
    store = _store(tmp_path)
    _answer(store, "图", False, "incorrect")
    _answer(store, "图", True, "correct")

    state = mastery_state(store, "图")
    assert state.status == "learning"
    assert 0 < state.mastery < 0.5


def test_partial_is_weak_evidence_not_a_failure(tmp_path):
    store = _store(tmp_path)
    _answer(store, "哈希", False, "partial")

    state = mastery_state(store, "哈希")
    assert state.status == "learning"
    assert state.mastery == 0.25  # 半分 × 单次置信 0.5


def test_resubmitting_the_same_question_does_not_add_evidence(tmp_path):
    """同一练习会话里反复答同一道题，只算一条证据 —— 否则刷两遍就"掌握"了。"""
    store = _store(tmp_path)
    key = "quiz:7:42"

    _answer(store, "排序", True, key=key)
    _answer(store, "排序", True, key=key)
    _answer(store, "排序", True, key=key)

    state = mastery_state(store, "排序")
    assert state.evidence == 1, state
    assert state.attempts_total == 1, state
    assert state.status == "learning", state
    assert state.mastery == 0.5


def test_a_new_session_is_a_new_piece_of_evidence(tmp_path):
    store = _store(tmp_path)
    now = datetime.now(timezone.utc)
    day1 = now - timedelta(days=1)
    day2 = now
    _answer(store, "排序", True, key="quiz:7:42", now=day1)
    _answer(store, "排序", True, key="quiz:8:42", now=day2)

    state = mastery_state(store, "排序")
    assert state.attempts_total == 2
    assert state.status == "mastered"


def test_resubmitting_the_same_question_updates_the_verdict(tmp_path):
    """同一条证据可以被改写（答错后重答），但不会变成两条证据。"""
    store = _store(tmp_path)
    key = "quiz:7:42"
    _answer(store, "栈", False, "incorrect", key=key)
    _answer(store, "栈", True, "correct", key=key)

    state = mastery_state(store, "栈")
    assert state.attempts_total == 1
    assert state.status == "learning"


def test_reanswering_an_old_question_moves_it_to_the_latest_position(tmp_path):
    """重新作答旧题，它应该成为「最近发生的事」，而不是留在时间线旧位置。"""
    store = _store(tmp_path)
    now = datetime.now(timezone.utc)
    day1 = now - timedelta(days=1)
    day2 = now
    _answer(store, "树", True, "correct", key="quiz:1:1", now=day1)
    _answer(store, "树", True, "correct", key="quiz:1:2", now=day2)
    assert mastery_state(store, "树").status == "mastered"

    _answer(store, "树", False, "incorrect", key="quiz:1:1", now=day2)

    state = mastery_state(store, "树")
    assert state.attempts_total == 2
    assert state.status == "needs_review"


# --- 3. 手动与推断分开 ---

def test_manual_mark_wins_until_new_evidence_arrives(tmp_path):
    store = _store(tmp_path)
    day1 = datetime.now(timezone.utc) - timedelta(days=1)
    _answer(store, "进程", True, now=day1)
    ReviewScheduler(store).mark_manual("进程", "mastered")

    manual = mastery_state(store, "进程")
    assert manual.status == "mastered"
    assert manual.status_source == "manual"
    # 掌握度仍然是推导值，不因为用户说"已掌握"就伪造一个 1.0。
    assert manual.mastery == 0.5

    _answer(store, "进程", True)

    after = mastery_state(store, "进程")
    assert after.status_source == "history"
    assert after.status == "mastered"  # 新证据自己也够
    assert after.evidence == 2


def test_manual_mark_alone_has_no_history(tmp_path):
    store = _store(tmp_path)
    ReviewScheduler(store).mark_manual("DP", "needs_review")

    state = mastery_state(store, "DP")
    assert state.status == "needs_review"
    assert state.status_source == "manual"
    assert state.evidence == 0
    assert state.mastery_source == "stored"  # 没有证据，不能说这是算出来的


# --- 4. 旧数据如实降级 ---

def test_legacy_rows_without_history_are_labelled_as_stored(tmp_path):
    store = _store(tmp_path)
    _due(store, "老概念", score=0.7, status="mastered")

    state = mastery_state(store, "老概念")
    assert state.status == "mastered"
    assert state.status_source == "stored"
    assert state.mastery == 0.7
    assert state.mastery_source == "stored"
    assert state.evidence == 0


def test_missing_concepts_are_unseen(tmp_path):
    store = _store(tmp_path)
    state = mastery_state(store, "从没出现过")
    assert state.status == "unseen"
    assert state.status_source == "none"
    assert state.mastery == 0.0


# --- 5. 一个结论：所有入口读同一件事 ---

def test_every_entry_point_agrees_on_the_same_concept(tmp_path):
    from service.learning_service import LearningService

    store = _store(tmp_path)
    _due(store, "极限")
    store.record_mastery_attempt("极限", True, "correct")

    service = LearningService(str(tmp_path))
    progress = service.get_progress(concept="极限")
    due = next(item for item in service.get_due_reviews()["concepts"] if item["concept"] == "极限")
    queue = next(item for item in service.get_review_queue()["due_concepts"] if item["concept"] == "极限")
    overview = mastery_state(store, "极限")

    for payload in (progress, due, queue):
        assert payload["status"] == overview.status == "learning"
        assert payload["mastery"] == overview.mastery == 0.5
        assert payload["evidence"] == overview.evidence == 1


def test_plan_completion_uses_the_derived_status(tmp_path):
    """单次答对不算"学会"，跨日两条证据才算 —— 计划完成判定也必须是这个口径。"""
    store = _store(tmp_path)
    plan_id = store.save_plan(LearningPlan(
        title="两天补齐图论",
        steps=[{"day": 1, "topics": ["图"], "tasks": ["做两题"], "review": []}],
    ))
    tracker = ProgressTracker(store, ReviewScheduler(store))

    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    store.record_mastery_attempt("图", True, "correct", evidence_key="quiz:1:1", created_at=yesterday)
    assert store.get_plan(plan_id).status == "active"
    assert store.get_plan(plan_id).steps  # 步骤还在，任务未完成

    tracker.update_from_quiz(["图"], is_correct=True, evidence_key="quiz:1:2")
    assert store.get_plan(plan_id).status == "completed"


def test_overview_counts_status_from_derivation(tmp_path):
    store = _store(tmp_path)
    _answer(store, "A", True)
    _answer(store, "B", False, "incorrect")
    _due(store, "C", score=0.9, status="mastered")

    states = {item.concept: item for item in mastery_states(store)}
    assert states["A"].status == "learning"
    assert states["B"].status == "needs_review"
    assert states["C"].status == "mastered"
    # 最弱优先：全错的概念排在最前面。
    assert mastery_states(store)[0].concept == "B"


# --- 5. 旧库迁移与多概念证据 ---


_LEGACY_SCHEMA_SQL = """
CREATE TABLE mastery (
    concept TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'unseen',
    score REAL NOT NULL DEFAULT 0.0,
    review_count INTEGER NOT NULL DEFAULT 0,
    consecutive_correct INTEGER NOT NULL DEFAULT 0,
    last_reviewed TEXT,
    next_review TEXT,
    source TEXT NOT NULL DEFAULT 'auto',
    updated_at TEXT NOT NULL
);
CREATE TABLE mastery_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    concept TEXT NOT NULL,
    is_correct INTEGER NOT NULL DEFAULT 0,
    verdict TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'quiz',
    created_at TEXT NOT NULL
);
INSERT INTO mastery (concept, status, score, updated_at)
VALUES ('旧概念', 'mastered', 0.9, '2026-09-01T00:00:00+00:00');
"""


def _legacy_database(tmp_path):
    """造一个 E6.2 之前的库：没有 evidence_key，也没有 manual_* 列。"""
    store = _store(tmp_path)
    db_path = store.db_path
    os.remove(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_LEGACY_SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def test_old_database_without_evidence_key_migrates(tmp_path):
    """E6.2 之前建的库必须能原地升级。

    唯一索引若写进 ``_LEARNING_SCHEMA_SQL``，executescript 会先于补列执行，
    在旧表上引用不存在的列 —— no such column: evidence_key，学习模块直接打不开。
    """
    db_path = _legacy_database(tmp_path)

    store = LearningStore(str(tmp_path))  # 不能抛异常

    conn = sqlite3.connect(db_path)
    try:
        mastery_cols = {row[1] for row in conn.execute("PRAGMA table_info(mastery)")}
        attempt_cols = {row[1] for row in conn.execute("PRAGMA table_info(mastery_attempts)")}
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='mastery_attempts'"
            )
        }
    finally:
        conn.close()

    assert {"manual_status", "manual_at"} <= mastery_cols
    assert "evidence_key" in attempt_cols
    assert "idx_mastery_attempts_concept_evidence" in indexes
    assert "idx_mastery_attempts_evidence_key" not in indexes
    # 旧数据照旧可读：没有逐次证据时回退到存下来的状态。
    assert mastery_state(store, "旧概念").status == "mastered"


def test_multi_concept_submission_keeps_evidence_for_each_concept(tmp_path):
    """一道题常同时考多个概念；同一次作答要给每个概念各留一条证据。"""
    store = _store(tmp_path)
    tracker = ProgressTracker(store, ReviewScheduler(store))
    concepts = ["传统 RAG", "Agentic RAG", "RAG"]

    tracker.update_from_quiz(concepts, is_correct=True, evidence_key="quiz:s1:q1")

    for concept in concepts:
        assert store.count_mastery_attempts(concept) == 1, concept
        assert mastery_state(store, concept).evidence == 1

    # 同一条证据重复提交仍然幂等：每个概念都只有一行，最新结果胜出。
    tracker.update_from_quiz(
        concepts, is_correct=False, verdict="incorrect", evidence_key="quiz:s1:q1"
    )

    for concept in concepts:
        assert store.count_mastery_attempts(concept) == 1, concept
        assert mastery_state(store, concept).status == "needs_review"


# --- 6. 重复提交不推进调度；读入口与契约同口径 ---


def test_resubmitting_the_same_evidence_does_not_advance_scheduling(tmp_path):
    """双击/重试/同题再交一次是**同一份证据**，不该被当成又一次复习。"""
    store = _store(tmp_path)
    first = _answer(store, "RAG", True, "correct", key="quiz:s1:q1")
    assert first.review_count == 1
    first_interval = first.interval_days
    first_next = first.next_review

    for _ in range(2):
        again = _answer(store, "RAG", True, "correct", key="quiz:s1:q1")
        assert again.review_count == 1
        assert again.interval_days == first_interval
        assert again.next_review == first_next

    assert store.count_mastery_attempts("RAG") == 1

    # 新的跨日证据才是新的一次复习并推进间隔（同日连答受冷却锁保护不膨胀）。
    next_day = datetime.now(timezone.utc) + timedelta(days=1)
    second = _answer(store, "RAG", True, "correct", key="quiz:s1:q2", now=next_day)
    assert second.review_count == 2
    assert second.interval_days > first_interval


def test_recent_attempts_are_capped_per_concept(tmp_path):
    """列表页只用最近几条；查询在库内截断，不把整张表读进内存。"""
    store = _store(tmp_path)
    for i in range(8):
        _answer(store, "RAG", i % 2 == 0, key=f"quiz:s1:q{i}")

    recent = store.recent_attempts_by_concept(3)

    assert len(recent["RAG"]) == 3
    # 新 → 旧：最后一次是 i=7（错），再往前 i=6（对）、i=5（错）。
    assert [row["is_correct"] for row in recent["RAG"]] == [0, 1, 0]


def test_partial_verdict_is_normalised_before_credit(tmp_path):
    """' Partial ' 与 'partial' 是同一件事，不能因为带空格就当成答错。"""
    from learning.engine import weighted_mastery

    assert weighted_mastery([{"verdict": " Partial ", "is_correct": 0}]) == 0.25


def test_progress_detail_reads_evidence_without_aggregate_row(tmp_path):
    """只有证据、没有聚合行时，进度入口也要能答上来（与契约同口径）。"""
    from service.learning_service import LearningService

    store = _store(tmp_path)
    store.record_mastery_attempt("只有证据", True, "correct", evidence_key="quiz:s9:q1")
    assert store.get_mastery("只有证据") is None

    detail = ProgressTracker(store, ReviewScheduler(store)).get_concept_detail("只有证据")
    assert detail is not None
    assert detail["status"] == "learning"
    assert detail["evidence"] == 1

    result = LearningService(str(tmp_path)).get_progress("只有证据")
    assert result["ok"] is True
    assert result["concept"] == "只有证据"
