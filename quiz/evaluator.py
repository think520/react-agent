import logging
import re
import unicodedata

from core.llm_json import parse_llm_object

from .schema import Question

logger = logging.getLogger(__name__)

_CHOICE_ANSWER_RE = re.compile(
    r"^\s*(?:选\s*|答案[是为：:]\s*)?([A-H])(?:\s*[.．、,，)）:：]|\s*$)",
    re.IGNORECASE,
)

GRADING_SYSTEM_PROMPT = """你是一个严谨但公允的批改老师。请根据题目、参考答案、参考解析和学生答案评判简答题。

评分准则（考虑语义等价性与核心要点，不要求逐字一致）：
1. "correct"（完全正确）：覆盖参考答案/解析中的全部核心要点与关键前提，术语或等价表述准确，无事实性错误。允许同义替换、语序调整或更简洁的表达。
2. "partial"（部分正确）：方向与核心概念基本正确，但遗漏了关键前提条件、复杂度/公式中的重要项、或缺少多要点中的一部分；或者结论正确但解释存在局部不准确。
3. "incorrect"（错误）：核心结论错误、概念混淆、与参考答案/解析相悖、答非所问、空白或仅重复题干未给出有效作答。

校准示例（仅供掌握尺度，请勿照抄内容）：
- 示例 1（correct）：
  题目：为什么 Dijkstra 算法不能用于含负权边的图？
  参考答案：负权边会破坏贪心选择的单调性，已定型顶点的最短距离之后可能被更短路径更新。
  学生答案：因为一旦有负边，之后绕路可能比当前已知最短路更短，贪心定型就不成立了。
  输出：{"verdict": "correct", "feedback": "准确指出了负权边破坏贪心定型单调性的核心原因。"}

- 示例 2（partial）：
  题目：SQLite WAL 模式的主要优点是什么？
  参考答案：读写不互斥提升并发性能，且顺序写日志通常比 rollback journal 更快。
  学生答案：可以提高读写并发。
  输出：{"verdict": "partial", "feedback": "答对了提升读写并发这一要点，但缺少 WAL 通过顺序追加日志降低随机写开销、减少读写互斥的完整说明。"}

- 示例 3（incorrect）：
  题目：SM-2 间隔重复算法中的 EF（易度因子）有什么作用？
  参考答案：根据每次回忆质量动态调整复习间隔的增长倍率。
  学生答案：用来记录题目属于哪个章节。
  输出：{"verdict": "incorrect", "feedback": "错误。EF（易度因子）用于根据回忆质量动态调整复习间隔的增长倍率，而不是记录章节归属。"}

严格按以下 JSON 格式输出，不要添加 Markdown 代码块或其他文字：
{"verdict": "correct|partial|incorrect", "feedback": "解释判断依据；不完整时指出缺少什么，错误时给出正确答案。"}"""

GRADING_USER_PROMPT = """题目：{question}
参考答案：{expected_answer}
参考解析：{explanation}
学生答案：{student_answer}"""

# Kept for backward-compatibility imports in tests/scripts.
GRADING_PROMPT = GRADING_SYSTEM_PROMPT + "\n\n---\n" + GRADING_USER_PROMPT

GRADING_RETRY_SUFFIX = """

注意：你上一次的输出无法被解析为 JSON。请只输出一个 JSON 对象，
不要包含任何多余文字、代码块标记或注释。"""

_TRUE_WORDS = ("true", "t", "对", "正确", "yes", "是", "√")
_FALSE_WORDS = ("false", "f", "错", "错误", "no", "否", "×")


class GradingError(Exception):
    """Raised when grading cannot produce a verdict (LLM failure or unparseable
    output). Callers must NOT treat this as a wrong answer."""


def _normalize_bool_answer(raw: str) -> str:
    value = raw.strip().lower()
    if value in _TRUE_WORDS:
        return "true"
    if value in _FALSE_WORDS:
        return "false"
    return value


def _parse_grading_response(text: str) -> tuple[bool, str, str]:
    """Parse LLM grading response. Raises GradingError when no verdict exists.

    Returns ``(is_correct, feedback, verdict)`` where verdict is one of
    ``correct`` / ``partial`` / ``incorrect``. Old two-state outputs (only
    ``is_correct``) are still accepted for backward compatibility.
    """
    data = parse_llm_object(text)
    if data is None:
        raise GradingError("no JSON object found in grading response")
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict in {"correct", "partial", "incorrect"}:
        is_correct = verdict == "correct"
    elif "is_correct" in data:
        is_correct = bool(data.get("is_correct"))
        verdict = "correct" if is_correct else "incorrect"
    else:
        raise GradingError("grading JSON missing verdict")
    feedback = data.get("feedback", "")
    return is_correct, feedback, verdict


