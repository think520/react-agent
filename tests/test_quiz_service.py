"""Tests for QuizService — service layer for question generation, quiz sessions, and review."""

import json

import pytest

from quiz.store import QuizStore
from quiz.schema import Question, QuizSession, QuizAttempt
from rag.sqlite_store import KBSQLiteStore, make_chunk_row
from service.quiz_service import QuizService
from tests.llm_fake import ScriptedProvider


@pytest.fixture
def workspace(tmp_path):
    return str(tmp_path)


@pytest.fixture
def svc(workspace):
    return QuizService(workspace)


@pytest.fixture
def store(workspace):
    return QuizStore(workspace)


def _make_question(store, qid=None, qtype="single_choice", concepts=None):
    q = Question(
        type=qtype,
        question="What is 1+1?",
        options=["A. 1", "B. 2", "C. 3"] if qtype == "single_choice" else [],
        answer="B" if qtype == "single_choice" else "true",
        explanation="Basic math",
        concepts=concepts or ["math"],
        difficulty="easy",
    )
    if qid:
        q.id = qid
    else:
        q.id = store.add_question(q)
    return q


# --- generate_questions ---

def test_generate_questions_no_llm(svc, monkeypatch):
    """Without LLM, should return error."""
    def unavailable(_config=None):
        raise RuntimeError("not configured")

    monkeypatch.setattr("service.quiz_service._get_llm_provider", unavailable)
    result = svc.generate_questions("test topic")
    assert not result["ok"]
    assert "LLM" in result["error"]


def test_generate_questions_from_confirmed_web_evidence(svc, monkeypatch):
    provider = ScriptedProvider(['[{"type":"true_false","question":"网页证据是否可追溯？","answer":"true","explanation":"来源包含快照。","concepts":["来源"],"difficulty":"easy","source_ids":["S1"]}]'])

    monkeypatch.setattr("service.quiz_service._get_llm_provider", lambda config=None: provider)
    monkeypatch.setattr("service.research_service.ResearchService.evidence", lambda self, research_id: {
        "content": "[Web source 1: Official guide]\n网页证据包含访问时间和快照。",
        "sources": [{
            "source_type": "web", "source_id": "snapshot-1", "snapshot_id": "snapshot-1",
            "title": "Official guide", "url": "https://example.com/guide", "domain": "example.com",
            "accessed_at": "2026-07-14T00:00:00Z", "reader": "direct",
        }],
    })

    result = svc.generate_questions("网页证据", web_research_id="research-1", count=1)

    assert result["ok"] is True
    assert result["questions"][0]["attribution"]["kind"] == "web"
    assert result["questions"][0]["attribution"]["sources"][0]["snapshot_id"] == "snapshot-1"
    # 恰好一次模型调用：重试 / 回退行为一变就会在这里显形（以前 * 4 会把多出的调用吞掉）。
    assert provider.call_count == 1, provider.call_count


def test_generate_questions_requests_web_consent_when_local_evidence_is_missing(svc, monkeypatch):
    class Generator:
        failure_kind = "no_evidence"
        resolved_query = "LangChain"

        def __init__(self, *_args, **_kwargs):
            pass

        def generate_from_query(self, *_args, **_kwargs):
            return []

    monkeypatch.setattr("service.quiz_service._get_llm_provider", lambda config=None: object())
    monkeypatch.setattr("service.quiz_service.QuestionGenerator", Generator)

    result = svc.generate_questions("langchian", count=1, search_permission="ask")

    assert result["ok"] is True
    assert result["status"] == "web_consent_required"
    assert result["query"] == "LangChain"
    assert result["suggested_query"] == "LangChain"


def _patch_llm(monkeypatch, provider):
    import service.quiz_service as quiz_service_module

    monkeypatch.setattr(quiz_service_module, "_get_llm_provider", lambda config=None: provider)


