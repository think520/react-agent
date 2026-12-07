"""Conservative SM-2 spaced repetition scheduler."""

import logging
from datetime import datetime, timezone, timedelta

from .schema import Mastery
from .store import LearningStore

MIN_EASE_FACTOR = 1.3
MAX_EASE_FACTOR = 3.0
MAX_INTERVAL_DAYS = 3650
CORRECT_EASE_INCREMENT = 0.1
VALID_MANUAL_STATUSES = frozenset({"unseen", "learning", "mastered", "needs_review"})

logger = logging.getLogger(__name__)


class ReviewScheduler:
    def __init__(self, store: LearningStore):
        self.store = store

    def record_review(
        self,
        concept: str,
        correct: bool,
        verdict: str | None = None,
        evidence_key: str | None = None,
    ) -> Mastery:
        """Record a review result and update the **schedule** only.

        ``verdict`` distinguishes a partial short answer from a failure (E15):
        partial credit keeps the concept in "learning" and schedules a near
        review, instead of resetting it as an error.

        E6.2：这里只写调度（next_review / interval / ease / 连续计数）与一条作答证据，
        不再写「掌握状态」—— 状态是推导结果，由 ``learning.contract`` 从证据算出来。
        旧 status / score 列保留为历史快照，不再被自动路径覆盖。
        """
        normalized_verdict = (verdict or "").strip().lower()
        # 同一份证据重复提交（双击、重试、同一题再交一次）只更新证据本身，
        # 不再推进 SM-2：否则同一次作答会被当成多次复习，间隔被无端拉长。
        if evidence_key and self.store.has_mastery_attempt(concept, evidence_key):
            self.store.record_mastery_attempt(
                concept, correct, normalized_verdict, evidence_key=evidence_key,
            )
            return self.store.get_mastery(concept) or Mastery(concept=concept)
        m = self.store.get_mastery(concept)
        if not m:
            m = Mastery(concept=concept)

        now = datetime.now(timezone.utc)
        m.last_reviewed = now.isoformat()
        m.review_count += 1
        m.source = "auto"

        if normalized_verdict == "partial":
            # Weak evidence: review again soon, do not penalise ease.
            m.consecutive_correct = 0
            m.interval_days = 1
            m.next_review = (now + timedelta(days=1)).isoformat()
        elif correct:
            m.consecutive_correct += 1
            if m.consecutive_correct == 1:
                m.interval_days = 1
            elif m.consecutive_correct == 2:
                m.interval_days = 6
            else:
                base_interval = max(1, min(MAX_INTERVAL_DAYS, int(m.interval_days or 1)))
                m.interval_days = min(
                    MAX_INTERVAL_DAYS,
                    max(1, round(base_interval * max(MIN_EASE_FACTOR, m.ease_factor))),
                )
            m.ease_factor = min(
                MAX_EASE_FACTOR,
                max(MIN_EASE_FACTOR, m.ease_factor + CORRECT_EASE_INCREMENT),
            )
            m.next_review = (now + timedelta(days=m.interval_days)).isoformat()
        else:
            m.consecutive_correct = 0
            m.interval_days = 1
            m.ease_factor = max(MIN_EASE_FACTOR, m.ease_factor - 0.2)
            m.next_review = (now + timedelta(days=1)).isoformat()

        # W1 E6：自动作答在**唯一漏斗**里留一行历史（手动标记不走这里）。
        self.store.record_mastery_attempt(
            concept, correct, normalized_verdict, evidence_key=evidence_key,
        )
        self.store.upsert_mastery(m)
        return m

    def get_due_concepts(self, limit: int = 20) -> list[Mastery]:
        """Get concepts due for review today."""
        return self.store.get_due_reviews(limit=limit)

    def mark_manual(self, concept: str, status: str) -> Mastery:
        """Manually override mastery status.

        E6.2：用户判断写在 manual_status / manual_at，不与推导结果混存。
        只要之后没有新的作答证据，契约就优先用它；有新证据则推导结果接管，
        并在输出里说清「这次是推导出来的，不是你的标记」。
        """
        status = str(status or "").strip()
        if status not in VALID_MANUAL_STATUSES:
            raise ValueError(f"Invalid mastery status: {status!r}")
        m = self.store.get_mastery(concept)
        if not m:
            m = Mastery(concept=concept)

        now = datetime.now(timezone.utc)
        m.manual_status = status
        m.manual_at = now.isoformat()
        m.source = "manual"
        m.last_reviewed = m.manual_at

        if status == "mastered":
            # score 只是「没有逐次历史时」的回退估计，不参与有历史时的推导。
            m.score = min(1.0, max(m.score, 0.8))
            m.consecutive_correct = max(m.consecutive_correct, 2)
            m.interval_days = min(MAX_INTERVAL_DAYS, max(m.interval_days, 14))
            m.next_review = (now + timedelta(days=m.interval_days)).isoformat()
        elif status == "needs_review":
            m.score = max(0.0, min(m.score, 0.3))
            m.consecutive_correct = 0
            m.interval_days = 1
            m.next_review = (now + timedelta(days=1)).isoformat()
        elif status == "learning":
            m.consecutive_correct = 0
            m.interval_days = 1
            m.next_review = (now + timedelta(days=1)).isoformat()

        self.store.upsert_mastery(m)
        if status == "mastered":
            try:
                from .workflow import PlanWorkflowTracker
                PlanWorkflowTracker(self.store).check_plan_completion()
            except Exception as e:
                logger.warning("[ReviewScheduler] plan completion check failed: %s", e)
        return m