class QuizEvaluator:
    def __init__(self, llm_provider=None):
        self.llm = llm_provider

    def evaluate(self, question: Question, user_answer: str) -> tuple[bool, str]:
        """Grade an answer. Returns (is_correct, feedback).

        Raises GradingError when a short answer cannot be judged; callers
        should surface a retryable error instead of recording a wrong answer.
        """
        is_correct, feedback, _verdict = self.evaluate_with_verdict(question, user_answer)
        return is_correct, feedback

    def evaluate_with_verdict(
        self, question: Question, user_answer: str
    ) -> tuple[bool, str, str]:
        """Like evaluate() but also returns a three-state verdict for short
        answers: ``correct`` / ``partial`` / ``incorrect``. Choice and
        true/false questions derive the verdict from the boolean result.
        """
        if question.type == "single_choice":
            is_correct, feedback = self._evaluate_choice(question, user_answer)
            return is_correct, feedback, "correct" if is_correct else "incorrect"
        elif question.type == "true_false":
            is_correct, feedback = self._evaluate_true_false(question, user_answer)
            return is_correct, feedback, "correct" if is_correct else "incorrect"
        elif question.type == "short_answer":
            return self._evaluate_short_answer(question, user_answer)
        else:
            return False, f"未知题型: {question.type}", "incorrect"

    def _evaluate_choice(self, question: Question, user_answer: str) -> tuple[bool, str]:
        """Auto-grade single_choice: normalize answer letter and compare."""
        raw = unicodedata.normalize("NFKC", str(user_answer or "")).strip()
        match = _CHOICE_ANSWER_RE.match(raw)
        normalized = match.group(1).upper() if match else raw.upper()
        expected = unicodedata.normalize("NFKC", str(question.answer or "")).strip().upper()
        expected_match = _CHOICE_ANSWER_RE.match(expected)
        if expected_match:
            expected = expected_match.group(1).upper()
        correct = bool(normalized) and normalized == expected
        if correct:
            feedback = "正确！"
        else:
            feedback = f"错误。正确答案是 {question.answer}。"
        return correct, feedback

    def _evaluate_true_false(self, question: Question, user_answer: str) -> tuple[bool, str]:
        """Auto-grade true_false: normalize both sides to true/false and compare."""
        normalized = _normalize_bool_answer(user_answer)
        expected_norm = _normalize_bool_answer(question.answer)
        correct = normalized == expected_norm
        if correct:
            feedback = "正确！"
        else:
            label = (
                "正确"
                if expected_norm == "true"
                else "错误"
                if expected_norm == "false"
                else str(question.answer)
            )
            feedback = f"错误。正确答案是「{label}」。"
        return correct, feedback

    def _evaluate_short_answer(
        self, question: Question, user_answer: str
    ) -> tuple[bool, str, str]:
        """LLM-grade short_answer with one retry on unparseable output.

        Returns ``(is_correct, feedback, verdict)``; ``is_correct`` stays
        boolean (``partial`` counts as not correct) so mastery/wrong-answer
        bookkeeping keeps working, while the verdict drives honest UI labels.
        """
        if not self.llm:
            # Fallback: simple string matching (only non-trivial overlap earns partial)
            expected = question.answer.strip().lower()
            actual = user_answer.strip().lower()
            if expected == actual:
                return True, "正确！", "correct"
            if len(actual) >= 2 and expected and (
                expected in actual
                or (actual in expected and (len(actual) / len(expected)) >= 0.4)
            ):
                # W1 E15：守三态约定（partial ⇒ is_correct=False，与 _parse_grading_response 一致）。
                # 旧代码在这里返回 True + "correct"，同一句"基本正确"在两条路径下被判成不同状态。
                return False, "基本正确。", "partial"
            return False, f"参考答案：{question.answer}", "incorrect"

        user_prompt = GRADING_USER_PROMPT.format(
            question=question.question,
            expected_answer=question.answer,
            explanation=(question.explanation or "").strip() or "无",
            student_answer=user_answer,
        )
        last_error: Exception | None = None
        for attempt, current_user in enumerate((user_prompt, user_prompt + GRADING_RETRY_SUFFIX)):
            try:
                response = self.llm.complete([
                    {"role": "system", "content": GRADING_SYSTEM_PROMPT},
                    {"role": "user", "content": current_user},
                ])
                raw_text = response.content if hasattr(response, "content") else str(response)
                return _parse_grading_response(raw_text)
            except GradingError as exc:
                last_error = exc
                logger.warning("Grading parse failed (attempt %d): %s", attempt + 1, exc)
            except Exception as exc:
                last_error = exc
                logger.error("LLM grading failed (attempt %d): %s", attempt + 1, exc)
        raise GradingError(f"grading unavailable: {last_error}") from last_error
