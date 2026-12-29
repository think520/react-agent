"""Conservative SM-2 spaced repetition scheduler."""

import logging
from datetime import date, datetime, timezone, timedelta

from .schema import Mastery
from .store import LearningStore

MIN_EASE_FACTOR = 1.3
MAX_EASE_FACTOR = 3.0
MAX_INTERVAL_DAYS = 3650
CORRECT_EASE_INCREMENT = 0.1
VALID_MANUAL_STATUSES = frozenset({"unseen", "learning", "mastered", "needs_review"})

logger = logging.getLogger(__name__)


def _parse_iso_dt(raw: str | None) -> datetime | None:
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


def _same_utc_day(ts_raw: str | None, now: datetime) -> bool:
    prev = _parse_iso_dt(ts_raw)
    if prev is None:
        return False
    return prev.date() == now.astimezone(timezone.utc).date()


def _parse_deadline_date(raw: str | None) -> date | None:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    dt = _parse_iso_dt(text)
    if dt is not None:
        return dt.date()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


class ReviewScheduler:
    def __init__(self, store: LearningStore):
        self.store = store

    def _earliest_active_deadline_days(self, now: datetime) -> int | None:
        """Return days until earliest future active LearningPlan deadline, if any."""
        today = now.astimezone(timezone.utc).date()
        earliest: int | None = None
        try:
            plans = self.store.get_active_plans()
        except Exception as exc:
            logger.debug("[ReviewScheduler] failed to read active plans for deadline cap: %s", exc)
            return None
        for plan in plans:
            deadline = _parse_deadline_date(plan.deadline)
            if deadline is None or deadline < today:
                continue
            days_until = (deadline - today).days
            if earliest is None or days_until < earliest:
                earliest = days_until
        return earliest

    def _apply_deadline_cap(self, m: Mastery, now: datetime) -> None:
        days_until = self._earliest_active_deadline_days(now)
        if days_until is None:
            return
        if days_until == 0:
            m.interval_days = 0
            m.next_review = now.isoformat()
        elif m.interval_days > days_until:
            m.interval_days = days_until
            m.next_review = (now + timedelta(days=days_until)).isoformat()

    def record_review(
        self,
        concept: str,
        correct: bool,
        verdict: str | None = None,
        evidence_key: str | None = None,
        *,
        now: datetime | None = None,
    ) -> Mastery:
        """Record a review result and update the **schedule** only.

        ``verdict`` distinguishes a partial short answer from a failure (E15):
        partial credit keeps the concept in "learning" and schedules a near
        review, instead of resetting it as an error.

        E6.2：这里只写调度（next_review / interval / ease / 连续计数）与一条作答证据，
        不再写「掌握状态」—— 状态是推导结果，由 ``learning.contract`` 从证据算出来。
        旧 status / score 列保留为历史快照，不再被自动路径覆盖。

        Wave C3:
        - 同日防膨胀冷却锁：同一 UTC 日历日内多次答对，不再叠加 consecutive_correct /
          interval_days / ease_factor（防止 5 分钟内连对把复习推到 45 天后）。
        - 考前冲刺封顶：若存在活跃学习计划且带截止日期，next_review 不得晚于截止日期。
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

        current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        same_day_repeat = _same_utc_day(m.last_reviewed, current_time)
        m.last_reviewed = current_time.isoformat()
        m.review_count += 1
        m.source = "auto"

        if normalized_verdict == "partial":
            # Weak evidence: review again soon, do not penalise ease.
            m.consecutive_correct = 0
            m.interval_days = 1
            m.next_review = (current_time + timedelta(days=1)).isoformat()
            self._apply_deadline_cap(m, current_time)
        elif correct:
            if same_day_repeat and m.interval_days >= 1 and m.next_review:
                # Same-day cooldown lock: preserve interval/repetitions/ease.
                self._apply_deadline_cap(m, current_time)
            else:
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
                m.next_review = (current_time + timedelta(days=m.interval_days)).isoformat()
                self._apply_deadline_cap(m, current_time)
        else:
            m.consecutive_correct = 0
            m.interval_days = 1
            m.ease_factor = max(MIN_EASE_FACTOR, m.ease_factor - 0.2)
            m.next_review = (current_time + timedelta(days=1)).isoformat()
            self._apply_deadline_cap(m, current_time)

        # W1 E6：自动作答在**唯一漏斗**里留一行历史（手动标记不走这里）。
        self.store.record_mastery_attempt(
            concept,
            correct,
            normalized_verdict,
            evidence_key=evidence_key,
            created_at=current_time.isoformat(),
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
            self._apply_deadline_cap(m, now)
        elif status == "needs_review":
            m.score = max(0.0, min(m.score, 0.3))
            m.consecutive_correct = 0
            # Wave C3: 手动标记「需要复习」立即进入今日到期队列。
            m.interval_days = 0
            m.next_review = now.isoformat()
        elif status == "learning":
            m.consecutive_correct = 0
            m.interval_days = 1
            m.next_review = (now + timedelta(days=1)).isoformat()
            self._apply_deadline_cap(m, now)

        self.store.upsert_mastery(m)
        if status == "mastered":
            try:
                from .workflow import PlanWorkflowTracker
                PlanWorkflowTracker(self.store).check_plan_completion()
            except Exception as e:
                logger.warning("[ReviewScheduler] plan completion check failed: %s", e)
        return m
