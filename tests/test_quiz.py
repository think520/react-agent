import json
import os
import sqlite3

import pytest
from dataclasses import asdict

from quiz.schema import Question, QuizSession, QuizAttempt, QUESTION_TYPES, DIFFICULTY_LEVELS
from quiz.store import QuizStore
from quiz.generator import QuestionGenerator
from quiz.evaluator import QuizEvaluator
from quiz.review import QuizReviewer
from tests.llm_fake import ScriptedProvider


# --- Schema tests ---

def test_question_defaults():
    q = Question()
    assert q.type == "single_choice"
    assert q.options == []
    assert q.concepts == []
    assert q.difficulty == "medium"
    assert q.id is None


def test_quiz_session_defaults():
    s = QuizSession()
    assert s.question_ids == []
    assert s.completed_at is None


def test_quiz_attempt_defaults():
    a = QuizAttempt()
    assert a.is_correct is False
    assert a.feedback == ""


def test_question_types_constant():
    assert QUESTION_TYPES == {"single_choice", "true_false", "short_answer"}


def test_difficulty_levels_constant():
    assert DIFFICULTY_LEVELS == {"easy", "medium", "hard"}


# --- Store tests ---

def test_store_creates_tables(tmp_path):
    ws = str(tmp_path)
    store = QuizStore(ws)
    assert os.path.exists(store.db_path)


def test_add_and_get_question(tmp_path):
    store = QuizStore(str(tmp_path))
    q = Question(
        type="single_choice",
        question="What is 1+1?",
        options=["A. 1", "B. 2", "C. 3", "D. 4"],
        answer="B",
        explanation="Basic math",
        concepts=["arithmetic"],
        difficulty="easy",
    )
    qid = store.add_question(q)
    assert qid > 0

    loaded = store.get_question(qid)
    assert loaded is not None
    assert loaded.question == "What is 1+1?"
    assert loaded.answer == "B"
    assert loaded.options == ["A. 1", "B. 2", "C. 3", "D. 4"]
    assert loaded.concepts == ["arithmetic"]


def test_question_attribution_round_trips(tmp_path):
    store = QuizStore(str(tmp_path))
    source = {
        "source_type": "local",
        "source_id": "chunk-1",
        "title": "Lesson",
        "document_id": "doc-1",
    }
    qid = store.add_question(Question(
        question="Q",
        answer="A",
        attribution_kind="local_extension",
        sources=[source],
    ))

    loaded = store.get_question(qid)
    assert loaded.attribution_kind == "local_extension"
    assert loaded.sources == [source]