class _FakeResearch:
    """Stands in for ResearchService: one immutable snapshot, no new search."""

    def __init__(self, workspace):
        self.workspace = workspace

    def evidence(self, research_id):
        return {
            "content": "[Web source 1: 某课程练习]\n第 1 题：Dijkstra 采用什么策略？",
            "sources": [{
                "source_type": "web", "source_id": "snap-1", "title": "某课程练习",
                "url": "https://example.com/quiz", "snapshot_id": "snap-1",
            }],
        }

    def auto_research(self, *args, **kwargs):
        raise AssertionError("a research id was given; no new search may start")


def test_search_mode_extracts_web_questions_and_never_authors(tmp_path, monkeypatch, scripted_provider):
    """S6 / D9: mode="search" reads existing questions instead of writing new ones."""
    import service.research_service as research_module
    from quiz.generator import QuestionGenerator
    from quiz.store import QuizStore
    from service.quiz_service import QuizService

    scripted_provider.queue(json.dumps([{
        "type": "single_choice",
        "question": "Dijkstra 算法采用什么策略？",
        "options": ["A. 分治法", "B. 贪心策略"],
        "answer": "B",
        "concepts": ["Dijkstra 算法"],
        "difficulty": "easy",
        "source_ids": ["S1"],
    }], ensure_ascii=False))
    _patch_llm(monkeypatch, scripted_provider)
    monkeypatch.setattr(research_module, "ResearchService", _FakeResearch)

    def no_authoring(self, *args, **kwargs):
        raise AssertionError("search mode must not call generate_from_query")

    monkeypatch.setattr(QuestionGenerator, "generate_from_query", no_authoring)

    result = QuizService(str(tmp_path)).generate_questions(
        "RAG 练习题", mode="search", web_research_id="r1", memory_enabled=False,
    )

    assert result["ok"], result
    assert result["mode"] == "search"
    assert result["count"] == 1
    stored = QuizStore(str(tmp_path)).get_question(result["question_ids"][0])
    assert stored.attribution_kind == "web"
    assert stored.sources[0]["third_party"] is True


def test_search_mode_asks_for_web_consent_before_searching(tmp_path, monkeypatch, scripted_provider):
    import service.research_service as research_module
    from service.quiz_service import QuizService

    _patch_llm(monkeypatch, scripted_provider)
    monkeypatch.setattr(research_module, "ResearchService", _FakeResearch)

    result = QuizService(str(tmp_path)).generate_questions(
        "RAG 练习题", mode="search", search_permission="ask", memory_enabled=False,
    )

    assert result["status"] == "web_consent_required"
    assert "搜现成" in result["reason"]


def test_search_mode_reports_a_page_without_questions(tmp_path, monkeypatch, scripted_provider):
    import service.research_service as research_module
    from service.quiz_service import QuizService

    scripted_provider.queue("[]")
    _patch_llm(monkeypatch, scripted_provider)
    monkeypatch.setattr(research_module, "ResearchService", _FakeResearch)

    result = QuizService(str(tmp_path)).generate_questions(
        "RAG 练习题", mode="search", web_research_id="r1", memory_enabled=False,
    )

    assert not result["ok"]
    assert result["code"] == "no_web_questions"
    assert "没有找到现成的题目" in result["error"]


# --- start_quiz ---

def test_start_quiz_empty(store, svc):
    """No questions in store and no LLM → error."""
    result = svc.start_quiz(count=3)
    assert not result["ok"]
    assert "题库为空" in result["error"]


def test_start_quiz_with_existing_questions(store, svc):
    _make_question(store, qtype="single_choice")
    _make_question(store, qtype="true_false")

    result = svc.start_quiz(count=2)
    assert result["ok"]
    assert result["session_id"] is not None
    assert len(result["question_ids"]) == 2
    assert len(result["questions"]) == 2
    # Questions should not contain answers
    for q in result["questions"]:
        assert "id" in q
        assert "type" in q
        assert "question" in q
        assert "attribution" in q


