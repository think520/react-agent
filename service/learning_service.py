"""LearningService — business logic for learning plans, progress, and reviews.

Used by both cli/repl.py and tools/learning_tools.py.
Returns structured dicts, no ANSI/HTML formatting.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Iterable

from learning.store import LearningStore
from learning.scheduler import ReviewScheduler
from learning.schema import MASTERY_LEARNING, MASTERY_MASTERED, MASTERY_NEEDS_REVIEW
from learning.contract import mastery_state, mastery_states, state_from_row
from learning.progress import ProgressTracker
from learning.path import LearningPathGenerator
from learning.workflow import PlanWorkflowTracker
from service._result import err as _err, ok as _ok

logger = logging.getLogger(__name__)


def _get_llm_provider(config: dict | None = None):
    from service.runtime_service import RuntimeService
    if config is None:
        config = RuntimeService.load_default_config()
    return RuntimeService.create_provider(config)


class LearningService:
    """Stateless service: each method creates its own store/scheduler instances."""

    def __init__(self, workspace: str = ".", config: dict | None = None):
        self.workspace = workspace
        self.config = config

    # --- Plan generation ---

    def generate_path(
        self,
        goal: str,
        course: str | None = None,
        deadline: str | None = None,
    ) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        progress = ProgressTracker(store, ReviewScheduler(store))
        try:
            llm = _get_llm_provider(self.config)
        except Exception:
            llm = None

        generator = LearningPathGenerator(store, progress, llm)
        plan = generator.generate_path(
            goal=goal, course=course, deadline=deadline, workspace=self.workspace,
        )
        if not plan.steps:
            return _err("未能生成学习计划。请确保知识库中有相关资料。")

        steps = []
        for step in plan.steps:
            steps.append({
                "day": step.get("day", "?"),
                "topics": step.get("topics", []),
                "tasks": step.get("tasks", []),
                "review": step.get("review", []),
            })

        return _ok(
            plan_id=plan.id,
            title=plan.title,
            total_days=len(plan.steps),
            course=plan.course,
            deadline=plan.deadline,
            steps=steps,
            prerequisite_order=plan.prerequisite_order,
            prerequisite_cycles=plan.prerequisite_cycles,
        )

    # --- Progress ---

    def get_progress(self, concept: str | None = None) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        scheduler = ReviewScheduler(store)
        progress = ProgressTracker(store, scheduler)

        if concept:
            detail = progress.get_concept_detail(concept)
            if not detail:
                # 结构化 code：界面要把「还没练过」与「读取失败」分开说（2026-11-11 审查）。
                return _err(f"未找到知识点 '{concept}' 的掌握度记录。", code="mastery_not_found")
            return _ok(**detail)

        overview = progress.get_overview()
        return _ok(**overview)

    # --- Reviews ---

    def get_due_reviews(self, limit: int = 20) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        scheduler = ReviewScheduler(store)
        due = scheduler.get_due_concepts(limit=limit)
        concepts = []
        for m in due:
            state = state_from_row(store, m)
            concepts.append({
                "concept": state.concept,
                "status": state.status,
                "status_source": state.status_source,
                "mastery": state.mastery,
                "mastery_source": state.mastery_source,
                "evidence": state.evidence,
                "next_review": state.next_review,
            })
        return _ok(count=len(due), concepts=concepts)

    # --- W1 E6 / E6.2：掌握度引擎接线 ---

    ATTEMPT_WINDOW = 5

    def _state_fields(self, record: dict[str, Any], store: LearningStore) -> dict[str, Any]:
        """给任意「带 concept 的条目」补上统一契约字段。

        合并规则：推导结果**覆盖**条目里的旧字段（例如队列里带的 score），
        但不会删掉本来就在的无关字段（question_ids / last_attempt_id 之类）。
        """
        state = state_from_row(store, record)
        merged = {**record, **state.as_dict()}
        # 旧口径的 score 不再向外传递：它与 mastery 两个名字容易读混。
        merged.pop("score", None)
        return merged

    def mastery_overview(self, limit: int = 5) -> dict[str, Any]:
        """掌握度总览（W1 E6）：最弱的几个概念 + **推导**分数，并标注来源。"""
        store = LearningStore(self.workspace)
        states = mastery_states(store, limit=max(1, int(limit)))
        return _ok(overview=[state.as_dict() for state in states])

    def get_mastery_map(self) -> dict[str, Any]:
        """Return canonical contract-derived mastery states keyed by casefolded concept name."""
        store = LearningStore(self.workspace)
        states = mastery_states(store)
        return _ok(
            states={state.concept.casefold(): state.as_dict() for state in states},
            count=len(states),
        )

    def get_next_objective(self) -> dict[str, Any] | None:
        """今天下一件该做的事（纯函数引擎给优先级）。

        挂起问题 > 到期复习 > 第一个未掌握点；都没有就返回 None（今天没有必须做的）。
        """
        from learning.engine import next_objective
        from service.interaction_service import InteractionService

        pending = InteractionService(self.workspace).list_pending(limit=1)
        pending_payload: dict[str, Any] | None = None
        if pending:
            questions = pending[0].get("questions") or []
            prompt = str(questions[0].get("prompt") or "") if questions else ""
            pending_payload = {
                "interaction_id": pending[0].get("interaction_id", ""),
                "prompt": prompt,
            }
        store = LearningStore(self.workspace)
        # 只看推导状态：旧快照里的「已掌握」不算数。
        unmastered = [
            state.concept
            for state in mastery_states(store)
            if state.status != MASTERY_MASTERED
        ]
        return next_objective(
            pending_question=pending_payload,
            due_reviews=self.get_due_reviews(limit=1).get("concepts", []),
            unseen_concepts=unmastered,
        )

    # D5: the wrong set belongs to the bank, not to a 20-row window. The rows
    # stay bounded so a long history cannot flood the page, but the reported
    # total comes from the bank, so Review and the bank always agree.
    WRONG_ANSWER_LIMIT = 200

    @staticmethod
    def _load_reviewed_graph_readonly(
        workspace: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        from graph.concept_store import ConceptStore
        from knowledge.paths import knowledge_path

        db_path = knowledge_path(workspace, "concept_graph.db")
        if not os.path.isfile(db_path):
            return [], []
        store = ConceptStore(db_path)
        return store.list_concepts(limit=1000), store.list_relationships()

    @staticmethod
    def _weak_prerequisites_for(
        concept_names: Iterable[str],
        concepts: list[dict[str, Any]],
        relationships: list[dict[str, Any]],
        learning_store: LearningStore,
        *,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        if not concepts or not relationships:
            return []
        from graph.prerequisites import find_prerequisites

        target_names = [str(name or "").strip() for name in concept_names if str(name or "").strip()]
        if not target_names:
            return []
        target_folded = {name.casefold() for name in target_names}

        best_by_id: dict[str, dict[str, Any]] = {}
        for name in target_names:
            for prereq in find_prerequisites(name, concepts, relationships, max_depth=2):
                cid = prereq["concept_id"]
                if prereq["name"].casefold() in target_folded:
                    continue
                prev = best_by_id.get(cid)
                if prev is None or prereq["depth"] < prev["depth"]:
                    best_by_id[cid] = prereq

        status_rank = {MASTERY_NEEDS_REVIEW: 0, "unseen": 1, MASTERY_LEARNING: 2}
        weak: list[tuple[tuple[int, int, float, str], dict[str, Any]]] = []
        for prereq in best_by_id.values():
            state = mastery_state(learning_store, prereq["name"])
            if state.status == MASTERY_MASTERED:
                continue
            rank = (
                status_rank.get(state.status, 3),
                int(prereq["depth"]),
                float(state.mastery),
                prereq["name"].casefold(),
            )
            weak.append((
                rank,
                {
                    "concept_id": prereq["concept_id"],
                    "concept": prereq["name"],
                    "depth": prereq["depth"],
                    "via": prereq["via"],
                    "status": state.status,
                    "mastery": state.mastery,
                    "evidence": state.evidence,
                },
            ))
        weak.sort(key=lambda item: item[0])
        return [item[1] for item in weak[: max(1, int(limit))]]

    def get_review_queue(
        self, limit: int = 20, wrong_limit: int | None = None
    ) -> dict[str, Any]:
        due_result = self.get_due_reviews(limit=limit)
        from quiz.store import QuizStore
        from service.quiz_service import QuizService
        quiz_store = QuizStore(self.workspace)
        quiz_service = QuizService(self.workspace, config=self.config)
        learning_store = LearningStore(self.workspace)
        bounded_wrong = max(1, min(int(wrong_limit or self.WRONG_ANSWER_LIMIT), 500))
        wrong_result = quiz_service.get_wrong_answer_book(limit=bounded_wrong)
        wrong_total = quiz_service.count_bank(state="incorrect").get("total", 0)
        weakness_result = quiz_service.get_weakness_analysis()
        concepts, relationships = self._load_reviewed_graph_readonly(self.workspace)
        # W1 E9：带上"最近一次答错是哪次"，让界面能走 E3 已交付的**变式**通道，
        # 而不是把原题重放一遍（变式通道只认 attempt_id）。
        due_concepts = [
            {
                **record,
                "question_ids": quiz_store.find_question_ids_by_concept(record["concept"]),
                "last_attempt_id": quiz_store.last_wrong_attempt_id_for_concept(record["concept"]),
                "weak_prerequisites": self._weak_prerequisites_for(
                    [record["concept"]], concepts, relationships, learning_store
                ),
            }
            for record in due_result.get("concepts", [])
        ]
        wrong_answers = []
        for entry in wrong_result.get("entries", []):
            prereqs = self._weak_prerequisites_for(
                entry.get("concepts") or ([entry["concept"]] if entry.get("concept") else []),
                concepts,
                relationships,
                learning_store,
            )
            wrong_answers.append(
                {**entry, "weak_prerequisites": prereqs} if prereqs else entry
            )
        weaknesses = [
            self._state_fields({
                **record,
                "question_ids": quiz_store.find_question_ids_by_concept(record["concept"]),
                "last_attempt_id": quiz_store.last_wrong_attempt_id_for_concept(record["concept"]),
                "weak_prerequisites": self._weak_prerequisites_for(
                    [record["concept"]], concepts, relationships, learning_store
                ),
            }, learning_store)
            for record in weakness_result.get("analysis", [])
        ]
        next_review = learning_store.get_next_scheduled_review()
        return _ok(
            due_concepts=due_concepts,
            wrong_answers=wrong_answers,
            wrong_total=wrong_total,
            weaknesses=weaknesses,
            next_review=(
                {
                    "concept": next_review.concept,
                    "status": mastery_state(learning_store, next_review.concept).status,
                    "next_review": next_review.next_review,
                }
                if next_review else None
            ),
            # W1 E6 接线：今天下一件该做的事（挂起问题 > 到期复习 > 第一个未掌握点）。
            next_objective=self.get_next_objective(),
        )

    # --- Manual mastery ---

    _VALID_STATUSES = {MASTERY_MASTERED, MASTERY_LEARNING, MASTERY_NEEDS_REVIEW}

    def mark_mastery(self, concept: str, status: str) -> dict[str, Any]:
        if status not in self._VALID_STATUSES:
            return _err(f"Invalid status: {status}. Use: {', '.join(sorted(self._VALID_STATUSES))}")
        store = LearningStore(self.workspace)
        scheduler = ReviewScheduler(store)
        scheduler.mark_manual(concept, status)
        state = mastery_state(store, concept)
        return _ok(
            concept=state.concept,
            status=state.status,
            status_source=state.status_source,
            mastery=state.mastery,
            mastery_source=state.mastery_source,
            evidence=state.evidence,
        )

    # --- Plans ---

    def list_plans(self, limit: int = 10) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        plans = store.list_plans(limit=limit)
        result = []
        for p in plans:
            result.append({
                "id": p.id,
                "title": p.title,
                "days": len(p.steps),
                "course": p.course,
                "deadline": p.deadline,
                "status": p.status,
            })
        return _ok(plans=result)

    # --- Today tasks (catch-up mode) ---

    def get_today_tasks(self) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        tracker = PlanWorkflowTracker(store)
        today = tracker.get_today_tasks(self.workspace)
        return _ok(**today)

    # --- Plan progress ---

    def get_plan_progress(self, plan_id: int) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        tracker = PlanWorkflowTracker(store)
        summary = tracker.get_plan_progress_summary(plan_id)
        if not summary:
            return _err(f"未找到计划 #{plan_id}。")
        return _ok(**summary)

    def complete_task(self, plan_id: int, day: int, task_index: int) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        plan = store.get_plan(plan_id)
        if not plan:
            return _err(f"未找到计划 #{plan_id}。")

        target_tasks = []
        for step in plan.steps:
            if step.get("day") == day:
                target_tasks = step.get("tasks", [])
                break
        if not target_tasks:
            return _err(f"计划 #{plan_id} 没有第 {day} 天的任务。")
        if task_index < 0 or task_index >= len(target_tasks):
            return _err(f"第 {day} 天只有 {len(target_tasks)} 个任务，task_index={task_index} 越界。")

        store.mark_task_done(plan_id, day, task_index, source="manual")

        tracker = PlanWorkflowTracker(store)
        progress = store.get_progress(plan_id)
        if tracker._all_steps_done(plan, progress):
            store.update_plan_status(plan_id, status="completed")

        return _ok(message=f"已标记计划 #{plan_id} 第 {day} 天第 {task_index + 1} 个任务完成。")

    def complete_step(self, plan_id: int, day: int) -> dict[str, Any]:
        store = LearningStore(self.workspace)
        plan = store.get_plan(plan_id)
        if not plan:
            return _err(f"未找到计划 #{plan_id}。")

        tasks = []
        for step in plan.steps:
            if step.get("day") == day:
                tasks = step.get("tasks", [])
                break
        if not tasks:
            return _err(f"计划 #{plan_id} 没有第 {day} 天的任务。")

        store.mark_step_done(plan_id, day, len(tasks), source="manual")

        tracker = PlanWorkflowTracker(store)
        progress = store.get_progress(plan_id)
        if tracker._all_steps_done(plan, progress):
            store.update_plan_status(plan_id, status="completed")

        return _ok(message=f"已标记计划 #{plan_id} 第 {day} 天全部完成。")

    # --- Exam study-guide Markdown export ---

    def export_study_guide(self, *, limit: int = 50, wrong_limit: int = 50) -> dict[str, Any]:
        """Synthesize a library-scoped Markdown exam study guide.

        Combines:
        - active learning plan tasks & deadlines
        - due concepts (derived mastery % + status)
        - weak topics & wrong answers
        - reviewed prerequisite chains (never unreviewed candidates)
        """
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        today_str = now.date().isoformat()
        bounded_limit = max(1, min(int(limit), 200))
        bounded_wrong = max(1, min(int(wrong_limit), 200))

        queue = self.get_review_queue(limit=bounded_limit, wrong_limit=bounded_wrong)
        today_tasks = self.get_today_tasks()
        concepts, relationships = self._load_reviewed_graph_readonly(self.workspace)

        due_concepts = queue.get("due_concepts", []) or []
        wrong_answers = queue.get("wrong_answers", []) or []
        weaknesses = queue.get("weaknesses", []) or []
        plans = today_tasks.get("plans", []) or []

        status_labels = {
            MASTERY_NEEDS_REVIEW: "需要复习",
            MASTERY_LEARNING: "学习中",
            MASTERY_MASTERED: "已掌握",
            "unseen": "未学习",
        }

        lines: list[str] = [
            f"# 考前复习手册（{today_str}）",
            "",
            f"> 由 Bobodan 根据当前资料库自动生成 · 到期概念 {len(due_concepts)} 项 · 错题 {len(wrong_answers)} 道 · 活跃计划 {len(plans)} 个",
            "",
        ]

        # 1. Active learning plans & pending tasks
        lines.append("## 一、当前学习计划与待办任务")
        lines.append("")
        if plans:
            for plan in plans:
                title = str(plan.get("title") or f"计划 #{plan.get('plan_id', '')}")
                deadline = str(plan.get("deadline") or "").strip()
                header = f"### {title}" + (f"（截止：{deadline}）" if deadline else "")
                lines.append(header)
                lines.append("")
                for step in plan.get("steps", []) or []:
                    day = step.get("day", "?")
                    topics = "、".join(str(t) for t in (step.get("topics") or []))
                    step_label = f"- **第 {day} 天**" + (f" · {topics}" if topics else "")
                    lines.append(step_label)
                    for task in step.get("tasks", []) or []:
                        text = task.get("text", "") if isinstance(task, dict) else str(task)
                        lines.append(f"  - [ ] {text}")
                lines.append("")
        else:
            lines.append("_暂无未完成的活跃学习计划。_")
            lines.append("")

        # 2. Due concepts
        lines.append("## 二、今日到期复习概念")
        lines.append("")
        if due_concepts:
            lines.append("| 概念 | 掌握度 | 状态 | 需先补前置 |")
            lines.append("| --- | --- | --- | --- |")
            for item in due_concepts:
                name = str(item.get("concept") or "")
                pct = f"{round(float(item.get('mastery') or 0.0) * 100)}%"
                st = status_labels.get(str(item.get("status") or ""), str(item.get("status") or ""))
                prereqs = "、".join(
                    str(p.get("concept") or "")
                    for p in (item.get("weak_prerequisites") or [])
                    if p.get("concept")
                ) or "—"
                lines.append(f"| {name} | {pct} | {st} | {prereqs} |")
            lines.append("")
        else:
            lines.append("_今日暂无到期复习概念。_")
            lines.append("")

        # 3. Weak topics
        lines.append("## 三、薄弱知识点与高频错题")
        lines.append("")
        if weaknesses:
            lines.append("### 薄弱知识点")
            lines.append("")
            for item in weaknesses[:20]:
                name = str(item.get("concept") or "")
                pct = f"{round(float(item.get('mastery') or 0.0) * 100)}%"
                wrong_cnt = int(item.get("wrong_count") or 0)
                st = status_labels.get(str(item.get("status") or ""), str(item.get("status") or ""))
                lines.append(f"- **{name}** — 掌握度 {pct}（{st}），错题 {wrong_cnt} 道")
            lines.append("")
        if wrong_answers:
            lines.append("### 错题清单")
            lines.append("")
            for idx, entry in enumerate(wrong_answers[:bounded_wrong], 1):
                question = str(entry.get("question") or "").strip().replace("\n", " ")
                concept = str(entry.get("concept") or "").strip()
                answer = str(entry.get("correct_answer") or "").strip()
                if answer.lower() == "true":
                    answer = "正确"
                elif answer.lower() == "false":
                    answer = "错误"
                head = f"{idx}. " + (f"**[{concept}]** " if concept else "") + question
                lines.append(head)
                if answer:
                    lines.append(f"   - 参考答案：{answer}")
                explanation = str(entry.get("explanation") or "").strip()
                if explanation:
                    lines.append(f"   - 解析：{explanation[:240]}")
            lines.append("")
        if not weaknesses and not wrong_answers:
            lines.append("_暂无薄弱点或错题记录。_")
            lines.append("")

        # 4. Prerequisite chains from reviewed concept graph
        lines.append("## 四、已审查前置知识链")
        lines.append("")
        by_id = {str(c.get("concept_id") or ""): str(c.get("name") or "") for c in concepts}
        prereq_edges = [
            (by_id.get(str(rel.get("from_id") or ""), ""), by_id.get(str(rel.get("to_id") or ""), ""))
            for rel in relationships
            if rel.get("rel_type") == "前置知识"
        ]
        prereq_edges = [(u, v) for u, v in prereq_edges if u and v]
        if prereq_edges:
            focus_folded = {
                str(item.get("concept") or "").strip().casefold()
                for item in [*due_concepts, *weaknesses]
                if item.get("concept")
            }
            relevant = [
                (u, v) for u, v in prereq_edges
                if u.casefold() in focus_folded or v.casefold() in focus_folded
            ] or prereq_edges
            for u, v in relevant[:30]:
                lines.append(f"- `{u}` → `{v}`")
            lines.append("")
        else:
            lines.append("_当前资料库暂无已审查的前置知识关系。_")
            lines.append("")

        content = "\n".join(lines).rstrip() + "\n"
        filename = f"bobodan-study-guide-{today_str}.md"
        return _ok(
            filename=filename,
            content=content,
            generated_at=now.isoformat(),
            counts={
                "plans": len(plans),
                "due_concepts": len(due_concepts),
                "wrong_answers": len(wrong_answers),
                "weaknesses": len(weaknesses),
                "prerequisite_edges": len(prereq_edges),
            },
        )
