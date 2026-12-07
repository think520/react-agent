"""Property-based & stateful tests for Learning mastery engine and SM-2 scheduler.

Covers historical fix cluster: ac9bb17, 0dbc326, 6b249da, 12608f9, 34de8b5, d00c2cb, d4003f9.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from learning.contract import mastery_state, mastery_states
from learning.engine import derived_status, weighted_mastery
from learning.scheduler import (
    MAX_EASE_FACTOR,
    MAX_INTERVAL_DAYS,
    MIN_EASE_FACTOR,
    VALID_MANUAL_STATUSES,
    ReviewScheduler,
)
from learning.store import LearningStore

_ATTEMPT_STRAT = st.fixed_dictionaries(
    {
        "is_correct": st.integers(min_value=0, max_value=1),
        "verdict": st.sampled_from(["", "correct", "partial", "incorrect", "PARTIAL"]),
    }
)


@settings(max_examples=80, deadline=None)
@given(attempts=st.lists(_ATTEMPT_STRAT, min_size=0, max_size=12))
def test_weighted_mastery_bounds_confidence_cap_and_window(attempts: list[dict]):
    score = weighted_mastery(attempts)
    assert 0.0 <= score <= 1.0
    if len(attempts) == 0:
        assert score == 0.0
    elif len(attempts) == 1:
        assert score <= 0.5
    elif len(attempts) == 2:
        assert score <= 0.8
    # Window truncation: only the newest 5 attempts matter
    assert weighted_mastery(attempts) == weighted_mastery(attempts[:5])
    # Derived status depends only on newest 2 attempts and is always valid
    status = derived_status(attempts)
    assert status in VALID_MANUAL_STATUSES
    assert status == derived_status(attempts[:2])


@settings(max_examples=50, deadline=None)
@given(
    prefix=st.lists(_ATTEMPT_STRAT, min_size=0, max_size=4),
    suffix=st.lists(_ATTEMPT_STRAT, min_size=0, max_size=4),
)
def test_weighted_mastery_three_state_monotonicity(prefix: list[dict], suffix: list[dict]):
    wrong = [*prefix, {"is_correct": 0, "verdict": "incorrect"}, *suffix]
    partial = [*prefix, {"is_correct": 0, "verdict": "partial"}, *suffix]
    correct = [*prefix, {"is_correct": 1, "verdict": "correct"}, *suffix]
    assert weighted_mastery(wrong) <= weighted_mastery(partial) <= weighted_mastery(correct)


class LearningSM2Machine(RuleBasedStateMachine):
    """Stateful model verifying SM-2 bounds, idempotency, and single/list read equivalence."""

    def __init__(self):
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LearningStore(str(Path(self._tmp.name)))
        self.scheduler = ReviewScheduler(self.store)
        self.concepts: set[str] = set()
        self.seen_evidence: list[tuple[str, bool, str, str]] = []
        self._ev_seq = 0

    def teardown(self):
        self.store.close()
        self._tmp.cleanup()

    @rule(
        concept=st.sampled_from(["dp", "bfs", "os", "sql"]),
        correct=st.booleans(),
        verdict=st.sampled_from(["", "correct", "partial", "PARTIAL", "incorrect"]),
        use_key=st.booleans(),
    )
    def record_new_review(self, concept: str, correct: bool, verdict: str, use_key: bool):
        self._ev_seq += 1
        key = f"q:{self._ev_seq}" if use_key else None
        m = self.scheduler.record_review(concept, correct=correct, verdict=verdict, evidence_key=key)
        self.concepts.add(concept)
        if key:
            self.seen_evidence.append((concept, correct, verdict, key))
        assert MIN_EASE_FACTOR <= m.ease_factor <= MAX_EASE_FACTOR
        assert 0 <= m.interval_days <= MAX_INTERVAL_DAYS
        assert m.next_review is not None

    @rule()
    def replay_identical_evidence_is_idempotent(self):
        if not self.seen_evidence:
            return
        concept, correct, verdict, key = self.seen_evidence[-1]
        before = self.store.get_mastery(concept)
        before_state = mastery_state(self.store, concept)
        after = self.scheduler.record_review(concept, correct=correct, verdict=verdict, evidence_key=key)
        after_state = mastery_state(self.store, concept)
        if before is not None:
            assert after.interval_days == before.interval_days
            assert after.ease_factor == before.ease_factor
            assert after.review_count == before.review_count
        assert after_state.status == before_state.status
        assert after_state.status_source == before_state.status_source
        assert after_state.attempts_total == before_state.attempts_total

    @rule(
        concept=st.sampled_from(["dp", "bfs", "os", "sql"]),
        status=st.sampled_from(sorted(VALID_MANUAL_STATUSES)),
    )
    def manual_override(self, concept: str, status: str):
        m = self.scheduler.mark_manual(concept, status)
        self.concepts.add(concept)
        assert 0 <= m.interval_days <= MAX_INTERVAL_DAYS
        st_now = mastery_state(self.store, concept)
        assert st_now.status == status
        assert st_now.status_source == "manual"

    @invariant()
    def single_and_list_reads_agree_and_stay_bounded(self):
        all_states = {s.concept: s for s in mastery_states(self.store)}
        for concept in self.concepts:
            single = mastery_state(self.store, concept)
            assert 0.0 <= single.mastery <= 1.0
            assert single.status in VALID_MANUAL_STATUSES
            assert 0 <= single.evidence <= single.attempts_total
            assert concept in all_states
            assert single == all_states[concept]


TestLearningSM2Stateful = LearningSM2Machine.TestCase
TestLearningSM2Stateful.settings = settings(max_examples=20, stateful_step_count=20, deadline=None)


@settings(max_examples=20, deadline=None)
@given(limit=st.integers(min_value=-10, max_value=0))
def test_learning_store_non_positive_limits_return_empty(limit: int):
    with tempfile.TemporaryDirectory() as tmp:
        store = LearningStore(tmp)
        try:
            ReviewScheduler(store).record_review("dp", correct=False)
            assert store.list_mastery(limit=limit) == []
            assert store.get_due_reviews(limit=limit) == []
            assert store.list_plans(limit=limit) == []
            assert store.recent_mastery_attempts("dp", limit=limit) == []
        finally:
            store.close()


def test_mark_manual_rejects_invalid_status(tmp_path):
    store = LearningStore(str(tmp_path))
    with pytest.raises(ValueError):
        ReviewScheduler(store).mark_manual("dp", "not_a_status")