def test_start_quiz_uses_only_requested_question_ids(store, svc):
    first = _make_question(store, qtype="single_choice")
    second = _make_question(store, qtype="true_false")
    _make_question(store, qtype="short_answer")

    result = svc.start_quiz(count=5, question_ids=[second.id, first.id])

    assert result["ok"]
    assert result["question_ids"] == [second.id, first.id]
    assert [item["id"] for item in result["questions"]] == [second.id, first.id]


def test_start_quiz_with_type_filter(store, svc):
    _make_question(store, qtype="single_choice")
    _make_question(store, qtype="true_false")

    result = svc.start_quiz(count=2, question_type="single_choice")
    assert result["ok"]
    assert len(result["questions"]) == 1
    assert result["questions"][0]["type"] == "single_choice"


# --- submit_answer ---

def test_submit_answer_correct(store, svc):
    q = _make_question(store, qtype="single_choice")
    session = store.create_session([q.id])

    result = svc.submit_answer(session.id, q.id, "B")
    assert result["ok"]
    assert result["is_correct"] is True
    assert "feedback" in result
    assert result["correct_answer"] == "B"
    assert result["progress"]["completed"] is True
    assert result["session_completed"] is True
    assert result["concepts"] == ["math"]
    assert result["mastery_changes"]


def test_submit_answer_wrong(store, svc):
    q = _make_question(store, qtype="single_choice")
    session = store.create_session([q.id])

    result = svc.submit_answer(session.id, q.id, "A")
    assert result["ok"]
    assert result["is_correct"] is False


def test_submit_answer_invalid_session(svc):
    result = svc.submit_answer(999, 1, "A")
    assert not result["ok"]
    assert "不存在" in result["error"]


def test_submit_answer_invalid_question(store, svc):
    session = store.create_session([1])
    result = svc.submit_answer(session.id, 999, "A")
    assert not result["ok"]
    assert "不存在" in result["error"]


def test_submit_answer_question_not_in_session(store, svc):
    q1 = _make_question(store, qtype="single_choice")
    q2 = _make_question(store, qtype="single_choice")
    session = store.create_session([q1.id])

    result = svc.submit_answer(session.id, q2.id, "B")
    assert not result["ok"]
    assert "不属于" in result["error"]


def test_session_state_and_abandon(store, svc):
    q1 = _make_question(store)
    q2 = _make_question(store)
    session = store.create_session([q1.id, q2.id])
    store.record_attempt(QuizAttempt(
        session_id=session.id,
        question_id=q1.id,
        user_answer="B",
        is_correct=True,
    ))

    state = svc.get_session_state(session.id)
    assert state["ok"]
    assert state["progress"] == {
        "answered": 1,
        "total": 2,
        "correct": 1,
        # W1 E15：三态分开数（partial 既不算答对、也不进错题本）。
        "partial": 0,
        "wrong": 0,
        "current_index": 1,
        "completed": False,
    }
    assert state["attempts"][0]["question_id"] == q1.id

    abandoned = svc.abandon_session(session.id)
    assert abandoned["status"] == "abandoned"
    assert svc.list_active_sessions()["sessions"] == []


# --- get_wrong_answer_book ---

def test_get_wrong_answer_book_empty(svc):
    result = svc.get_wrong_answer_book()
    assert result["ok"]
    assert result["entries"] == []


def test_get_wrong_answer_book_with_data(store, svc):
    q = _make_question(store, qtype="single_choice")
    session = store.create_session([q.id])
    attempt = QuizAttempt(
        session_id=session.id, question_id=q.id,
        user_answer="A", is_correct=False, feedback="wrong",
    )
    store.record_attempt(attempt)

    result = svc.get_wrong_answer_book()
    assert result["ok"]
    assert len(result["entries"]) == 1


