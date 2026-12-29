"""W1 E6：掌握度引擎 —— **纯函数**。

路线的设计：近 5 次加权 + 置信帽 {1: 0.5, 2: 0.8} + next_objective 优先级
（挂起问题 > 到期复习 > 第一个未掌握点）。

为什么坚持纯函数：核对时发现掌握度只能在旧值上做增量加减（+0.1 / +0.2 / −0.2），
既不可回放、也没法单测。这里输入"历史与候选"，输出"分数与下一步"，不碰数据库。
逐次作答由 «LearningStore.record_mastery_attempt» 持久化（E6 第一步）。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Iterable

from .schema import (
    MASTERY_LEARNING,
    MASTERY_MASTERED,
    MASTERY_NEEDS_REVIEW,
    MASTERY_UNSEEN,
)

# E6.2 / Wave C3: 推导算法版本号。历史可回放，结果要能说明是哪一版算出来的 ——
# 改权重、改阈值、改三态处理、加衰减/跨会话门槛/归一化都必须同时改这个字符串。
MASTERY_ALGORITHM_VERSION = "weighted-window/v2"

# 近 5 次，新 → 旧（越近权重越大）。
ATTEMPT_WEIGHTS: tuple[float, ...] = (0.4, 0.25, 0.15, 0.12, 0.08)

# 「已掌握」要求连续几次**完全答对**（partial 打断连续，见 E15 三态口径）。
MASTERED_STREAK = 2

# 置信缩放：证据越少，越不许声称"掌握"。3 次及以上才允许满分。
CONFIDENCE_SCALE: dict[int, float] = {0: 0.0, 1: 0.5, 2: 0.8}

# "基本正确"给半分：既不是答对，也不是答错（与 E15 三态口径一致）。
PARTIAL_CREDIT = 0.5

# Wave C3 (weighted-window/v2): 超期未复习可提取度时间衰减参数。
OVERDUE_GRACE_DAYS = 1.0
OVERDUE_HALF_LIFE_DAYS = 30.0
MIN_OVERDUE_RETENTION = 0.35
OVERDUE_REVIEW_THRESHOLD_DAYS = 14.0

_EDGE_PUNCT = " \t\r\n.,;:!?，。；：！？、·\"'“”‘’()（）【】[]"


def normalize_concept_name(name: str) -> str:
    """D9 概念名展示归一化：NFKC + 合并连续空白。"""
    text = unicodedata.normalize("NFKC", str(name or ""))
    return re.sub(r"\s+", " ", text).strip()


def concept_match_key(name: str) -> str:
    """D9 概念名匹配键：NFKC + 空白折叠 + 去首尾标点 + casefold。

    保留内部有意义的符号（如 ``C++``、``C#``、``A*``），避免误合并不同概念。
    """
    normalized = normalize_concept_name(name)
    stripped = normalized.strip(_EDGE_PUNCT)
    return (stripped or normalized).casefold()


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _overdue_days(next_review: str | None, now: datetime | None = None) -> float:
    due_dt = _parse_iso_utc(next_review)
    if due_dt is None:
        return 0.0
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    delta = (ref.astimezone(timezone.utc) - due_dt).total_seconds() / 86400.0
    return max(0.0, delta)


def overdue_decay_factor(next_review: str | None, now: datetime | None = None) -> float:
    """超期未复习的可提取度衰减因子（0.35..1.0）。宽限期（1 天）内或未超期返回 1.0。"""
    days = _overdue_days(next_review, now=now)
    if days <= OVERDUE_GRACE_DAYS:
        return 1.0
    return max(MIN_OVERDUE_RETENTION, 0.5 ** ((days - OVERDUE_GRACE_DAYS) / OVERDUE_HALF_LIFE_DAYS))


def _credit(attempt: dict[str, Any]) -> float:
    if _verdict(attempt) == "partial":
        return PARTIAL_CREDIT
    return 1.0 if int(attempt.get("is_correct") or 0) else 0.0


def weighted_mastery(
    attempts: Iterable[dict[str, Any]],
    *,
    next_review: str | None = None,
    now: datetime | None = None,
) -> float:
    """由**历史**算掌握度（0..1）。«attempts» 新 → 旧；只看最近 5 次。

    置信帽不是装饰：只答对过一次的概念，分数最高 0.5 —— 界面与调度都不该
    把它当成"已掌握"。传入 ``next_review`` 时额外施加超期可提取度时间衰减。
    """
    window = list(attempts)[: len(ATTEMPT_WEIGHTS)]
    if not window:
        return 0.0
    weights = ATTEMPT_WEIGHTS[: len(window)]
    total_weight = sum(weights)
    if total_weight <= 0:
        return 0.0
    earned = sum(weight * _credit(row) for row, weight in zip(window, weights))
    score = (earned / total_weight) * CONFIDENCE_SCALE.get(len(window), 1.0)
    if next_review:
        score *= overdue_decay_factor(next_review, now=now)
    return round(min(1.0, max(0.0, score)), 4)


def _verdict(attempt: dict[str, Any]) -> str:
    return str(attempt.get("verdict") or "").strip().lower()


def _is_full_credit(attempt: dict[str, Any]) -> bool:
    """partial 既不算对也不算错，因此不参与「连续答对」的计数。"""
    if _verdict(attempt) == "partial":
        return False
    return bool(int(attempt.get("is_correct") or 0))


def correct_streak(attempts: Iterable[dict[str, Any]]) -> int:
    """从最新一次往前数，连续「完全答对」的次数。«attempts» 新 → 旧。"""
    streak = 0
    for attempt in attempts:
        if not _is_full_credit(attempt):
            break
        streak += 1
    return streak


def _spans_multiple_days(attempts: list[dict[str, Any]]) -> bool:
    """判断一组作答是否跨越至少 2 个 UTC 日历日（防同日连答突击伪造掌握）。

    若存在缺失或无法解析的 ``created_at``（旧测试夹具/迁移数据），不误拦，返回 True。
    """
    days: set[str] = set()
    for row in attempts:
        dt = _parse_iso_utc(row.get("created_at"))
        if dt is None:
            return True
        days.add(dt.date().isoformat())
    return len(days) >= 2


def derived_status(
    attempts: Iterable[dict[str, Any]],
    *,
    next_review: str | None = None,
    now: datetime | None = None,
) -> str:
    """由作答历史推导业务状态。«attempts» 新 → 旧，空历史返回 «unseen»。

    规则（weighted-window/v2，与调度只看超期遗忘，不读旧 status/score）：
    - 连续 2 次完全答对且跨越至少 2 个不同日期 → mastered
      - 若全部发生在同一天（同日连答突击）→ learning
      - 若超期未复习 ≥ 14 天 → needs_review
    - 最近一次完全答对（连续只有 1 次）→ learning
    - 最近一次 partial → learning（弱证据，不判错）
    - 最近一次答错 → needs_review
    """
    rows = list(attempts)
    if not rows:
        return MASTERY_UNSEEN
    streak = correct_streak(rows)
    if streak >= MASTERED_STREAK:
        if not _spans_multiple_days(rows[:streak]):
            return MASTERY_LEARNING
        if next_review and _overdue_days(next_review, now=now) >= OVERDUE_REVIEW_THRESHOLD_DAYS:
            return MASTERY_NEEDS_REVIEW
        return MASTERY_MASTERED
    if streak >= 1:
        return MASTERY_LEARNING
    if _verdict(rows[0]) == "partial":
        return MASTERY_LEARNING
    return MASTERY_NEEDS_REVIEW


def next_objective(
    *,
    pending_question: dict[str, Any] | None = None,
    due_reviews: Iterable[dict[str, Any]] | None = None,
    unseen_concepts: Iterable[str] | None = None,
) -> dict[str, Any] | None:
    """下一件该做的事（路线原文的优先级）。

    返回 «{kind, concept?, ...}»；三样都没有就返回 «None»（今天没有必须做的）。
    """
    if pending_question:
        return {
            "kind": "pending_question",
            "interaction_id": pending_question.get("interaction_id", ""),
            "prompt": pending_question.get("prompt", ""),
        }
    for record in due_reviews or []:
        concept = str(record.get("concept") or "").strip()
        if concept:
            return {"kind": "due_review", "concept": concept}
    for concept in unseen_concepts or []:
        name = str(concept or "").strip()
        if name:
            return {"kind": "unseen_concept", "concept": name}
    return None
