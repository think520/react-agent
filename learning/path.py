"""Learning path generator.

Priority of data sources:
1. Quiz records (weakness analysis) — reflects actual mastery
2. User goal — what the user wants to achieve
3. Graph relations — prerequisite ordering
4. Course structure — chapter/section order from notes
"""

import logging
import os
from datetime import datetime, timezone
from typing import Any

from .schema import LearningPlan
from .store import LearningStore
from .progress import ProgressTracker

logger = logging.getLogger(__name__)

PATH_GENERATION_PROMPT = """你是一个学习规划助手。根据以下信息，生成一份个性化学习计划。

今天日期：{today}
用户目标：{goal}
截止日期：{deadline}
课程资料：{course_info}
薄弱知识点：{weakness_info}
已有掌握度：{mastery_info}
已审查知识地图前置顺序：{prerequisite_info}

要求：
1. 按天拆分学习任务，每天 2-3 个知识点，日期从今天（{today}）开始递增
2. 薄弱知识点优先安排，已掌握的可以跳过或快速复习
3. 每个学习步骤关联具体资料来源
4. 每天末尾安排 3-5 道练习题巩固
5. 计划要现实可行，考虑截止日期
6. 所有内容用中文
7. 若提供了已审查知识地图前置顺序，严格按先学前置概念、再学后续概念的顺序排期；若提示存在循环依赖，拆分交叉复习

严格按以下 JSON 格式输出，不要添加 markdown 代码块或其他文字：
{{
  "title": "学习计划标题",
  "steps": [
    {{
      "day": 1,
      "date": "{today}",
      "topics": ["知识点1", "知识点2"],
      "materials": ["来源文件1.md", "来源文件2.md"],
      "tasks": ["学习xxx概念", "做3道相关练习题"],
      "review": ["需要复习的旧知识点"]
    }}
  ]
}}"""