def test_wrong_answer_variant_uses_original_question_and_user_answer(store, svc, workspace, monkeypatch):
    kb = KBSQLiteStore(workspace)
    kb.init_db()
    kb.upsert_document("doc1", "lesson.md", "hash", title="算法课")
    kb.insert_chunks([make_chunk_row(
        "chunk1", "doc1", "lesson.md", 0,
        "Dijkstra 算法每次选择当前距离最小的未访问节点，属于贪心策略。",
    )])
    kb.close()

    question = Question(
        type="single_choice",
        question="Dijkstra 使用哪种策略？",
        options=["A. 分治", "B. 贪心"],
        answer="B",
        explanation="每次选择当前距离最小的节点。",
        concepts=["Dijkstra", "贪心算法"],
        sources=[{
            "source_type": "local", "source_id": "chunk1", "title": "算法课",
            "document_id": "doc1", "chunk_id": "chunk1",
        }],
    )
    question.id = store.add_question(question)
    session = store.create_session([question.id])
    attempt_id = store.record_attempt(QuizAttempt(
        session_id=session.id,
        question_id=question.id,
        user_answer="A",
        is_correct=False,
    ))

    llm = ScriptedProvider(['[{"type":"single_choice","question":"在最短路计算中，每一步优先处理哪个节点？","options":["A. 当前距离最小的未访问节点","B. 编号最大的节点"],"answer":"A","explanation":"这是贪心选择。","concepts":["Dijkstra","贪心算法"],"difficulty":"medium","source_ids":["S1"]}]'])
    monkeypatch.setattr("service.quiz_service._get_llm_provider", lambda config=None: llm)
    result = svc.generate_wrong_answer_variant(attempt_id)

    assert result["ok"] is True
    assert result["reason"] == "evidence_used", result
    assert result["question"]["question"] != question.question
    assert "用户错误答案：A" in llm.requests[0]["messages"][-1]["content"]
    assert "Dijkstra 使用哪种策略" in llm.requests[0]["messages"][-1]["content"]
    saved = store.get_question(result["question_id"])
    assert saved.sources[0]["chunk_id"] == "chunk1"
    # 恰好一次模型调用：重试 / 回退行为一变就会在这里显形（以前 * 4 会把多出的调用吞掉）。
    assert llm.call_count == 1, llm.call_count


def test_wrong_answer_variant_falls_back_to_concept_regen_without_chunks(store, svc, workspace, monkeypatch):
    """Wrong-answer variant without chunk evidence must not dead-end: fall back
    to a concept-based question instead of returning evidence_missing."""
    # 库里有可检索资料（供按概念重新出题检索），但原题来源是网页快照（无 chunk_id）
    kb = KBSQLiteStore(workspace)
    kb.init_db()
    kb.upsert_document("doc-lib", "lesson.md", "hash", title="算法课")
    kb.insert_chunks([make_chunk_row(
        "lib-chunk-1", "doc-lib", "lesson.md", 0,
        "Dijkstra 算法用于求解非负权图中的单源最短路径问题，属于贪心策略。",
    )])
    kb.close()

    question = Question(
        type="single_choice",
        question="Dijkstra 使用哪种策略？",
        options=["A. 分治", "B. 贪心"],
        answer="B",
        explanation="每次选择当前距离最小的节点。",
        concepts=["Dijkstra", "贪心算法"],
        sources=[{  # web-style source: no chunk_id
            "source_type": "web", "source_id": "snap-1", "title": "网页证据",
            "url": "https://example.com", "snapshot_id": "snap-1",
        }],
    )
    question.id = store.add_question(question)
    session = store.create_session([question.id])
    attempt_id = store.record_attempt(QuizAttempt(
        session_id=session.id,
        question_id=question.id,
        user_answer="A",
        is_correct=False,
    ))

    provider = ScriptedProvider(['[{"type":"true_false","question":"Dijkstra 适合负权图吗？","options":[],"answer":"错误","explanation":"贪心失效","concepts":["Dijkstra"],"difficulty":"easy","source_ids":[]}]'])

    monkeypatch.setattr("service.quiz_service._get_llm_provider", lambda config=None: provider)
    result = svc.generate_wrong_answer_variant(attempt_id)

    assert result["ok"] is True
    assert result["mode"] == "concept_fallback"
    # W1 E3：这一条的归因是**证据缺失**（原题来源是网页快照、没有 chunk_id），
    # 与"有证据但生成失败"必须区分开。
    assert result["reason"] == "evidence_missing", result
    assert result["question"]["question"] != question.question
    # 恰好一次模型调用：重试 / 回退行为一变就会在这里显形（以前 * 4 会把多出的调用吞掉）。
    assert provider.call_count == 1, provider.call_count


