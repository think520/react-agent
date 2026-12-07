import json
import logging
import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher

from rag.retriever import search_index

from .schema import Question

logger = logging.getLogger(__name__)

WRONG_ANSWER_VARIANT_PROMPT = """你是一个错题变式生成器。请根据原题、用户的错误答案和原始资料，生成 1 道考察同一误区但问法不同的题目。

要求：
1. 不得原样复述原题，不得只替换少量词语。
2. 题目必须继续考察原题对应的知识点和用户暴露出的误区。
3. 答案和解析必须能够由给出的原始资料支持，不得补充资料外事实。
4. source_ids 只能使用原始资料中出现的来源编号。
5. 所有内容使用中文。

原题：{question}
原题类型：{question_type}
原题选项：{options}
正确答案：{answer}
用户错误答案：{wrong_answer}
原题解析：{explanation}
知识点：{concepts}

原始资料：
{material}

只输出一个严格 JSON 数组，字段与普通题目一致。"""

QUESTION_GENERATION_PROMPT = """你是一个题目生成器。请根据末尾提供的课程材料生成练习题。

要求：
1. 题型包括：single_choice（单选）、true_false（判断）、short_answer（简答）
2. 单选题：提供 4 个选项 A/B/C/D，答案是正确选项的字母
3. 判断题：答案是 "true" 或 "false"
4. 简答题：答案是简短的事实性短语
5. 题目应该考察理解能力，而不是死记硬背
6. 每道题标注相关概念名称
7. 分配难度：easy、medium、hard
8. 每道题提供 source_ids，只能选择课程材料中实际出现的来源编号
9. 所有内容用中文

严格按以下 JSON 数组格式输出，不要添加 markdown 代码块或其他文字：
[
  {{
    "type": "single_choice",
    "question": "Dijkstra 算法采用什么策略？",
    "options": ["A. 分治法", "B. 贪心策略", "C. 动态规划", "D. 回溯法"],
    "answer": "B",
    "explanation": "Dijkstra 算法每次选择距离最小的未访问顶点，属于贪心策略。",
    "concepts": ["Dijkstra 算法", "贪心算法"],
    "difficulty": "easy",
    "source_ids": ["S1"]
  }}
]

---
生成题量：{count} 道

个性化要求：
{personalization}

课程材料：
{material}"""

# S6 (D9): the third source of bank questions -- extract questions that already
# exist on the page instead of authoring new ones. Returning an empty array is a
# valid, visible outcome: the page simply had no ready-made questions.
WEB_QUESTION_EXTRACTION_PROMPT = """你是一个题目提取器。下面是联网读到的网页正文。

你的任务：**只提取这些网页上已经存在的题目**（教材练习、课程测验、博客/文档里的练习题等），
照原样保留题面与选项，**不要自己编写新题**，**不要改写题面**。

规则：
1. 只收真正成形的题目；正文里的知识点陈述、小标题、代码注释都不算题
2. 原文给了答案就照抄；原文没给就根据同一页内容推断，并在 explanation 里写明「答案由原文推断」
3. 保留原文的题型：single_choice（单选，options 用 "A. xxx" 形式）、true_false、short_answer
4. 每道题标注 concepts（原文出现的概念名）与 difficulty（easy/medium/hard）
5. 每道题提供 source_ids，只能选下面实际出现的来源编号
6. 所有内容用中文；原文是英文时题面也保持原文语言

最多提取 {count} 道。**如果这些网页里没有现成的题目，就返回空数组 []**，不要凑数。

网页正文：
{material}

严格按以下 JSON 数组格式输出，不要添加 markdown 代码块或其他文字：
[
  {{
    "type": "single_choice",
    "question": "Dijkstra 算法采用什么策略？",
    "options": ["A. 分治法", "B. 贪心策略", "C. 动态规划", "D. 回溯法"],
    "answer": "B",
    "explanation": "原文第 2 节给出的答案。",
    "concepts": ["Dijkstra 算法"],
    "difficulty": "easy",
    "source_ids": ["S1"]
  }}
]"""


def _parse_json_from_llm(text: str) -> list[dict]:
    """Extract and parse a JSON array from an LLM response."""
    from core.llm_json import parse_llm_array
    return parse_llm_array(text)


