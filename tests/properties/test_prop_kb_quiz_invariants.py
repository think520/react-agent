"""Property-based tests for KB chunk remapping bijections and Quiz bank state partitions.

Covers historical fix cluster: 2b6f78a, 2ece774, 84e40b5, 2609628, 28a2eac, 31e7cf8.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from quiz.schema import Question, QuizAttempt
from quiz.store import QuizStore
from rag.sqlite_store import KBSQLiteStore, make_chunk_row


@settings(max_examples=35, deadline=None)
@given(
    n=st.integers(min_value=1, max_value=6),
    perm_seed=st.data(),
)
def test_remap_chunk_ids_handles_arbitrary_bijections_and_cycles(n: int, perm_seed):
    old_ids = [f"c{i}" for i in range(n)]
    target_pool = perm_seed.draw(st.permutations(old_ids))
    # Mix cyclic swaps and fresh targets
    mapping = {old_ids[i]: target_pool[i] for i in range(n)}

    with tempfile.TemporaryDirectory() as tmp:
        store = KBSQLiteStore(tmp)
        try:
            store.init_db()
            store.upsert_document("doc1", "old.md", "h1", title="算法")
            rows = [
                make_chunk_row(old_ids[i], "doc1", "old.md", i, f"唯一片段内容编号{i} 拓扑排序")
                for i in range(n)
            ]
            store.insert_chunks(rows)

            updated = store.remap_chunk_ids("doc1", mapping, source="new.md")
            assert updated == n
            assert store.count_chunks() == n
            for i, old_id in enumerate(old_ids):
                new_id = mapping[old_id]
                chunk = store.get_chunk_by_id(new_id)
                assert chunk is not None
                assert chunk["source"] == "new.md"
                assert f"唯一片段内容编号{i}" in chunk["text"]
            hits = store.search_fts5("拓扑排序", top_k=n + 2)
            assert len(hits) == n
        finally:
            store.close()


@settings(max_examples=30, deadline=None)
@given(
    attempt_plans=st.lists(
        st.lists(
            st.sampled_from([
                (True, "correct"),
                (False, "partial"),
                (False, "incorrect"),
                (True, ""),
                (False, ""),
                (False, "unexpected_legacy_verdict"),
            ]),
            min_size=0,
            max_size=3,
        ),
        min_size=1,
        max_size=8,
    )
)
def test_quiz_bank_derived_states_form_strict_partition(attempt_plans: list[list[tuple[bool, str]]]):
    with tempfile.TemporaryDirectory() as tmp:
        with QuizStore(str(Path(tmp))) as store:
            qids: list[int] = []
            for idx, _ in enumerate(attempt_plans):
                q = Question(
                    type="short_answer",
                    question=f"Question {idx}",
                    answer="ans",
                    concepts=[f"c{idx}"],
                )
                qids.append(store.add_question(q))
            sid = store.create_session(qids).id
            for qid, attempts in zip(qids, attempt_plans):
                for is_correct, verdict in attempts:
                    store.record_attempt(
                        QuizAttempt(
                            session_id=sid,
                            question_id=qid,
                            user_answer="u",
                            is_correct=is_correct,
                            verdict=verdict,
                        )
                    )

            overview = store.bank_overview()
            assert (
                overview["unanswered"]
                + overview["correct"]
                + overview["partial"]
                + overview["incorrect"]
                == overview["total"]
                == len(qids)
            )

            buckets = {}
            for state in ("unanswered", "correct", "partial", "incorrect"):
                items = store.list_bank_questions(state=state, limit=100)
                buckets[state] = {item["id"] for item in items}
                assert len(buckets[state]) == overview[state]

            # Pairwise disjoint and union equals all question IDs
            union: set[int] = set()
            for ids in buckets.values():
                assert union.isdisjoint(ids)
                union |= ids
            assert union == set(qids)