def test_wrong_answer_variant_fallback_stays_scoped_to_original_document(store, svc, workspace, monkeypatch):
    """Wave A10 回归：变式生成失败走 concept_fallback 时，必须透传原题 document_ids，禁止跨学科漂移。"""
    kb = KBSQLiteStore(workspace)
    kb.init_db()
    kb.upsert_document("doc-calc", "calc/mvt.md", "h1", title="微分中值定理", course="高等数学")
    kb.insert_chunks([make_chunk_row(
        "c-mvt", "doc-calc", "calc/mvt.md", 0,
        "柯西中值定理要求两函数在闭区间连续、开区间可导且分母导数非零。",
    )])
    kb.upsert_document("doc-prob", "prob/bayes.md", "h2", title="朴素贝叶斯", course="概率论")
    kb.insert_chunks([make_chunk_row(
        "c-bayes", "doc-prob", "prob/bayes.md", 0,
        "拉普拉斯平滑用于在朴素贝叶斯中避免零概率问题。",
    )])
    kb.close()

    original = Question(
        type="single_choice",
        question="柯西中值定理对分母函数 g(x) 有何要求？",
        options=["A. 可积", "B. 开区间导数非零"],
        answer="B",
        explanation="分母导数不能为零。",
        concepts=["柯西中值定理"],
        sources=[{
            "source_type": "local", "source_id": "c-mvt", "title": "微分中值定理",
            "document_id": "doc-calc", "chunk_id": "c-mvt",
        }],
    )
    original.id = store.add_question(original)
    session = store.create_session([original.id])
    attempt_id = store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=original.id, user_answer="A", is_correct=False,
    ))

    # 前两次变式生成输出不可解析（触发重试后失败），第三次 concept_fallback 必须仅检索 doc-calc
    provider = ScriptedProvider([
        "not json 1",
        "not json 2",
        '[{"type":"true_false","question":"柯西中值定理要求 g\'(x) 在开区间内处处不为零。","options":[],"answer":"true","explanation":"定理前提。","concepts":["柯西中值定理"],"difficulty":"medium","source_ids":["S1"]}]',
    ])
    monkeypatch.setattr("service.quiz_service._get_llm_provider", lambda config=None: provider)

    result = svc.generate_wrong_answer_variant(attempt_id)
    assert result["ok"] is True, result
    assert result["mode"] == "concept_fallback"
    assert result["reason"] == "variant_failed"
    saved = store.get_question(result["question_id"])
    assert saved.sources and saved.sources[0]["document_id"] == "doc-calc"
    # 第三次调用喂给模型的材料中绝不能混入朴素贝叶斯
    fallback_prompt = provider.requests[2]["messages"][-1]["content"]
    assert "拉普拉斯平滑" not in fallback_prompt
    assert "柯西中值定理" in fallback_prompt


