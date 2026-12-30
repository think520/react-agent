import hashlib
import json
import logging
import random
import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Sequence

from rag.retriever import search_index

from .schema import Question

logger = logging.getLogger(__name__)

WRONG_ANSWER_VARIANT_SYSTEM_PROMPT = """你是一个错题变式生成器。请根据提供的原始资料、原题和用户的错误答案，生成 1 道考察同一误区但问法不同的题目。

要求：
1. 不得原样复述原题，不得只替换少量词语。
2. 题目必须继续考察原题对应的知识点和用户暴露出的误区。
3. 答案和解析必须能够由给出的原始资料支持，不得补充资料外事实。
4. source_ids 只能使用原始资料中出现的来源编号。
5. 所有内容使用中文。
6. 涉及数学公式、希腊字母、上下标或推导箭头时，必须使用标准 LaTeX 语法（行内 `$...$`、独立公式 `$$...$$`），JSON 字符串中的反斜杠请双写转义（如 `\\frac`、`\\xi`、`\\Rightarrow`）。

只输出一个严格 JSON 数组，字段与普通题目一致。"""

WRONG_ANSWER_VARIANT_USER_PROMPT = """原始资料：
{material}

---
原题：{question}
原题类型：{question_type}
原题选项：{options}
正确答案：{answer}
用户错误答案：{wrong_answer}
原题解析：{explanation}
知识点：{concepts}"""

WRONG_ANSWER_VARIANT_PROMPT = WRONG_ANSWER_VARIANT_SYSTEM_PROMPT + "\n\n---\n" + WRONG_ANSWER_VARIANT_USER_PROMPT

QUESTION_GENERATION_SYSTEM_PROMPT = """你是一个题目生成器。请根据用户消息中提供的课程材料生成练习题。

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
10. 解析直接说明知识原理，不要引用选项字母（例如不要写“选 B”）
11. 生成多道题时应覆盖不同知识点或侧面，避免重复考察同一结论
12. 涉及数学公式、希腊字母、上下标或推导箭头时，题干、选项与解析中必须使用标准 LaTeX 语法（行内 `$...$`、独立公式 `$$...$$`），JSON 字符串中的反斜杠请双写转义（如 `\\frac`、`\\xi`、`\\Rightarrow`）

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
]"""

QUESTION_GENERATION_USER_PROMPT = """课程材料：
{material}

---
生成题量：{count} 道

个性化要求：
{personalization}
{constraints}"""

QUESTION_GENERATION_PROMPT = QUESTION_GENERATION_SYSTEM_PROMPT + "\n\n---\n" + QUESTION_GENERATION_USER_PROMPT

# S6 (D9): the third source of bank questions -- extract questions that already
# exist on the page instead of authoring new ones. Returning an empty array is a
# valid, visible outcome: the page simply had no ready-made questions.
WEB_QUESTION_EXTRACTION_SYSTEM_PROMPT = """你是一个题目提取器。用户消息中是联网读到的网页正文。

你的任务：**只提取这些网页上已经存在的题目**（教材练习、课程测验、博客/文档里的练习题等），
照原样保留题面与选项，**不要自己编写新题**，**不要改写题面**。

规则：
1. 只收真正成形的题目；正文里的知识点陈述、小标题、代码注释都不算题
2. 原文给了答案就照抄；原文没给就根据同一页内容推断，并在 explanation 里写明「答案由原文推断」
3. 保留原文的题型：single_choice（单选，options 用 "A. xxx" 形式）、true_false、short_answer
4. 每道题标注 concepts（原文出现的概念名）与 difficulty（easy/medium/hard）
5. 每道题提供 source_ids，只能选下面实际出现的来源编号
6. 所有内容用中文；原文是英文时题面也保持原文语言
7. 原文含数学公式、希腊字母或推导箭头时，保留或规范为标准 LaTeX（行内 `$...$`、独立公式 `$$...$$`），JSON 字符串中的反斜杠请双写转义

**如果这些网页里没有现成的题目，就返回空数组 []**，不要凑数。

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

WEB_QUESTION_EXTRACTION_USER_PROMPT = """网页正文：
{material}