class LearningPathGenerator:
    def __init__(self, store: LearningStore, progress: ProgressTracker, llm_provider=None):
        self.store = store
        self.progress = progress
        self.llm = llm_provider

    def generate_path(
        self,
        goal: str,
        course: str | None = None,
        deadline: str | None = None,
        workspace: str = ".",
    ) -> LearningPlan:
        """Generate a learning plan based on user goal, mastery state, and course materials."""
        # Gather data sources
        course_scope_keys = self._get_course_concept_keys(workspace, course) if course else None
        weakness_info = self._get_weakness_summary(workspace, course_concept_keys=course_scope_keys)
        weakness_concepts = self._extract_weakness_concepts(weakness_info)
        mastery_info = self._get_mastery_summary(course, course_concept_keys=course_scope_keys)
        course_info = self._get_course_info(workspace, course)
        prereq_plan = self._get_prerequisite_plan(workspace, goal, weakness_concepts)

        if not self.llm:
            # Fallback: generate a simple plan from weakness + prerequisite data
            return self._generate_simple_plan(
                goal,
                weakness_info,
                course,
                deadline,
                ordered_concepts=prereq_plan["ordered_concepts"],
                cycle_concepts=prereq_plan["cycle_concepts"],
            )

        # Use LLM to generate a personalized plan
        today = datetime.now(timezone.utc).date().isoformat()
        prompt = PATH_GENERATION_PROMPT.format(
            today=today,
            goal=goal,
            deadline=deadline or "无截止日期",
            course_info=course_info or "未找到相关课程资料",
            weakness_info=weakness_info or "暂无做题记录",
            mastery_info=mastery_info or "暂无掌握度数据",
            prerequisite_info=prereq_plan["text"] or "暂无已审查前置依赖关系",
        )

        try:
            response = self.llm.complete([{"role": "user", "content": prompt}])
            raw = response.content if hasattr(response, "content") else str(response)
            plan_data = self._parse_plan_json(raw)
        except Exception as e:
            logger.error("LLM plan generation failed: %s", e)
            return self._generate_simple_plan(
                goal,
                weakness_info,
                course,
                deadline,
                ordered_concepts=prereq_plan["ordered_concepts"],
                cycle_concepts=prereq_plan["cycle_concepts"],
            )

        plan = LearningPlan(
            title=plan_data.get("title", f"学习计划: {goal}"),
            goal=goal,
            steps=plan_data.get("steps", []),
            course=course,
            deadline=deadline,
            prerequisite_order=prereq_plan["ordered_concepts"],
            prerequisite_cycles=prereq_plan["cycle_concepts"],
        )

        # Save to store
        plan.id = self.store.save_plan(plan)
        return plan

    def _get_course_concept_keys(self, workspace: str, course: str) -> set[str]:
        """Collect normalized concept/title keys belonging to ``course`` documents."""
        from .engine import concept_match_key

        keys: set[str] = set()
        doc_ids: set[str] = set()
        doc_sources: set[str] = set()
        try:
            from knowledge.paths import knowledge_path
            from rag.sqlite_store import KBSQLiteStore

            if os.path.isfile(knowledge_path(workspace, "knowledge.db")):
                kb_store = KBSQLiteStore(workspace)
                try:
                    kb_store.init_db()
                    documents = kb_store.list_documents(course=course)
                finally:
                    kb_store.close()
                for doc in documents:
                    did = str(doc.get("id") or doc.get("document_id") or "").strip()
                    if did:
                        doc_ids.add(did)
                    src = str(doc.get("source") or "").strip()
                    if src:
                        doc_sources.add(src.casefold())
                    title = str(doc.get("title") or "").strip()
                    if title:
                        keys.add(concept_match_key(title))
        except Exception as exc:
            logger.warning("Course document lookup unavailable for course filter: %s", exc)

        try:
            from graph.concept_store import ConceptStore
            from knowledge.paths import knowledge_path

            db_path = knowledge_path(workspace, "concept_graph.db")
            if os.path.isfile(db_path) and (doc_ids or doc_sources):
                cstore = ConceptStore(db_path)
                for concept in cstore.list_concepts(limit=1000):
                    source_doc_id = str(concept.get("document_id") or concept.get("source_document_id") or "").strip()
                    source_path = str(concept.get("source_path") or concept.get("document_path") or "").strip().casefold()
                    source_docs = {
                        str(s).strip().casefold()
                        for s in (concept.get("source_docs") or [])
                        if str(s).strip()
                    }
                    in_course = (
                        (source_doc_id and source_doc_id in doc_ids)
                        or (source_path and source_path in doc_sources)
                        or bool(source_docs & doc_sources)
                    )
                    if in_course:
                        name = str(concept.get("name") or "").strip()
                        if name:
                            keys.add(concept_match_key(name))
                        for alias in (concept.get("aliases") or []):
                            alias_str = str(alias or "").strip()
                            if alias_str:
                                keys.add(concept_match_key(alias_str))
        except Exception as exc:
            logger.warning("Concept graph lookup unavailable for course filter: %s", exc)
        return keys

    def _get_weakness_summary(
        self,
        workspace: str = ".",
        *,
        course_concept_keys: set[str] | None = None,
    ) -> str:
        """Get weakness summary from quiz review, optionally filtered by course."""
        try:
            from .engine import concept_match_key
            from quiz.review import QuizReviewer
            from quiz.store import QuizStore
            quiz_store = QuizStore(workspace)
            reviewer = QuizReviewer(quiz_store)
            analysis = reviewer.get_weakness_analysis()
            if course_concept_keys is not None:
                if not course_concept_keys:
                    return ""
                analysis = [
                    item for item in analysis
                    if concept_match_key(item.get("concept", "")) in course_concept_keys
                ]
            if not analysis:
                return ""
            lines = []
            for item in analysis[:10]:
                accuracy = 1.0 - item["error_rate"]
                lines.append(f"- {item['concept']}: 正确率 {accuracy:.0%}, 错题 {item['wrong_count']} 道")
            return "\n".join(lines)
        except Exception as exc:
            logger.warning("Weakness summary unavailable for learning plan: %s", exc)
            return ""

    def _get_mastery_summary(
        self,
        course: str | None = None,
        *,
        course_concept_keys: set[str] | None = None,
    ) -> str:
        """Get mastery overview, optionally filtered strictly by course."""
        if course is not None:
            if not course_concept_keys:
                return ""
            from .contract import mastery_states
            from .engine import concept_match_key

            filtered = [
                state for state in mastery_states(self.store)
                if concept_match_key(state.concept) in course_concept_keys
            ]
            if not filtered:
                return ""
            avg = sum(state.mastery for state in filtered) / len(filtered)
            lines = [f"已跟踪 {len(filtered)} 个课程知识点，平均掌握度 {avg:.0%}"]
            weakest = sorted(filtered, key=lambda s: (s.mastery, s.concept))[:5]
            if weakest:
                lines.append("最薄弱:")
                for w in weakest:
                    lines.append(f"  - {w.concept}: {w.mastery:.0%}")
            return "\n".join(lines)
        overview = self.progress.get_overview()
        if overview["total_concepts"] == 0:
            return ""
        lines = [f"已跟踪 {overview['total_concepts']} 个知识点，平均掌握度 {overview['average_mastery']:.0%}"]
        if overview["weakest"]:
            lines.append("最薄弱:")
            for w in overview["weakest"]:
                lines.append(f"  - {w['concept']}: {w['mastery']:.0%}")
        return "\n".join(lines)

    def _get_course_info(self, workspace: str, course: str | None = None) -> str:
        """Get course structure from the active SQLite knowledge index."""
        try:
            import os
            from knowledge.paths import knowledge_path
            from rag.sqlite_store import KBSQLiteStore

            if not os.path.isfile(knowledge_path(workspace, "knowledge.db")):
                return ""
            store = KBSQLiteStore(workspace)
            try:
                store.init_db()
                documents = store.list_documents(course=course)
            finally:
                store.close()
            sources = {
                str(document.get("source") or "").strip()
                for document in documents
                if document.get("source")
            }
            if not sources:
                return ""
            return f"可用资料 ({len(sources)} 个文件):\n" + "\n".join(f"- {s}" for s in sorted(sources))
        except Exception as exc:
            logger.warning("Course information unavailable for learning plan: %s", exc)
            return ""

    @staticmethod
    def _extract_weakness_concepts(weakness_info: str) -> list[str]:
        concepts: list[str] = []
        for line in (weakness_info or "").splitlines():
            if line.startswith("- "):
                concept = line.split(":", 1)[0].replace("- ", "", 1).strip()
                if concept:
                    concepts.append(concept)
        return concepts

    def _get_prerequisite_plan(
        self,
        workspace: str,
        goal: str,
        weakness_concepts: list[str],
    ) -> dict[str, Any]:
        """Read reviewed prerequisite relations without creating an empty concept DB."""
        empty = {"text": "", "ordered_concepts": [], "cycle_concepts": [], "has_cycles": False}
        try:
            from graph.concept_store import ConceptStore
            from graph.prerequisites import topological_prerequisite_order
            from knowledge.paths import knowledge_path

            db_path = knowledge_path(workspace, "concept_graph.db")
            if not os.path.isfile(db_path):
                return empty
            store = ConceptStore(db_path)
            concepts = store.list_concepts(limit=1000)
            relationships = store.list_relationships()
            topo = topological_prerequisite_order(
                concepts,
                relationships,
                scope_names=[goal, *weakness_concepts],
            )
            ordered = topo["ordered_concepts"]
            if not ordered:
                return empty
            lines = [f"建议前置学习顺序：{' → '.join(ordered)}"]
            if topo["edges"]:
                edge_text = "；".join(f"{u} -> {v}" for u, v in topo["edges"][:10])
                lines.append(f"关键前置依赖：{edge_text}")
            if topo["has_cycles"]:
                lines.append(
                    f"⚠ 检测到前置关系存在环：{'、'.join(topo['cycle_concepts'])}（请拆分交叉复习）"
                )
            return {
                "text": "\n".join(lines),
                "ordered_concepts": ordered,
                "cycle_concepts": topo["cycle_concepts"],
                "has_cycles": topo["has_cycles"],
            }
        except Exception as exc:
            logger.warning("Prerequisite order unavailable for learning plan: %s", exc)
            return empty

    def _generate_simple_plan(
        self,
        goal: str,
        weakness_info: str,
        course: str | None,
        deadline: str | None,
        *,
        ordered_concepts: list[str] | None = None,
        cycle_concepts: list[str] | None = None,
    ) -> LearningPlan:
        """Fallback: generate a basic plan ordered by reviewed prerequisites and weaknesses."""
        steps = []
        weak_concepts = self._extract_weakness_concepts(weakness_info)
        merged: list[str] = []
        seen_folded: set[str] = set()
        for name in [*(ordered_concepts or []), *weak_concepts]:
            cleaned = str(name or "").strip()
            folded = cleaned.casefold()
            if cleaned and folded not in seen_folded:
                seen_folded.add(folded)
                merged.append(cleaned)

        if merged:
            for i, concept in enumerate(merged[:7], 1):
                steps.append({
                    "day": i,
                    "date": "",
                    "topics": [concept],
                    "materials": [],
                    "tasks": [f"复习 {concept} 的相关笔记", f"做 3 道 {concept} 相关练习题"],
                    "review": [],
                })
        else:
            steps.append({
                "day": 1,
                "date": "",
                "topics": [goal],
                "materials": [],
                "tasks": [f"阅读 {goal} 相关资料", "完成 5 道练习题"],
                "review": [],
            })

        plan = LearningPlan(
            title=f"学习计划: {goal}",
            goal=goal,
            steps=steps,
            course=course,
            deadline=deadline,
            prerequisite_order=list(ordered_concepts or []),
            prerequisite_cycles=list(cycle_concepts or []),
        )
        plan.id = self.store.save_plan(plan)
        return plan

    @staticmethod
    def _parse_plan_json(text: str) -> dict:
        """Parse JSON plan from LLM response (shared implementation)."""
        from core.llm_json import parse_llm_object
        return parse_llm_object(text) or {}