def test_wrong_answer_variant_replays_original_as_last_resort(store, svc, workspace, monkeypatch):
    """When neither chunks nor a concept-based regen produce a question, the
    original question is replayed so the review item is never a dead end."""
    question = Question(
        type="short_answer",
        question="为什么负权边会破坏 Dijkstra？",
        answer="贪心选择失效",
        concepts=["Dijkstra"],
        sources=[],
    )
    question.id = store.add_question(question)
    session = store.create_session([question.id])
    attempt_id = store.record_attempt(QuizAttempt(
        session_id=session.id,
        question_id=question.id,
        user_answer="不知道",
        is_correct=False,
    ))

    # 原题没有 chunk、空工作区里概念回退也检索不到任何资料：两级回退都在调用模型**之前**
    # 就放弃了，所以模型一次都不会被调用（2026-11-11 迁移时用调用计数核实；旧注释写的
    # 「模型返回坏 JSON 导致失败」并不是这条用例实际走的路径）。
    provider = ScriptedProvider(["not json"])

    monkeypatch.setattr("service.quiz_service._get_llm_provider", lambda config=None: provider)
    result = svc.generate_wrong_answer_variant(attempt_id)

    assert result["ok"] is True
    assert result["mode"] == "replay"
    assert result["question_id"] == question.id
    # 调用次数钉死：回退链若改成先调模型，这里会显形。
    assert provider.call_count == 0, provider.call_count


def test_wrong_answer_variant_replays_when_no_provider_is_configured(store, svc, monkeypatch):
    """W1 E3：**没有配置模型时也不能死路** —— 三级回退的最后一级（原题重练）必须先跑到。

    旧代码在进入回退链**之前**就 return «provider_unconfigured»，于是那句注释
    "仍失败则原题重练，避免错题永远无法进入复习"在未配置模型时根本不成立：
    用户点"生成变式题"只会看到一句错误，这一轮复习就此断头。
    """
    question = Question(
        type="short_answer",
        question="为什么负权边会破坏 Dijkstra？",
        answer="贪心选择失效",
        concepts=["Dijkstra"],
        sources=[],
    )
    question.id = store.add_question(question)
    session = store.create_session([question.id])
    attempt_id = store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=question.id,
        user_answer="不知道", is_correct=False, verdict="incorrect",
    ))

    def no_provider(config=None):
        raise RuntimeError("no provider configured")

    monkeypatch.setattr("service.quiz_service._get_llm_provider", no_provider)

    result = svc.generate_wrong_answer_variant(attempt_id)

    assert result["ok"] is True, result
    assert result["mode"] == "replay", result
    assert result["reason"] == "no_provider", result
    assert result["question_id"] == question.id, result


def test_variant_failure_is_not_reported_as_missing_evidence(store, svc, workspace, monkeypatch):
    """W1 E3：归因不能撒谎 —— 有 chunk 证据但**生成失败**，不能说成"证据已失效"。

    旧实现把变式生成的异常吞掉后静默降级到 concept_fallback，界面于是显示
    "原题证据已失效，已按同一概念重新出题" —— 真正的原因是模型输出不可用。
    """
    kb = KBSQLiteStore(workspace)
    kb.init_db()
    kb.upsert_document("doc1", "lesson.md", "hash", title="算法课")
    kb.insert_chunks([make_chunk_row(
        "chunk1", "doc1", "lesson.md", 0,
        "Dijkstra 算法每次选择当前距离最小的未访问节点，属于贪心策略。",
    )])
    kb.close()

    question = Question(
        type="single_choice",
        question="Dijkstra 使用哪种策略？",
        options=["A. 分治", "B. 贪心"],
        answer="B",
        concepts=["Dijkstra"],
        sources=[{
            "source_type": "local", "source_id": "chunk1", "title": "算法课",
            "document_id": "doc1", "chunk_id": "chunk1",
        }],
    )
    question.id = store.add_question(question)
    session = store.create_session([question.id])
    attempt_id = store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=question.id,
        user_answer="A", is_correct=False, verdict="incorrect",
    ))

    provider = ScriptedProvider(['[{"type":"true_false","question":"Dijkstra 适合负权图吗？","options":[],"answer":"错误","explanation":"负权会破坏贪心选择。","concepts":["Dijkstra"]}]'])

    monkeypatch.setattr("service.quiz_service._get_llm_provider", lambda config=None: provider)
    monkeypatch.setattr(
        "service.quiz_service.QuestionGenerator.generate_wrong_answer_variant",
        lambda self, *args, **kwargs: (_ for _ in ()).throw(RuntimeError("model output unusable")),
    )

    result = svc.generate_wrong_answer_variant(attempt_id)

    assert result["ok"] is True, result
    assert result["mode"] == "concept_fallback", result
    assert result["reason"] == "variant_failed", result
    # 恰好一次模型调用：重试 / 回退行为一变就会在这里显形（以前 * 4 会把多出的调用吞掉）。
    assert provider.call_count == 1, provider.call_count