---
最多提取 {count} 道。"""

WEB_QUESTION_EXTRACTION_PROMPT = WEB_QUESTION_EXTRACTION_SYSTEM_PROMPT + "\n\n---\n" + WEB_QUESTION_EXTRACTION_USER_PROMPT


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


_OPTION_PREFIX_RE = re.compile(r"^\s*([A-Ha-h])\s*([.、,，)）:：])\s*(.*)$")
_SELF_REF_OPTION_RE = re.compile(
    r"以上(?:都|均|全|选项|说法|各项)|都不对|均正确|均错误|全对|全错|"
    r"all of the above|none of the above|both\s+[A-H]\s+and\s+[A-H]|"
    r"(?<![A-Za-z])[A-H]\s*[和与及、/]\s*[A-H](?![A-Za-z])",
    re.IGNORECASE,
)
_EXPLANATION_LETTER_REF_RE = re.compile(
    r"(?:选项|答案[是为]?|应选|故选|选)\s*[A-Ha-h](?![A-Za-z0-9])|"
    r"(?<![A-Za-z0-9])[A-H]\s*(?:选项|项|正确|错误|不对)",
)


def rebalance_single_choice(
    question_text: str,
    options: list[str],
    answer: str,
    explanation: str = "",
) -> tuple[list[str], str]:
    """Deterministically shuffle single-choice options to eliminate LLM answer-position bias.

    Skips shuffling when options self-reference other letters (e.g. "以上都对") or
    when the explanation explicitly refers to an option letter.
    """
    if not options or len(options) < 2 or len(options) > 8:
        return list(options), answer
    ans_letter = unicodedata.normalize("NFKC", str(answer or "")).strip().upper()
    if len(ans_letter) != 1 or not ("A" <= ans_letter <= "H"):
        return list(options), answer
    ans_idx = ord(ans_letter) - ord("A")
    if ans_idx >= len(options):
        return list(options), answer
    if explanation and _EXPLANATION_LETTER_REF_RE.search(explanation):
        return list(options), ans_letter

    parsed_bodies: list[str] = []
    had_labels = False
    for opt in options:
        text = str(opt or "").strip()
        match = _OPTION_PREFIX_RE.match(text)
        if match:
            had_labels = True
            body = match.group(3).strip()
        else:
            body = text
        if not body or _SELF_REF_OPTION_RE.search(body):
            return list(options), ans_letter
        parsed_bodies.append(body)

    # Deduplicate check: if option bodies are not distinct, don't scramble blindly
    if len({b.casefold() for b in parsed_bodies}) < len(parsed_bodies):
        return list(options), ans_letter

    seed_material = f"{question_text}\n" + "\n".join(parsed_bodies)
    seed = int.from_bytes(hashlib.sha256(seed_material.encode("utf-8")).digest()[:8], "big")
    order = list(range(len(parsed_bodies)))
    random.Random(seed).shuffle(order)

    new_options: list[str] = []
    new_answer = ans_letter
    for new_pos, old_pos in enumerate(order):
        letter = chr(ord("A") + new_pos)
        body = parsed_bodies[old_pos]
        new_options.append(f"{letter}. {body}" if had_labels else body)
        if old_pos == ans_idx:
            new_answer = letter
    return new_options, new_answer


def _dedupe_chunks_by_text(chunks: Sequence[dict]) -> list[dict]:
    """Deduplicate identical chunk texts (e.g. synced mirrors) while preserving rank order."""
    seen_hashes: set[str] = set()
    unique: list[dict] = []
    for chunk in chunks:
        raw = str(chunk.get("text") or "")
        normalized = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", raw)).strip()
        if normalized:
            digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
        unique.append(chunk)
    return unique


def _is_near_duplicate_stem(
    candidate: str,
    existing: Sequence[str],
    threshold: float = 0.78,
) -> bool:
    cand_norm = QuestionGenerator._normalized_label(candidate)
    if not cand_norm:
        return False
    for prior in existing:
        prior_norm = QuestionGenerator._normalized_label(prior)
        if not prior_norm:
            continue
        if cand_norm == prior_norm:
            return True
        if min(len(cand_norm), len(prior_norm)) >= 10 and (
            cand_norm in prior_norm or prior_norm in cand_norm
        ):
            return True
        if SequenceMatcher(None, cand_norm, prior_norm).ratio() >= threshold:
            return True
    return False


class QuestionGenerator:
    def __init__(self, workspace: str, llm_provider, *, config: dict | None = None):
        self.workspace = workspace
        self.llm = llm_provider
        self.config = config
        self.resolved_query = ""
        self.failure_kind = ""
        self.personalization_context = ""
        self.focus_topic = ""
        self.preferred_type = ""
        self.preferred_difficulty = ""
        self.avoid_questions: list[str] = []

    def _plan_constraints_block(self) -> str:
        lines: list[str] = []
        if self.focus_topic:
            lines.append(f"本题聚焦知识点：{self.focus_topic}")
        if self.preferred_type in ("single_choice", "true_false", "short_answer"):
            lines.append(f"优先使用题型：{self.preferred_type}")
        if self.preferred_difficulty in ("easy", "medium", "hard"):
            lines.append(f"目标难度：{self.preferred_difficulty}")
        avoid = [q.strip() for q in (self.avoid_questions or []) if str(q).strip()]
        if avoid:
            bullet_list = "；".join(avoid[-8:])
            lines.append(f"避免与以下已出题干重复或高度雷同：{bullet_list}")
        if not lines:
            return ""
        return "\n出题约束：\n" + "\n".join(lines) + "\n"

    def _question_items(self, material: str, count: int) -> list[dict]:
        user_prompt = QUESTION_GENERATION_USER_PROMPT.format(
            count=count,
            material=material,
            personalization=(self.personalization_context or "").strip() or "无。按资料本身生成题目。",
            constraints=self._plan_constraints_block(),
        )
        for attempt in range(2):
            try:
                current_user = user_prompt
                if attempt:
                    current_user += (
                        "\n\n上一次返回没有形成可解析的题目数组。请重新生成，只输出严格 JSON 数组，"
                        "不要使用 Markdown 代码块，不要添加解释文字。"
                    )
                messages = [
                    {"role": "system", "content": QUESTION_GENERATION_SYSTEM_PROMPT},
                    {"role": "user", "content": current_user},
                ]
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
        all_sections: list[tuple[dict, dict]] = []
        for document in matched:
            detail = service.get_document(str(document.get("document_id") or ""))
            if not detail.get("ok"):
                continue
            for section in detail.get("sections", []):
                text = str(section.get("text") or "").strip()
                if text:
                    all_sections.append((document, section))
        # Diversify beyond the first 8 chunks via even stride sampling across the document.
        if len(all_sections) > 8:
            stride = (len(all_sections) - 1) / 7.0
            sampled_indices = sorted({round(i * stride) for i in range(8)})
            selected_sections = [all_sections[i] for i in sampled_indices]
        else:
            selected_sections = all_sections
        for document, section in selected_sections:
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

        # Deduplicate mirrored chunks before slicing, then sort deterministically for KV cache reuse
        deduped_chunks = _dedupe_chunks_by_text(chunks)
        selected_chunks = sorted(
            deduped_chunks[:10],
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
        seen_stems: list[str] = list(self.avoid_questions or [])
        for item in parsed:
            if not _validate_question(item):
                logger.warning("Skipping invalid question item: %s", item.get("question", "?"))
                continue
            if _is_near_duplicate_stem(str(item["question"]), seen_stems):
                logger.info("Skipping near-duplicate generated question: %s", item.get("question", "?"))
                continue
            selected_sources = [
                source_refs[source_id]
                for source_id in item.get("source_ids", [])
                if source_id in source_refs
            ]
            if not selected_sources:
                selected_sources = list(source_refs.values())[:3]

            q_options = list(item.get("options", []))
            q_answer = item["answer"]
            q_explanation = item.get("explanation", "")
            if item["type"] == "single_choice":
                q_options, q_answer = rebalance_single_choice(
                    item["question"], q_options, q_answer, q_explanation
                )

            seen_stems.append(str(item["question"]))
            questions.append(Question(
                type=item["type"],
                question=item["question"],
                options=q_options,
                answer=q_answer,
                explanation=q_explanation,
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
        seen_stems: list[str] = list(self.avoid_questions or [])
        for item in self._question_items(material, count):
            if _is_near_duplicate_stem(str(item["question"]), seen_stems):
                continue
            selected_sources = [source_refs[value] for value in item.get("source_ids", []) if value in source_refs]
            if not selected_sources:
                selected_sources = list(source_refs.values())[:3]
            q_options = list(item.get("options", []))
            q_answer = item["answer"]
            q_explanation = item.get("explanation", "")
            if item["type"] == "single_choice":
                q_options, q_answer = rebalance_single_choice(
                    item["question"], q_options, q_answer, q_explanation
                )
            seen_stems.append(str(item["question"]))
            questions.append(Question(
                type=item["type"], question=item["question"], options=q_options,
                answer=q_answer, explanation=q_explanation,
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
        user_prompt = WEB_QUESTION_EXTRACTION_USER_PROMPT.format(count=count, material=material)
        response = self.llm.complete([
            {"role": "system", "content": WEB_QUESTION_EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ])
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

        user_prompt = WRONG_ANSWER_VARIANT_USER_PROMPT.format(
            question=original.question,
            question_type=original.type,
            options="；".join(original.options),
            answer=original.answer,
            wrong_answer=wrong_answer,
            explanation=original.explanation,
            concepts="、".join(original.concepts),
            material="\n\n".join(material_parts),
        )
        item = None
        for attempt in range(2):
            current_user = user_prompt
            if attempt:
                current_user += (
                    "\n\n上一次返回无法解析或与原题过于雷同。请换一种提问角度重新生成 1 道变式题，"
                    "只输出严格 JSON 数组，不要使用 Markdown 代码块，不要添加解释文字。"
                )
            try:
                response = self.llm.complete([
                    {"role": "system", "content": WRONG_ANSWER_VARIANT_SYSTEM_PROMPT},
                    {"role": "user", "content": current_user},
                ])
                raw_text = response.content if hasattr(response, "content") else str(response)
            except Exception as exc:
                logger.warning("Wrong-answer variant LLM call failed (attempt %d): %s", attempt + 1, exc)
                self.failure_kind = "model_error"
                return None
            items = [cand for cand in _parse_json_from_llm(raw_text) if _validate_question(cand)]
            item = next(
                (
                    cand for cand in items
                    if not _is_near_duplicate_stem(str(cand["question"]), [original.question])
                ),
                None,
            )
            if item is not None:
                break
        if not item:
            self.failure_kind = "invalid_model_output"
            return None

        selected_sources = [
            source_refs[source_id]
            for source_id in item.get("source_ids", [])
            if source_id in source_refs
        ] or list(source_refs.values())[:3]
        q_options = list(item.get("options", []))
        q_answer = item["answer"]
        q_explanation = item.get("explanation", "")
        if item["type"] == "single_choice":
            q_options, q_answer = rebalance_single_choice(
                item["question"], q_options, q_answer, q_explanation
            )
        return Question(
            type=item["type"],
            question=item["question"],
            options=q_options,
            answer=q_answer,
            explanation=q_explanation,
            concepts=item.get("concepts") or original.concepts,
            difficulty=item.get("difficulty", original.difficulty),
            source=selected_sources[0]["title"] if selected_sources else original.source,
            attribution_kind="local_extension",
            sources=selected_sources,
            created_at=datetime.now(timezone.utc).isoformat(),
        )

    def generate_from_notes(
        self,
        note_items: list[dict],
        count: int = 3,
    ) -> list[Question]:
        """Generate consolidation questions from personal notes or highlights.

        Explicitly tagged ``attribution_kind="personal_note"`` so personal notes
        NEVER masquerade as original textbook/material ``[Sxxxxxx]`` evidence.
        """
        cleaned_items = [
            item for item in (note_items or [])
            if str(item.get("text") or "").strip()
        ]
        if not cleaned_items or self.llm is None:
            self.failure_kind = "no_evidence" if not cleaned_items else "model_error"
            return []

        parts: list[str] = []
        source_refs: dict[str, dict] = {}
        for idx, item in enumerate(cleaned_items[:12], 1):
            sid = f"N{idx}"
            title = str(item.get("title") or "个人笔记").strip()
            text = str(item.get("text") or "").strip()[:1800]
            parts.append(f"[个人笔记 {sid}: {title}]\n{text}")
            source_refs[sid] = {
                "source_id": sid,
                "source_kind": "personal_note",
                "title": title,
                "source": str(item.get("source") or f"personal_note:{item.get('id') or idx}"),
                "excerpt": text[:240],
                "document_id": item.get("document_id") or "",
                "anchor_id": item.get("anchor_id") or "",
            }

        material = "\n\n---\n\n".join(parts)
        questions: list[Question] = []
        seen_stems: list[str] = list(self.avoid_questions or [])
        for item in self._question_items(material, count):
            if _is_near_duplicate_stem(str(item["question"]), seen_stems):
                continue
            selected_sources = [
                source_refs[sid] for sid in item.get("source_ids", []) if sid in source_refs
            ] or list(source_refs.values())[:2]
            q_options = list(item.get("options", []))
            q_answer = item["answer"]
            q_explanation = item.get("explanation", "")
            if item["type"] == "single_choice":
                q_options, q_answer = rebalance_single_choice(
                    item["question"], q_options, q_answer, q_explanation
                )
            seen_stems.append(str(item["question"]))
            questions.append(Question(
                type=item["type"],
                question=item["question"],
                options=q_options,
                answer=q_answer,
                explanation=q_explanation,
                concepts=item.get("concepts", []),
                difficulty=item.get("difficulty", "medium"),
                source=selected_sources[0]["title"] if selected_sources else "个人笔记",
                attribution_kind="personal_note",
                sources=selected_sources,
                created_at=datetime.now(timezone.utc).isoformat(),
            ))
        return questions[:count]

    def generate_from_query(
        self,
        query: str,
        course: str | None = None,
        count: int = 5,
        document_ids: list[str] | None = None,
    ) -> list[Question]:
        """Search RAG for relevant chunks (material-only, config-aware), then generate questions."""
        self.resolved_query = query
        self.failure_kind = ""
        try:
            from service.kb_service import KBService

            result = KBService(self.workspace).search(
                query=query,
                course=course,
                top_k=8,
                document_ids=document_ids,
                collection="material",
                config=self.config,
            )
            if result.get("ok"):
                if result.get("evidence_status") == "weak_hit":
                    chunks = []
                else:
                    chunks = list(result.get("results") or [])
            else:
                chunks = []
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
