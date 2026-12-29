from dataclasses import dataclass, field

QUESTION_TYPES = {"single_choice", "true_false", "short_answer"}
DIFFICULTY_LEVELS = {"easy", "medium", "hard"}


@dataclass
class Question:
    id: int | None = None
    type: str = "single_choice"
    question: str = ""
    options: list[str] = field(default_factory=list)
    answer: str = ""
    explanation: str = ""
    concepts: list[str] = field(default_factory=list)
    difficulty: str = "medium"
    source: str = ""
    attribution_kind: str = "unverified"
    sources: list[dict] = field(default_factory=list)
    created_at: str = ""
    # E18: non-empty ISO timestamp means the learner bookmarked this question.
    bookmarked_at: str = ""
    # Wave C3: parent wrong question id when this question was generated as a variant.
    variant_of: int | None = None


@dataclass
class QuizSession:
    id: int | None = None
    question_ids: list[int] = field(default_factory=list)
    started_at: str = ""
    completed_at: str | None = None
    updated_at: str = ""
    status: str = "active"
    origin: str = "practice"
    personalization: list[dict] = field(default_factory=list)


@dataclass
class QuizAttempt:
    id: int | None = None
    session_id: int = 0
    question_id: int = 0
    user_answer: str = ""
    is_correct: bool = False
    # "correct" | "partial" | "incorrect"; empty on legacy rows.
    verdict: str = ""
    feedback: str = ""
    answered_at: str = ""