# --- get_weakness_analysis ---
def test_get_weakness_analysis_empty(svc):
    result = svc.get_weakness_analysis()
    assert result["ok"]
    assert result["analysis"] == []


def test_get_weakness_analysis_with_data(store, svc):
    q = _make_question(store, qtype="single_choice", concepts=["OS"])
    session = store.create_session([q.id])
    attempt = QuizAttempt(
        session_id=session.id, question_id=q.id,
        user_answer="A", is_correct=False, feedback="wrong",
    )
    store.record_attempt(attempt)

    result = svc.get_weakness_analysis()
    assert result["ok"]
    assert len(result["analysis"]) >= 1



def test_weakness_analysis_excludes_concepts_answered_correctly_every_time(store, svc):
    """W1 E9：**全答对**的概念不该出现在「当前薄弱点」里。

    核对实测：旧 SQL **没有 WHERE**，于是每个被作答过的概念都被列出来，前端再配一句固定的
    兜底说明 —— "薄弱点"里混着从来没答错过的概念。它同时让顶部统计跟着虚高。
    """
    good = _make_question(store, qtype="single_choice", concepts=["全对的概念"])
    session = store.create_session([good.id])
    for _ in range(3):
        store.record_attempt(QuizAttempt(
            session_id=session.id, question_id=good.id,
            user_answer="A", is_correct=True, verdict="correct", feedback="ok",
        ))

    result = svc.get_weakness_analysis()

    assert result["ok"], result
    assert [item["concept"] for item in result["analysis"]] == [], result["analysis"]


def test_weakness_analysis_gives_a_real_reason_from_the_backend(store, svc):
    """薄弱原因必须**由后端算出来** —— 以前 UI 读的字段根本不存在，只能永远显示兜底句。"""
    weak = _make_question(store, qtype="single_choice", concepts=["真的薄弱"])
    session = store.create_session([weak.id])
    for _ in range(3):
        store.record_attempt(QuizAttempt(
            session_id=session.id, question_id=weak.id,
            user_answer="B", is_correct=False, verdict="incorrect", feedback="wrong",
        ))
    for _ in range(2):
        store.record_attempt(QuizAttempt(
            session_id=session.id, question_id=weak.id,
            user_answer="A", is_correct=True, verdict="correct", feedback="ok",
        ))

    analysis = svc.get_weakness_analysis()["analysis"]
    item = next(entry for entry in analysis if entry["concept"] == "真的薄弱")

    assert item["total_attempts"] == 5, item
    assert item["wrong_count"] == 3, item
    assert item["error_rate"] == 0.6, item
    assert "5 次" in item["reason"] and "3 次" in item["reason"], item
# --- get_stats ---

def test_get_stats_empty(svc):
    result = svc.get_stats()
    assert result["ok"]
    assert result["total"] == 0


def test_get_stats_with_data(store, svc):
    _make_question(store, qtype="single_choice")
    _make_question(store, qtype="true_false")

    result = svc.get_stats()
    assert result["ok"]
    assert result["total"] == 2
    assert result["counts"]["single_choice"] == 1
    assert result["counts"]["true_false"] == 1


# --- Data contract ---

def test_all_results_have_ok_field(svc, store):
    q = _make_question(store, qtype="single_choice")
    session = store.create_session([q.id])

    methods = [
        svc.get_stats(),
        svc.get_wrong_answer_book(),
        svc.get_weakness_analysis(),
        svc.start_quiz(count=1),
        svc.submit_answer(session.id, q.id, "B"),
    ]
    for r in methods:
        assert "ok" in r, f"Missing 'ok' in {r}"