def _validate_question(item: dict) -> bool:
    """Check that a parsed dict has the minimum required fields."""
    required = {"type", "question", "answer"}
    if not required.issubset(item.keys()):
        return False
    if item["type"] not in ("single_choice", "true_false", "short_answer"):
        return False
    if not item["question"] or not item["answer"]:
        return False
    return True


class QuestionGenerator:
    def __init__(self, workspace: str, llm_provider):
        self.workspace = workspace
        self.llm = llm_provider
        self.resolved_query = ""
        self.failure_kind = ""
        self.personalization_context = ""

    def _question_items(self, material: str, count: int) -> list[dict]:
        prompt = QUESTION_GENERATION_PROMPT.format(
            count=count,
            material=material,
            personalization=self.personalization_context or "无。按资料本身生成题目。",
        )
        for attempt in range(2):
            try:
                messages = [{"role": "user", "content": prompt}]
                if attempt:
                    messages[0]["content"] += (
                        "\n\n上一次返回没有形成可解析的题目数组。请重新生成，只输出严格 JSON 数组，"
                        "不要使用 Markdown 代码块，不要添加解释文字。"
                    )
                response = self.llm.complete(messages)
                raw_text = response.content if hasattr(response, "content") else str(response)
            except Exception as exc:
                logger.error("LLM call failed during question generation: %s", exc)
                self.failure_kind = "model_error"
                return []
            parsed = [item for item in _parse_json_from_llm(raw_text) if _validate_question(item)]
            if parsed:
                return parsed
        self.failure_kind = "invalid_model_output"
        return []

    @staticmethod
    def _normalized_label(value: str) -> str:
        normalized = unicodedata.normalize("NFKC", value).casefold()
        return re.sub(r"[^\w\u3400-\u9fff]+", "", normalized)

    def _fallback_documents(self, query: str, document_ids: list[str] | None) -> tuple[list[dict], str]:
        from service.kb_service import KBService

        service = KBService(self.workspace)
        documents = service.list_documents(collection="material").get("documents", [])
        if document_ids:
            allowed = set(document_ids)
            matched = [item for item in documents if item.get("document_id") in allowed]
            resolved = query
        else:
            needle = self._normalized_label(query)
            scored = []
            for document in documents:
                values = [document.get("title"), document.get("course"), document.get("source")]
                best = 0.0
                for raw in values:
                    candidate = self._normalized_label(str(raw or ""))
                    if not needle or not candidate:
                        continue
                    score = 0.96 if needle in candidate or candidate in needle else SequenceMatcher(None, needle, candidate).ratio()
                    best = max(best, score)
                if best >= 0.72:
                    scored.append((best, document))
            scored.sort(key=lambda item: (-item[0], str(item[1].get("title") or item[1].get("source") or "")))
            matched = [item[1] for item in scored[:3]]
            resolved = str(matched[0].get("title") or query) if matched else query

        chunks = []
        remaining = 18_000
        for document in matched:
            detail = service.get_document(str(document.get("document_id") or ""))
            if not detail.get("ok"):
                continue
            for section in detail.get("sections", []):
                text = str(section.get("text") or "").strip()
                if not text or remaining <= 0 or len(chunks) >= 8:
                    continue
                text = text[:remaining]
                chunks.append({
                    "chunk_id": section.get("chunk_id"),
                    "document_id": document.get("document_id"),
                    "title": document.get("title") or document.get("source"),
                    "source": document.get("source") or document.get("title") or "local material",
                    "text": text,
                    "metadata": {
                        "title": document.get("title"),
                        "heading_text": section.get("heading"),
                        "page_start": section.get("page_start"),
                        "slide_start": section.get("slide_start"),
                    },
                })
                remaining -= len(text)
                if len(chunks) >= 8:
                    break
        return chunks, resolved

    def generate_from_chunks(
        self, chunks: list[dict], count: int = 5
    ) -> list[Question]:
        """Generate questions from RAG search results."""
        if not chunks:
            return []

        # Build material text from chunks (sorted deterministically for KV prefix cache reuse)
        selected_chunks = sorted(
            chunks[:10],
            key=lambda c: (
                str(c.get("document_id") or ""),
                str(c.get("chunk_id") or ""),
                str(c.get("source") or ""),
            ),
        )
        material_parts = []
        source_refs: dict[str, dict] = {}
        for i, chunk in enumerate(selected_chunks, 1):
            source_id = f"S{i}"
            source = chunk.get("source", "unknown")
            text = chunk.get("text", "")
            metadata = chunk.get("metadata") or {}
            source_refs[source_id] = {
                "source_type": "local",
                "source_id": str(chunk.get("chunk_id") or source_id),
                "title": str(chunk.get("title") or metadata.get("title") or source),
                "document_id": chunk.get("document_id"),
                "chunk_id": chunk.get("chunk_id"),
                "heading": metadata.get("heading_text") or chunk.get("heading_text"),
                "page": metadata.get("page_start") or chunk.get("page_start"),
                "slide": metadata.get("slide_start") or chunk.get("slide_start"),
            }
            material_parts.append(f"[来源 {source_id}: {source}]\n{text}")
        material = "\n\n".join(material_parts)

        parsed = self._question_items(material, count)
        questions = []
        for item in parsed:
            if not _validate_question(item):
                logger.warning("Skipping invalid question item: %s", item.get("question", "?"))
                continue
            selected_sources = [
                source_refs[source_id]
                for source_id in item.get("source_ids", [])
                if source_id in source_refs
            ]
            if not selected_sources:
                selected_sources = list(source_refs.values())[:3]

            questions.append(Question(
                type=item["type"],
                question=item["question"],
                options=item.get("options", []),
                answer=item["answer"],
                explanation=item.get("explanation", ""),
                concepts=item.get("concepts", []),
                difficulty=item.get("difficulty", "medium"),
                source=selected_sources[0]["title"] if selected_sources else "",
                attribution_kind="local_extension" if selected_sources else "unverified",
                sources=selected_sources,
                created_at=datetime.now(timezone.utc).isoformat(),
            ))

        return questions[:count]

    def generate_from_web_evidence(
        self,
        evidence_content: str,
        sources: list[dict],
        count: int = 5,
    ) -> list[Question]:
        """Generate web-grounded questions from confirmed evidence snapshots."""
        if not evidence_content or not sources:
            return []
        source_refs = {f"S{index}": source for index, source in enumerate(sources, 1)}
        material = evidence_content
        for index in range(len(sources), 0, -1):
            material = material.replace(f"[Web source {index}:", f"[来源 S{index}:")
        questions = []
        for item in self._question_items(material, count):
            selected_sources = [source_refs[value] for value in item.get("source_ids", []) if value in source_refs]
            if not selected_sources:
                selected_sources = list(source_refs.values())[:3]
            questions.append(Question(
                type=item["type"], question=item["question"], options=item.get("options", []),
                answer=item["answer"], explanation=item.get("explanation", ""),
                concepts=item.get("concepts", []), difficulty=item.get("difficulty", "medium"),
                source=selected_sources[0]["title"] if selected_sources else "",
                attribution_kind="web" if selected_sources else "unverified",
                sources=selected_sources,
                created_at=datetime.now(timezone.utc).isoformat(),
            ))
        return questions[:count]

    def extract_questions_from_web_evidence(
        self,
        evidence_content: str,
        sources: list[dict],
        count: int = 5,
    ) -> list[Question]:
        """S6: pull the questions a page already contains, rather than writing new ones."""
        if not evidence_content or not sources:
            return []
        source_refs = {f"S{index}": source for index, source in enumerate(sources, 1)}
        material = evidence_content
        for index in range(len(sources), 0, -1):
            material = material.replace(f"[Web source {index}:", f"[来源 S{index}:")
        prompt = WEB_QUESTION_EXTRACTION_PROMPT.format(count=count, material=material)
        response = self.llm.complete([{"role": "user", "content": prompt}])
        questions = []
        for item in _parse_json_from_llm(response.content or ""):
            if not _validate_question(item):
                continue
            selected_sources = [
                source_refs[value] for value in item.get("source_ids", []) if value in source_refs
            ]
            if not selected_sources:
                selected_sources = list(source_refs.values())[:1]
            # D9: the question text belongs to the page, not to Bobodan. The marker
            # travels with the source refs so export can exclude or label it later.
            # D9 keeps attribution_kind="web" here too, same as a web-grounded question.
            marked_sources = [dict(source, third_party=True) for source in selected_sources]
            questions.append(Question(
                type=item["type"], question=item["question"], options=item.get("options", []),
                answer=item["answer"], explanation=item.get("explanation", ""),
                concepts=item.get("concepts", []), difficulty=item.get("difficulty", "medium"),
                source=marked_sources[0]["title"] if marked_sources else "",
                attribution_kind="web" if marked_sources else "unverified",
                sources=marked_sources,
                created_at=datetime.now(timezone.utc).isoformat(),
            ))
        return questions[:count]

    def generate_wrong_answer_variant(
        self,
        original: Question,
        wrong_answer: str,
        chunks: list[dict],
    ) -> Question | None:
        """Generate a different formulation targeting the same misconception."""
        if not chunks:
            self.failure_kind = "no_evidence"
            return None

        source_refs: dict[str, dict] = {}
        material_parts: list[str] = []
        for index, chunk in enumerate(chunks[:6], 1):
            source_id = f"S{index}"
            source = str(chunk.get("source") or chunk.get("title") or "本地资料")
            metadata = chunk.get("metadata") or {}
            source_refs[source_id] = {
                "source_type": "local",
                "source_id": str(chunk.get("chunk_id") or source_id),
                "title": str(chunk.get("title") or metadata.get("title") or source),
                "document_id": chunk.get("document_id"),
                "chunk_id": chunk.get("chunk_id"),
                "heading": metadata.get("heading_text") or chunk.get("heading_text"),
                "page": metadata.get("page_start") or chunk.get("page_start"),
                "slide": metadata.get("slide_start") or chunk.get("slide_start"),
            }
            material_parts.append(f"[来源 {source_id}: {source}]\n{chunk.get('text', '')}")

        prompt = WRONG_ANSWER_VARIANT_PROMPT.format(
            question=original.question,
            question_type=original.type,
            options="；".join(original.options),
            answer=original.answer,
            wrong_answer=wrong_answer,
            explanation=original.explanation,
            concepts="、".join(original.concepts),
            material="\n\n".join(material_parts),
        )
        response = self.llm.complete([{"role": "user", "content": prompt}])
        raw_text = response.content if hasattr(response, "content") else str(response)
        items = [item for item in _parse_json_from_llm(raw_text) if _validate_question(item)]
        original_label = self._normalized_label(original.question)
        item = next(
            (candidate for candidate in items if self._normalized_label(candidate["question"]) != original_label),
            None,
        )
        if not item:
            self.failure_kind = "invalid_model_output"
            return None

        selected_sources = [
            source_refs[source_id]
            for source_id in item.get("source_ids", [])
            if source_id in source_refs
        ] or list(source_refs.values())[:3]
        return Question(
            type=item["type"],
            question=item["question"],
            options=item.get("options", []),
            answer=item["answer"],
            explanation=item.get("explanation", ""),
            concepts=item.get("concepts") or original.concepts,
            difficulty=item.get("difficulty", original.difficulty),
            source=selected_sources[0]["title"] if selected_sources else original.source,
            attribution_kind="local_extension",
            sources=selected_sources,
            created_at=datetime.now(timezone.utc).isoformat(),
        )

    def generate_from_query(
        self,
        query: str,
        course: str | None = None,
        count: int = 5,
        document_ids: list[str] | None = None,
    ) -> list[Question]:
        """Search RAG for relevant chunks, then generate questions."""
        self.resolved_query = query
        self.failure_kind = ""
        try:
            if document_ids:
                from service.kb_service import KBService
                result = KBService(self.workspace).search(
                    query=query,
                    course=course,
                    top_k=8,
                    document_ids=document_ids,
                )
                chunks = result.get("results", []) if result.get("ok") else []
            else:
                chunks = search_index(self.workspace, query, course=course, top_k=8)
        except Exception as e:
            logger.error("RAG search failed: %s", e)
            chunks = []

        if not chunks:
            chunks, self.resolved_query = self._fallback_documents(query, document_ids)
        if not chunks:
            logger.warning("No relevant chunks found for query: %s", query)
            self.failure_kind = "no_evidence"
            return []

        return self.generate_from_chunks(chunks, count=count)