def test_store_migrates_existing_quiz_database(tmp_path):
    knowledge_dir = tmp_path / ".knowledge"
    knowledge_dir.mkdir()
    db_path = knowledge_dir / "bobodan.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT NOT NULL,
            question TEXT NOT NULL,
            options TEXT NOT NULL DEFAULT '[]',
            answer TEXT NOT NULL,
            explanation TEXT NOT NULL DEFAULT '',
            concepts TEXT NOT NULL DEFAULT '[]',
            difficulty TEXT NOT NULL DEFAULT 'medium',
            source TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE quiz_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question_ids TEXT NOT NULL DEFAULT '[]',
            started_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE TABLE quiz_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL,
            user_answer TEXT NOT NULL,
            is_correct INTEGER NOT NULL DEFAULT 0,
            feedback TEXT NOT NULL DEFAULT '',
            answered_at TEXT NOT NULL
        );
        INSERT INTO questions
            (type, question, answer, created_at)
            VALUES ('single_choice', 'Legacy question', 'A', '2026-01-01');
        INSERT INTO quiz_sessions
            (question_ids, started_at, completed_at)
            VALUES ('[1]', '2026-01-01', '2026-01-02');
    """)
    conn.commit()
    conn.close()

    store = QuizStore(str(tmp_path))
    question = store.get_question(1)
    session = store.get_session(1)
    assert question.sources == []
    assert question.attribution_kind == "unverified"
    assert session.status == "completed"
    assert session.updated_at == "2026-01-02"


def test_list_questions(tmp_path):
    store = QuizStore(str(tmp_path))
    store.add_question(Question(type="single_choice", question="Q1", answer="A"))
    store.add_question(Question(type="true_false", question="Q2", answer="true"))
    store.add_question(Question(type="single_choice", question="Q3", answer="B"))

    all_q = store.list_questions()
    assert len(all_q) == 3

    sc_only = store.list_questions(qtype="single_choice")
    assert len(sc_only) == 2

    limited = store.list_questions(limit=2)
    assert len(limited) == 2


def test_get_questions_by_ids(tmp_path):
    store = QuizStore(str(tmp_path))
    id1 = store.add_question(Question(question="Q1", answer="A"))
    id2 = store.add_question(Question(question="Q2", answer="B"))
    id3 = store.add_question(Question(question="Q3", answer="C"))

    questions = store.get_questions_by_ids([id2, id1])
    assert len(questions) == 2
    assert questions[0].question == "Q2"
    assert questions[1].question == "Q1"


def test_find_question_ids_by_concept_returns_newest_matches(tmp_path):
    store = QuizStore(str(tmp_path))
    first = store.add_question(Question(question="Q1", answer="A", concepts=["RAG"]))
    store.add_question(Question(question="Q2", answer="B", concepts=["其他"]))
    latest = store.add_question(Question(question="Q3", answer="C", concepts=["RAG"]))

    assert store.find_question_ids_by_concept("RAG") == [latest, first]
    assert store.find_question_ids_by_concept("不存在") == []


def test_count_questions(tmp_path):
    store = QuizStore(str(tmp_path))
    store.add_question(Question(type="single_choice", question="Q1", answer="A"))
    store.add_question(Question(type="true_false", question="Q2", answer="true"))

    counts = store.count_questions()
    assert counts["single_choice"] == 1
    assert counts["true_false"] == 1


def test_create_and_get_session(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A"))

    session = store.create_session([qid])
    assert session.id is not None
    assert session.question_ids == [qid]
    assert session.completed_at is None

    loaded = store.get_session(session.id)
    assert loaded is not None
    assert loaded.question_ids == [qid]


def test_complete_session(tmp_path):
    store = QuizStore(str(tmp_path))
    session = store.create_session([1, 2])
    store.complete_session(session.id)

    loaded = store.get_session(session.id)
    assert loaded.completed_at is not None
    assert loaded.status == "completed"


def test_active_sessions_and_abandon(tmp_path):
    store = QuizStore(str(tmp_path))
    first = store.create_session([1])
    second = store.create_session([2])
    store.complete_session(first.id)

    active = store.list_active_sessions()
    assert [item.id for item in active] == [second.id]
    assert store.abandon_session(second.id) is True
    assert store.get_session(second.id).status == "abandoned"


def test_record_and_get_attempts(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A"))
    session = store.create_session([qid])

    attempt = QuizAttempt(
        session_id=session.id,
        question_id=qid,
        user_answer="B",
        is_correct=False,
        feedback="Wrong",
    )
    aid = store.record_attempt(attempt)
    assert aid > 0

    attempts = store.get_attempts_for_session(session.id)
    assert len(attempts) == 1
    assert attempts[0].user_answer == "B"
    assert attempts[0].is_correct is False


def test_get_wrong_answers(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(
        type="single_choice", question="Q1", answer="A",
        options=["A. ok", "B. no"], concepts=["math"],
    ))
    session = store.create_session([qid])
    store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=qid,
        user_answer="B", is_correct=False, feedback="Wrong",
    ))

    wrong = store.get_wrong_answers()
    assert len(wrong) == 1
    assert wrong[0]["question"] == "Q1"
    assert wrong[0]["user_answer"] == "B"


def test_get_weakness_analysis(tmp_path):
    store = QuizStore(str(tmp_path))
    q1 = store.add_question(Question(
        question="Q1", answer="A", concepts=["algebra", "basics"],
    ))
    q2 = store.add_question(Question(
        question="Q2", answer="B", concepts=["algebra"],
    ))
    session = store.create_session([q1, q2])
    store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=q1,
        user_answer="B", is_correct=False,
    ))
    store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=q2,
        user_answer="B", is_correct=True,
    ))

    analysis = store.get_weakness_analysis()
    concepts = {a["concept"]: a for a in analysis}
    assert "algebra" in concepts
    assert concepts["algebra"]["total_attempts"] == 2
    assert concepts["algebra"]["wrong_count"] == 1


# --- Named practice sets (E18 / D2 / D8) ---

def test_question_sets_are_named_question_id_lists(tmp_path):
    store = QuizStore(str(tmp_path))
    ids = [store.add_question(Question(question=f"Q{index}", answer="A")) for index in range(3)]

    created = store.create_question_set("我的错题集", ids[:2])
    assert created["name"] == "我的错题集"
    assert created["question_ids"] == ids[:2]
    assert [(row["id"], row["question_count"]) for row in store.list_question_sets()] == [
        (created["id"], 2)
    ]

    # The set has its own order, independent of the bank default.
    assert store.replace_question_set_items(created["id"], [ids[2], ids[0]]) is True
    assert store.get_question_set(created["id"])["question_ids"] == [ids[2], ids[0]]

    assert store.add_question_to_set(created["id"], ids[1]) is True
    assert store.add_question_to_set(created["id"], ids[1]) is True  # idempotent
    assert store.get_question_set(created["id"])["question_ids"] == [ids[2], ids[0], ids[1]]

    assert store.remove_question_from_set(created["id"], ids[2]) is True
    assert store.get_question_set(created["id"])["question_ids"] == [ids[0], ids[1]]
    assert store.remove_question_from_set(created["id"], 9999) is False

    assert store.rename_question_set(created["id"], "  改名了  ") is True
    assert store.get_question_set(created["id"])["name"] == "改名了"
    assert store.rename_question_set(created["id"], "   ") is False

    assert store.delete_question_set(created["id"]) is True
    assert store.get_question_set(created["id"]) is None
    assert store.list_question_sets() == []


def test_question_sets_ignore_unknown_and_duplicate_ids(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A"))

    created = store.create_question_set("集", [qid, qid, 9999, 0, "x"])
    assert created["question_ids"] == [qid]
    assert store.create_question_set("   ", [qid]) is None

    assert store.add_question_to_set(9999, qid) is False
    assert store.add_question_to_set(created["id"], 9999) is False
    assert store.replace_question_set_items(9999, [qid]) is False
    assert store.delete_question_set(9999) is False


def test_question_set_items_store_ids_only(tmp_path):
    """D8: a set never copies question text, so it cannot drift from the bank."""
    store = QuizStore(str(tmp_path))
    conn = sqlite3.connect(store.db_path)
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(question_set_items)")]
    finally:
        conn.close()
    assert columns == ["set_id", "question_id", "position", "added_at"]


# --- Question bank (E18) ---

def _answer(store, question_id, *, correct=False, verdict="", answer="x"):
    session = store.create_session([question_id])
    store.record_attempt(QuizAttempt(
        session_id=session.id,
        question_id=question_id,
        user_answer=answer,
        is_correct=correct,
        verdict=verdict or ("correct" if correct else "incorrect"),
    ))


def test_questions_table_gains_bookmarked_at_on_legacy_db(tmp_path):
    db_path = tmp_path / ".knowledge" / "bobodan.db"
    db_path.parent.mkdir(parents=True)
    legacy = sqlite3.connect(db_path)
    legacy.executescript("""
        CREATE TABLE questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            type TEXT NOT NULL,
            question TEXT NOT NULL,
            options TEXT NOT NULL DEFAULT '[]',
            answer TEXT NOT NULL,
            explanation TEXT NOT NULL DEFAULT '',
            concepts TEXT NOT NULL DEFAULT '[]',
            difficulty TEXT NOT NULL DEFAULT 'medium',
            source TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        INSERT INTO questions (type, question, answer, created_at)
        VALUES ('short_answer', 'legacy', 'A', '2024-01-01T00:00:00+00:00');
    """)
    legacy.commit()
    legacy.close()

    items = QuizStore(str(tmp_path)).list_bank_questions()
    assert len(items) == 1
    assert items[0]["bookmarked"] is False
    assert items[0]["state"] == "unanswered"


def test_bank_state_reflects_latest_attempt(tmp_path):
    store = QuizStore(str(tmp_path))
    q1 = store.add_question(Question(question="Q1", answer="A"))
    q2 = store.add_question(Question(question="Q2", answer="A"))
    q3 = store.add_question(Question(question="Q3", answer="A"))
    q4 = store.add_question(Question(question="Q4", answer="A"))
    _answer(store, q1, correct=True)
    _answer(store, q2, correct=False, verdict="partial")
    _answer(store, q3, correct=False, verdict="incorrect")

    states = {item["id"]: item["state"] for item in store.list_bank_questions()}
    assert states == {q1: "correct", q2: "partial", q3: "incorrect", q4: "unanswered"}


def test_bank_uses_only_the_latest_attempt(tmp_path):
    store = QuizStore(str(tmp_path))
    recovered = store.add_question(Question(question="recovered", answer="A"))
    regressed = store.add_question(Question(question="regressed", answer="A"))
    _answer(store, recovered, correct=False)
    _answer(store, recovered, correct=True)
    _answer(store, regressed, correct=True)
    _answer(store, regressed, correct=False)

    states = {item["id"]: item["state"] for item in store.list_bank_questions()}
    assert states[recovered] == "correct"
    assert states[regressed] == "incorrect"


def test_partial_answer_is_not_a_wrong_answer(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A", concepts=["math"]))
    _answer(store, qid, correct=False, verdict="partial")

    assert store.get_wrong_answers() == []
    assert store.bank_overview()["partial"] == 1


def test_wrong_answer_book_drops_recovered_questions(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A"))
    _answer(store, qid, correct=False)
    assert len(store.get_wrong_answers()) == 1
    _answer(store, qid, correct=True)
    assert store.get_wrong_answers() == []


def test_bank_hides_answer_until_answered(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="secret", explanation="why"))

    item = store.list_bank_questions()[0]
    assert "answer" not in item
    assert "explanation" not in item

    _answer(store, qid, correct=False)
    answered = store.list_bank_questions()[0]
    assert answered["answer"] == "secret"
    assert answered["explanation"] == "why"
    assert answered["last_attempt"]["user_answer"] == "x"


def test_bank_filters_and_pagination(tmp_path):
    store = QuizStore(str(tmp_path))
    ids = [
        store.add_question(Question(
            type="short_answer", question=f"Q{index}", answer="A",
            source="course-a", concepts=["alpha"],
        ))
        for index in range(3)
    ]
    other = store.add_question(Question(
        type="single_choice", question="Other", answer="A",
        source="course-b", concepts=["beta"],
    ))
    _answer(store, ids[0], correct=False)
    store.set_bookmark(other)

    assert [item["id"] for item in store.list_bank_questions(state="incorrect")] == [ids[0]]
    assert [item["id"] for item in store.list_bank_questions(state="bookmarked")] == [other]
    assert store.count_bank_questions() == 4
    assert store.count_bank_questions(qtype="single_choice") == 1
    assert store.count_bank_questions(concept="alpha") == 3
    assert store.count_bank_questions(course="course-a") == 3
    assert store.count_bank_questions(query="Other") == 1
    assert len(store.list_bank_questions(limit=2, offset=2)) == 2
    assert len(store.list_bank_questions(limit=2, offset=3)) == 1


def test_bank_overview_counts(tmp_path):
    store = QuizStore(str(tmp_path))
    q1 = store.add_question(Question(type="short_answer", question="Q1", answer="A", concepts=["alpha"]))
    q2 = store.add_question(Question(type="short_answer", question="Q2", answer="A", concepts=["alpha", "beta"]))
    q3 = store.add_question(Question(type="short_answer", question="Q3", answer="A"))
    _answer(store, q1, correct=True)
    _answer(store, q2, correct=False, verdict="partial")
    _answer(store, q3, correct=False)
    store.set_bookmark(q1)

    overview = store.bank_overview()
    assert overview["total"] == 3
    assert overview["correct"] == 1
    assert overview["partial"] == 1
    assert overview["incorrect"] == 1
    assert overview["unanswered"] == 0
    assert overview["bookmarked"] == 1
    assert overview["by_type"] == {"short_answer": 3}
    assert overview["by_concept"][0] == {"concept": "alpha", "count": 2}


def test_bank_states_partition_every_question(tmp_path):
    """The four derived states must always add up to the bank total."""
    store = QuizStore(str(tmp_path))
    ids = [
        store.add_question(Question(question=f"Q{index}", answer="A", concepts=["alpha"]))
        for index in range(5)
    ]
    _answer(store, ids[0], correct=True)
    _answer(store, ids[1], correct=False, verdict="partial")
    _answer(store, ids[2], correct=False, verdict="incorrect")
    # wrong once, then answered correctly
    _answer(store, ids[3], correct=False)
    _answer(store, ids[3], correct=True)

    overview = store.bank_overview()
    states = ("unanswered", "correct", "partial", "incorrect")
    assert overview["total"] == 5
    assert sum(overview[key] for key in states) == overview["total"]

    counted = {key: 0 for key in states}
    for item in store.list_bank_questions(limit=50):
        counted[item["state"]] += 1
    assert counted == {key: overview[key] for key in states}


def test_bank_unknown_verdict_falls_into_the_wrong_bucket(tmp_path):
    """A grade that is neither correct nor partial must not become a row that no
    filter can reach. Simulates a future verdict written straight to the table."""
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A"))
    session = store.create_session([qid])
    store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=qid, user_answer="?", is_correct=False,
    ))
    conn = sqlite3.connect(store.db_path)
    conn.execute("UPDATE quiz_attempts SET verdict = 'skipped' WHERE question_id = ?", (qid,))
    conn.commit()
    conn.close()

    overview = store.bank_overview()
    assert overview["incorrect"] == 1
    assert (overview["unanswered"] + overview["correct"]
            + overview["partial"] + overview["incorrect"]) == 1
    assert [item["state"] for item in store.list_bank_questions()] == ["incorrect"]
    assert [item["id"] for item in store.list_bank_questions(state="incorrect")] == [qid]
    assert [entry["question_id"] for entry in store.get_wrong_answers()] == [qid]


def test_set_bookmark_reports_missing_question(tmp_path):
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A"))

    assert store.set_bookmark(qid) is True
    assert store.get_question(qid).bookmarked_at != ""
    assert store.set_bookmark(qid, False) is True
    assert store.get_question(qid).bookmarked_at == ""
    assert store.set_bookmark(9999) is False


def test_bank_backup_round_trip_keeps_bookmarks_and_sets(tmp_path):
    """D7: bookmarks and named sets live only in these tables, so a dump must
    carry them and a restore must put them back."""
    store = QuizStore(str(tmp_path))
    qid = store.add_question(Question(question="Q1", answer="A", concepts=["c"]))
    session = store.create_session([qid])
    store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=qid, user_answer="x",
        is_correct=False, verdict="incorrect",
    ))
    store.set_bookmark(qid)
    store.create_question_set("我的错题集", [qid])

    dump = store.dump_bank()
    assert [row["id"] for row in dump["questions"]] == [qid]
    assert dump["question_set_items"][0]["question_id"] == qid

    restored = QuizStore(str(tmp_path / "restored"))
    counts = restored.restore_bank(dump)
    assert counts["questions"] == 1
    assert restored.get_question(qid).bookmarked_at != ""
    assert [entry["name"] for entry in restored.list_question_sets()] == ["我的错题集"]
    assert restored.get_question_set(1)["question_ids"] == [qid]
    assert [entry["question_id"] for entry in restored.get_wrong_answers()] == [qid]

    # A restore replaces the bank; it is not a merge (see store.restore_bank).
    restored.add_question(Question(question="本地新增的题", answer="B"))
    assert restored.count_bank_questions() == 2
    restored.restore_bank(dump)
    assert restored.count_bank_questions() == 1


def test_restore_bank_rejects_a_malformed_dump(tmp_path):
    store = QuizStore(str(tmp_path))
    with pytest.raises(ValueError):
        store.restore_bank({"questions": []})


# --- S6: 搜现成的题（web question extraction） ---

def _web_sources():
    return [{
        "source_type": "web", "source_id": "snap-1", "title": "某课程练习",
        "url": "https://example.com/quiz", "snapshot_id": "snap-1",
    }]


def test_extract_questions_marks_third_party_and_keeps_web_attribution(tmp_path, scripted_provider):
    payload = json.dumps([{
        "type": "single_choice",
        "question": "Dijkstra 算法采用什么策略？",
        "options": ["A. 分治法", "B. 贪心策略"],
        "answer": "B",
        "explanation": "原文给出的答案。",
        "concepts": ["Dijkstra 算法"],
        "difficulty": "easy",
        "source_ids": ["S1"],
    }], ensure_ascii=False)
    scripted_provider.queue(payload)

    questions = QuestionGenerator(str(tmp_path), scripted_provider).extract_questions_from_web_evidence(
        "[Web source 1: 某课程练习]\n第 1 题：Dijkstra 采用什么策略？", _web_sources(), count=5,
    )

    assert len(questions) == 1
    assert questions[0].attribution_kind == "web"
    # D9: the question text belongs to the page, and export must be able to tell.
    assert questions[0].sources[0]["third_party"] is True
    assert questions[0].sources[0]["snapshot_id"] == "snap-1"
    assert "只提取" in scripted_provider.last_messages()[0]["content"]


def test_extract_questions_returns_nothing_when_the_page_has_none(tmp_path, scripted_provider):
    scripted_provider.queue("[]")
    questions = QuestionGenerator(str(tmp_path), scripted_provider).extract_questions_from_web_evidence(
        "只有知识点的页面", _web_sources(), count=5,
    )
    assert questions == []


def test_extract_questions_ignores_unparseable_output(tmp_path, scripted_provider):
    scripted_provider.queue("这不是 JSON")
    questions = QuestionGenerator(str(tmp_path), scripted_provider).extract_questions_from_web_evidence(
        "正文", _web_sources(), count=5,
    )
    assert questions == []


# --- Evaluator tests ---

def test_evaluator_choice_correct():
    q = Question(type="single_choice", question="Q", answer="B")
    ev = QuizEvaluator()
    correct, feedback = ev.evaluate(q, "B")
    assert correct is True
    assert "正确" in feedback


def test_evaluator_choice_wrong():
    q = Question(type="single_choice", question="Q", answer="B", explanation="Because")
    ev = QuizEvaluator()
    correct, feedback = ev.evaluate(q, "A")
    assert correct is False
    assert "B" in feedback
    assert "Because" not in feedback, "解析由 explanation 字段单独展示，不能在 feedback 里重复"


def test_evaluator_choice_normalization():
    q = Question(type="single_choice", question="Q", answer="B")
    ev = QuizEvaluator()
    # Lowercase should be normalized
    correct, _ = ev.evaluate(q, "b")
    assert correct is True
    # Wave A3: "Dijkstra 算法" must NOT match letter "D"
    q_d = Question(type="single_choice", question="Q", answer="D")
    wrong, _ = ev.evaluate(q_d, "Dijkstra 算法")
    assert wrong is False
    assert ev.evaluate(q, "选 B")[0] is True
    assert ev.evaluate(q, "B. 贪心策略")[0] is True


def test_evaluator_short_answer_no_llm_rejects_single_char_partial():
    q = Question(type="short_answer", question="Q", answer="光合作用的主要产物是葡萄糖")
    ev = QuizEvaluator(llm_provider=None)
    correct, _fb, verdict = ev.evaluate_with_verdict(q, "的")
    assert correct is False
    assert verdict == "incorrect"


def test_evaluator_true_false_true():
    q = Question(type="true_false", question="Q", answer="true")
    ev = QuizEvaluator()
    correct, _ = ev.evaluate(q, "true")
    assert correct is True


def test_evaluator_true_false_chinese():
    q = Question(type="true_false", question="Q", answer="true")
    ev = QuizEvaluator()
    correct, _ = ev.evaluate(q, "对")
    assert correct is True

    correct, _ = ev.evaluate(q, "错")
    assert correct is False


def test_evaluator_true_false_false():
    q = Question(type="true_false", question="Q", answer="false")
    ev = QuizEvaluator()
    correct, _ = ev.evaluate(q, "false")
    assert correct is True


def test_evaluator_short_answer_no_llm():
    q = Question(type="short_answer", question="Q", answer="Dijkstra")
    ev = QuizEvaluator(llm_provider=None)
    correct, feedback = ev.evaluate(q, "Dijkstra")
    assert correct is True

    correct, feedback = ev.evaluate(q, "BFS")
    assert correct is False


def test_evaluator_short_answer_with_mock_llm():
    """Test short answer grading with a mock LLM provider."""
    provider = ScriptedProvider(['{"is_correct": true, "feedback": "Correct!"}'])

    q = Question(type="short_answer", question="What algo?", answer="Dijkstra")
    ev = QuizEvaluator(llm_provider=provider)
    correct, feedback = ev.evaluate(q, "Dijkstra algorithm")
    assert correct is True
    assert "Correct" in feedback


def test_evaluator_three_state_verdict_partial():
    """Partial short answers get verdict=partial while is_correct stays False."""
    # 同一个 evaluator 批改两次（evaluate_with_verdict 与 evaluate），各消耗一轮。
    provider = ScriptedProvider(['{"verdict": "partial", "feedback": "提到要点但缺少推导"}'] * 2)

    q = Question(type="short_answer", question="Q?", answer="A")
    ev = QuizEvaluator(llm_provider=provider)
    correct, feedback, verdict = ev.evaluate_with_verdict(q, "基本答对但漏了")
    assert correct is False
    assert verdict == "partial"
    assert "缺少推导" in feedback

    # evaluate() keeps the two-value contract for existing callers.
    correct, feedback = ev.evaluate(q, "基本答对但漏了")
    assert correct is False


def test_evaluator_verdict_backward_compatible_old_format():
    """Old two-state grading output (is_correct only) still parses."""
    provider = ScriptedProvider(['{"is_correct": false, "feedback": "错误"}'])

    q = Question(type="short_answer", question="Q?", answer="A")
    ev = QuizEvaluator(llm_provider=provider)
    correct, _feedback, verdict = ev.evaluate_with_verdict(q, "B")
    assert correct is False
    assert verdict == "incorrect"


def test_evaluator_choice_verdict_derived():
    q = Question(type="single_choice", question="Q", answer="B", options=["A", "B"])
    ev = QuizEvaluator(llm_provider=None)
    correct, _feedback, verdict = ev.evaluate_with_verdict(q, "A")
    assert correct is False
    assert verdict == "incorrect"
    correct, _feedback, verdict = ev.evaluate_with_verdict(q, "B")
    assert correct is True
    assert verdict == "correct"


# --- Review tests ---

def test_wrong_answer_book_empty(tmp_path):
    store = QuizStore(str(tmp_path))
    reviewer = QuizReviewer(store)
    entries = reviewer.get_wrong_answer_book()
    assert entries == []


def test_wrong_answer_book_formatting(tmp_path):
    store = QuizStore(str(tmp_path))
    reviewer = QuizReviewer(store)
    text = reviewer.format_wrong_answer_book([])
    assert "暂无错题" in text


def test_weakness_analysis_empty(tmp_path):
    store = QuizStore(str(tmp_path))
    reviewer = QuizReviewer(store)
    analysis = reviewer.get_weakness_analysis()
    assert analysis == []


def test_weakness_analysis_formatting(tmp_path):
    store = QuizStore(str(tmp_path))
    reviewer = QuizReviewer(store)
    text = reviewer.format_weakness_analysis([])
    assert "暂无" in text


# --- Generator tests ---

def test_generator_parses_json():
    from quiz.generator import _parse_json_from_llm

    raw = '[{"type": "single_choice", "question": "Q", "answer": "A"}]'
    result = _parse_json_from_llm(raw)
    assert len(result) == 1
    assert result[0]["type"] == "single_choice"


def test_generator_parses_markdown_fenced():
    from quiz.generator import _parse_json_from_llm

    raw = '```json\n[{"type": "true_false", "question": "Q", "answer": "true"}]\n```'
    result = _parse_json_from_llm(raw)
    assert len(result) == 1


def test_generator_handles_no_json():
    from quiz.generator import _parse_json_from_llm
    assert _parse_json_from_llm("no json here") == []


def test_generator_handles_invalid_json():
    from quiz.generator import _parse_json_from_llm
    assert _parse_json_from_llm("[invalid json") == []


def test_generator_handles_multiple_arrays():
    from quiz.generator import _parse_json_from_llm

    # LLM returns two separate arrays
    raw = '[]\n[]'
    assert _parse_json_from_llm(raw) == []

    # LLM returns valid array followed by extra text
    raw = '[{"type": "single_choice", "question": "Q", "answer": "A"}]\nextra'
    result = _parse_json_from_llm(raw)
    assert len(result) == 1


def test_generator_handles_trailing_commas():
    from quiz.generator import _parse_json_from_llm

    raw = '[{"type": "single_choice", "question": "Q", "answer": "A",},]'
    result = _parse_json_from_llm(raw)
    assert len(result) == 1


def test_generator_handles_nested_brackets():
    from quiz.generator import _parse_json_from_llm

    raw = '[{"type": "single_choice", "options": ["A", "B"], "question": "Q", "answer": "A"}]'
    result = _parse_json_from_llm(raw)
    assert len(result) == 1
    assert result[0]["options"] == ["A", "B"]


def test_generator_validate_question():
    from quiz.generator import _validate_question

    assert _validate_question({"type": "single_choice", "question": "Q", "answer": "A"})
    assert not _validate_question({"type": "single_choice", "question": "Q"})  # missing answer
    assert not _validate_question({"type": "bad", "question": "Q", "answer": "A"})
    assert not _validate_question({})


def test_generator_from_chunks_mock():
    """Test question generation with mock LLM."""
    provider = ScriptedProvider([json.dumps([{
            "type": "single_choice",
            "question": "Test Q?",
            "options": ["A. 1", "B. 2", "C. 3", "D. 4"],
            "answer": "B",
            "explanation": "Because",
            "concepts": ["test"],
            "difficulty": "easy",
        }])])

    from quiz.generator import QuestionGenerator
    gen = QuestionGenerator(str("/tmp"), provider)
    chunks = [{"text": "some content", "source": "test.md"}]
    questions = gen.generate_from_chunks(chunks, count=1)
    assert len(questions) == 1
    assert questions[0].question == "Test Q?"
    assert questions[0].answer in {"A", "B", "C", "D"}
    assert f"{questions[0].answer}. 2" in questions[0].options
    assert questions[0].attribution_kind == "local_extension"
    assert questions[0].sources[0]["title"] == "test.md"


def test_rebalance_single_choice_eliminates_b_bias_and_keeps_answer_mapping():
    from quiz.generator import rebalance_single_choice

    counts = {"A": 0, "B": 0, "C": 0, "D": 0}
    for i in range(60):
        opts = [f"A. 干扰项一-{i}", f"B. 正确核心结论-{i}", f"C. 干扰项二-{i}", f"D. 干扰项三-{i}"]
        new_opts, new_ans = rebalance_single_choice(f"第 {i} 道关于算法与系统的题目？", opts, "B", "因为核心结论成立。")
        assert len(new_opts) == 4
        assert new_ans in counts
        assert f"{new_ans}. 正确核心结论-{i}" in new_opts
        counts[new_ans] += 1

    # Every option letter should appear cleanly instead of piling onto B.
    for letter, count in counts.items():
        assert count >= 6, f"Expected balanced distribution, got {counts}"


def test_rebalance_single_choice_preserves_self_referential_and_letter_explained_items():
    from quiz.generator import rebalance_single_choice

    self_ref = ["A. 条件一", "B. 条件二", "C. A 和 B 都成立", "D. 以上都不对"]
    opts1, ans1 = rebalance_single_choice("测试题一", self_ref, "D")
    assert opts1 == self_ref
    assert ans1 == "D"

    normal = ["A. 甲", "B. 乙", "C. 丙", "D. 丁"]
    opts2, ans2 = rebalance_single_choice("测试题二", normal, "B", explanation="因此本题应选 B。")
    assert opts2 == normal
    assert ans2 == "B"


def test_generator_dedupes_mirrored_chunks_and_near_duplicate_stems():
    payload = json.dumps([
        {
            "type": "single_choice",
            "question": "Dijkstra 算法为什么要求边权非负？",
            "options": ["A. 防止环", "B. 保持贪心定型单调性", "C. 减少内存", "D. 加速建图"],
            "answer": "B",
            "explanation": "非负权保证贪心定型成立。",
            "source_ids": ["S1"],
        },
        {
            "type": "single_choice",
            "question": "Dijkstra 算法为什么要求边权非负呢？",
            "options": ["A. 防止环", "B. 保持贪心定型单调性", "C. 减少内存", "D. 加速建图"],
            "answer": "B",
            "explanation": "重复题干应被过滤。",
            "source_ids": ["S1"],
        },
        {
            "type": "true_false",
            "question": "Bellman-Ford 可以检测负权环。",
            "answer": "true",
            "explanation": "原文明确支持负权边与负环检测。",
            "source_ids": ["S2"],
        },
    ], ensure_ascii=False)
    provider = ScriptedProvider([payload])
    gen = QuestionGenerator("/tmp", provider)
    chunks = [
        {"chunk_id": "c1", "document_id": "d1", "source": "course/algo/dijkstra.md", "text": "Dijkstra 要求边权非负。"},
        {"chunk_id": "c1_mirror", "document_id": "d2", "source": "obsidian/raw/algo/dijkstra.md", "text": "Dijkstra  要求边权非负。"},
        {"chunk_id": "c2", "document_id": "d3", "source": "course/algo/bellman.md", "text": "Bellman-Ford 支持负权边与负环检测。"},
    ]
    questions = gen.generate_from_chunks(chunks, count=3)

    # Identical mirrored chunk should only appear once in prompt material.
    prompt = provider.last_messages()[-1]["content"]
    assert prompt.count("Dijkstra 要求边权非负。") == 1
    assert "Bellman-Ford 支持负权边与负环检测。" in prompt
    # Near-duplicate stem filtered out, keeping 2 distinct questions.
    assert len(questions) == 2
    assert {q.type for q in questions} == {"single_choice", "true_false"}


def test_generator_uses_selected_source_ids():
    provider = ScriptedProvider([json.dumps([{
            "type": "true_false",
            "question": "Q?",
            "answer": "true",
            "source_ids": ["S2"],
        }])])

    from quiz.generator import QuestionGenerator
    gen = QuestionGenerator(str("/tmp"), provider)
    questions = gen.generate_from_chunks([
        {"text": "first", "source": "first.md", "chunk_id": "c1"},
        {"text": "second", "source": "second.md", "chunk_id": "c2"},
    ], count=1)
    assert questions[0].sources[0]["source_id"] == "c2"
    assert questions[0].sources[0]["title"] == "second.md"


def test_generator_repairs_invalid_model_output_once():
    provider = ScriptedProvider(["not json", json.dumps([{
        "type": "true_false", "question": "Q?", "answer": "true",
    }])])

    from quiz.generator import QuestionGenerator
    questions = QuestionGenerator(str("/tmp"), provider).generate_from_chunks([
        {"text": "source material", "source": "lesson.md"},
    ], count=1)

    assert provider.call_count == 2
    assert len(questions) == 1


def test_generator_fuzzy_matches_langchian_to_local_document(monkeypatch):
    provider = ScriptedProvider([json.dumps([{
        "type": "true_false", "question": "LangChain uses runnables?", "answer": "true",
    }])])

    monkeypatch.setattr("quiz.generator.search_index", lambda *args, **kwargs: [])
    monkeypatch.setattr("service.kb_service.KBService.list_documents", lambda self, collection="all": {
        "ok": True,
        "documents": [{
            "document_id": "doc-langchain", "title": "LangChain 基础", "course": "LangChain",
            "source": "langchain.md", "collection": "material",
        }],
    })
    monkeypatch.setattr("service.kb_service.KBService.get_document", lambda self, document_id: {
        "ok": True,
        "document": {"document_id": document_id},
        "sections": [{"chunk_id": "chunk-1", "heading": "Runnable", "text": "LangChain uses Runnable abstractions."}],
    })

    from quiz.generator import QuestionGenerator
    generator = QuestionGenerator(str("/tmp"), provider)
    questions = generator.generate_from_query("langchian", count=1)

    assert len(questions) == 1
    assert generator.resolved_query == "LangChain 基础"
    assert questions[0].sources[0]["document_id"] == "doc-langchain"


# --- Tool integration tests ---

def test_question_generate_tool_no_llm(tmp_path, monkeypatch):
    from tools.quiz_tools import question_generate

    # Without config or knowledge base, should fail gracefully
    result = question_generate(query="test", workspace=str(tmp_path))
    assert not result.ok


def test_quiz_start_empty(tmp_path):
    from tools.quiz_tools import quiz_start

    result = quiz_start(workspace=str(tmp_path))
    assert not result.ok
    assert "为空" in result.content or "empty" in result.content.lower()


def test_quiz_submit_invalid_session(tmp_path):
    from tools.quiz_tools import quiz_submit

    result = quiz_submit(session_id=999, question_id=1, answer="A", workspace=str(tmp_path))
    assert not result.ok
    assert "不存在" in result.content
