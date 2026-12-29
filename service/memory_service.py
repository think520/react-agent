"""Structured personal-knowledge service and legacy import boundary."""

from __future__ import annotations

import re
from typing import Any

from service._result import err as _err, ok as _ok


class MemoryService:
    """Personal-knowledge service backed by the process-wide SQLite pool."""

    def __init__(self, workspace: str = ".", home: str | None = None, legacy_workspace: str | None = None):
        self.workspace = workspace
        self.home = home
        self.legacy_workspace = legacy_workspace or workspace
        self._store = None

    def _personal_store(self):
        if self._store is None:
            from memory.personal_store import PersonalKnowledgeStore
            self._store = PersonalKnowledgeStore(self.workspace, home=self.home)
        return self._store

    def close(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    # --- Structured personal knowledge ---

    def overview(self) -> dict[str, Any]:
        return _ok(**self._personal_store().overview())

    def list_knowledge(self, scope: str = "all", query: str = "", kind: str | None = None,
                       limit: int = 100) -> dict[str, Any]:
        return _ok(items=self._personal_store().list_items(scope=scope, query=query, kind=kind, limit=limit))

    def list_knowledge_by_document(self, document_id: str, limit: int = 50) -> dict[str, Any]:
        return _ok(items=self._personal_store().list_by_reference(document_id, limit=limit))

    def create_knowledge(self, *, scope: str, kind: str, title: str, content: str,
                         pinned: bool = False, evidence: list[dict] | None = None,
                         references: list[dict] | None = None,
                         assets: list[dict] | None = None) -> dict[str, Any]:
        if self.contains_secret(f"{title}\n{content}"):
            return _err("Passwords, API keys, tokens, and other secrets cannot be saved as personal knowledge.")
        try:
            item = self._personal_store().create_item(
                scope=scope, kind=kind, title=title, content=content,
                pinned=pinned, evidence=evidence, references=references, assets=assets,
            )
        except ValueError as exc:
            return _err(str(exc))
        return _ok(item=item)

    def get_knowledge(self, item_id: str) -> dict[str, Any]:
        item = self._personal_store().get_item(item_id)
        return _ok(item=item) if item else _err("Personal knowledge item not found", code="knowledge_item_not_found")

    def update_knowledge(self, item_id: str, revision: int, patch: dict[str, Any]) -> dict[str, Any]:
        proposed_text = "\n".join(str(patch.get(key) or "") for key in ("title", "content") if key in patch)
        if self.contains_secret(proposed_text):
            return _err("Secrets cannot be saved as personal knowledge.")
        try:
            item = self._personal_store().update_item(item_id, revision, patch)
        except FileNotFoundError as exc:
            return _err(str(exc), code="knowledge_item_not_found")
        except RuntimeError:
            return _err(
                "Personal knowledge changed in another request. Reload and try again.",
                code="knowledge_revision_conflict",
            )
        except ValueError as exc:
            return _err(str(exc))
        return _ok(item=item)

    def delete_knowledge(self, item_id: str) -> dict[str, Any]:
        if not self._personal_store().delete_item(item_id):
            return _err("Personal knowledge item not found", code="knowledge_item_not_found")
        return _ok(deleted=True, item_id=item_id)

    def list_candidates(self, status: str = "pending", scope: str = "all", limit: int = 100) -> dict[str, Any]:
        return _ok(candidates=self._personal_store().list_candidates(status=status, scope=scope, limit=limit))

    def add_candidate(self, **values: Any) -> dict[str, Any]:
        if self.contains_secret(f"{values.get('title') or ''}\n{values.get('content') or ''}"):
            return _err("Secrets cannot be stored as memory candidates.")
        try:
            candidate = self._personal_store().add_candidate(**values)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(candidate=candidate, duplicate=candidate is None)

    def confirm_candidate(self, candidate_id: str, edits: dict[str, Any] | None = None) -> dict[str, Any]:
        edits = edits or {}
        store = self._personal_store()
        candidate = store.get_candidate(candidate_id)
        proposed_title = edits.get("title", candidate.get("title") if candidate else "")
        proposed_content = edits.get("content", candidate.get("content") if candidate else "")
        if self.contains_secret(f"{proposed_title or ''}\n{proposed_content or ''}"):
            return _err("Secrets cannot be saved as personal knowledge.")
        try:
            item, candidate = store.confirm_candidate(candidate_id, edits)
        except (FileNotFoundError, ValueError) as exc:
            return _err(str(exc))
        return _ok(item=item, candidate=candidate)

    def reject_candidate(self, candidate_id: str) -> dict[str, Any]:
        try:
            candidate = self._personal_store().reject_candidate(candidate_id)
        except FileNotFoundError as exc:
            return _err(str(exc))
        return _ok(candidate=candidate)

    def record_event(self, **values: Any) -> dict[str, Any]:
        try:
            event = self._personal_store().record_event(**values)
        except ValueError as exc:
            return _err(str(exc))
        return _ok(event=event)

    def list_events(self, limit: int = 100, event_type: str | None = None) -> dict[str, Any]:
        return _ok(events=self._personal_store().list_events(limit=limit, event_type=event_type))

    def update_reading_progress(self, document_id: str, progress: int, opened: bool = False) -> dict[str, Any]:
        if not document_id.strip():
            return _err("document_id is required")
        return _ok(progress=self._personal_store().update_reading_progress(document_id, progress, opened=opened))

    def export_knowledge(self, scope: str = "all") -> dict[str, Any]:
        return _ok(content=self._personal_store().export_markdown(scope=scope))

    def export_single_knowledge(self, item_id: str) -> dict[str, Any]:
        exported = self._personal_store().export_item_markdown(item_id)
        if not exported:
            return _err("Personal knowledge item not found", code="knowledge_item_not_found")
        filename, content = exported
        return _ok(filename=filename, content=content)

    def save_note_asset(
        self,
        *,
        scope: str,
        filename: str,
        content: bytes,
        mime_type: str = "",
        width: int | None = None,
        height: int | None = None,
    ) -> dict[str, Any]:
        try:
            asset = self._personal_store().save_note_asset(
                scope=scope,
                filename=filename,
                content=content,
                mime_type=mime_type,
                width=width,
                height=height,
            )
        except ValueError as exc:
            return _err(str(exc), code="invalid_note_asset")
        return _ok(asset=asset)

    def read_note_asset(self, asset_id: str, *, scope: str = "library") -> dict[str, Any]:
        loaded = self._personal_store().read_note_asset(asset_id, scope=scope)
        if not loaded:
            return _err("Note asset not found", code="note_asset_not_found")
        content, mime_type = loaded
        return _ok(content=content, mime_type=mime_type)

    def delete_note_asset(self, asset_id: str, *, scope: str = "library") -> dict[str, Any]:
        deleted = self._personal_store().delete_note_asset(asset_id, scope=scope)
        return _ok(deleted=deleted, asset_id=asset_id)

    def legacy_preview(self) -> dict[str, Any]:
        from memory.legacy import LegacyMemoryReader

        reader = LegacyMemoryReader(self.legacy_workspace)
        entries = reader.list_entries()
        return _ok(
            entries=[{
                "name": entry.name,
                "type": entry.type,
                "description": entry.description,
                "content_preview": entry.content[:500],
                "suggested_scope": "global" if entry.type in {"user", "feedback"} else "library",
                "suggested_kind": "profile_fact" if entry.type == "user" else "course_insight",
            } for entry in entries],
            daily_files=reader.list_daily_files(),
        )

    def import_legacy(self, selections: list[dict[str, str]]) -> dict[str, Any]:
        from memory.legacy import LegacyMemoryReader

        by_name = {
            entry.name: entry
            for entry in LegacyMemoryReader(self.legacy_workspace).list_entries()
        }
        created = []
        skipped = []
        for selection in selections:
            entry = by_name.get(str(selection.get("name") or ""))
            if not entry:
                skipped.append(selection.get("name"))
                continue
            result = self.add_candidate(
                scope=selection.get("scope", "global"),
                kind=selection.get("kind", "profile_fact"),
                operation="create",
                title=entry.name,
                content=entry.content,
                confidence=1.0,
                reason=f"Imported from legacy memory: {entry.description or entry.name}",
                evidence=[{"source_type": "legacy_memory", "source_id": entry.name}],
                generated_by="legacy_import",
            )
            if result.get("candidate"):
                created.append(result["candidate"])
            else:
                skipped.append(entry.name)
        return _ok(created=created, skipped=skipped)

    def personalization_context(self, query: str, max_chars: int = 2000) -> dict[str, Any]:
        store = self._personal_store()
        pinned = [item for item in store.list_items(scope="global", limit=100) if item["pinned"]][:3]
        relevant = store.list_items(query=query, limit=8)
        seen = {item["id"] for item in pinned}
        selected = pinned + [item for item in relevant if item["id"] not in seen][:5]
        lines = []
        refs = []
        used = 0
        for item in selected:
            line = f"- [{item['scope']}/{item['kind']}] {item['title']}: {item['content']}"
            if used + len(line) > max_chars:
                break
            lines.append(line)
            used += len(line)
            refs.append({
                "id": item["id"], "title": item["title"], "scope": item["scope"],
                "kind": item["kind"], "content": item["content"],
                "updated_at": item["updated_at"],
            })

        try:
            from learning.contract import mastery_states
            from learning.store import LearningStore
            # E6.2：个性化上下文里的「薄弱点」也走统一契约，不再读库里的旧 status/score。
            mastery = mastery_states(LearningStore(self.workspace), limit=30)
            normalized_query = query.casefold()
            asks_for_status = any(word in normalized_query for word in ("复习", "练习", "薄弱", "掌握", "review", "practice"))
            relevant_mastery = [
                item for item in mastery
                if item.concept.casefold() in normalized_query
                or normalized_query in item.concept.casefold()
                or (asks_for_status and item.status in {"learning", "needs_review"})
            ]
            ranked = sorted(
                relevant_mastery,
                key=lambda item: (
                    0 if item.concept.casefold() in normalized_query else 1,
                    item.mastery,
                    item.updated_at,
                ),
            )[:5]
            if ranked:
                lines.append("掌握度摘要：")
            for item in ranked:
                line = f"- {item.concept}: {item.status}, {round(item.mastery * 100)}%"
                if used + len(line) > max_chars:
                    break
                lines.append(line)
                used += len(line)
                refs.append({
                    "id": f"mastery:{item.concept}",
                    "title": item.concept,
                    "scope": "library",
                    "kind": "mastery",
                    "content": f"{item.status}, {round(item.mastery * 100)}%",
                    "updated_at": item.updated_at,
                })
        except Exception:
            pass
        return _ok(content="\n".join(lines), references=refs)

    @staticmethod
    def contains_secret(content: str) -> bool:
        patterns = [
            r"(?i)api[_ -]?key\s*[:=]", r"(?i)access[_ -]?token\s*[:=]",
            r"(?i)token\s*[:=]", r"(?i)password\s*[:=]", r"(?i)secret\s*[:=]",
            r"\bsk-[A-Za-z0-9_-]{16,}\b", r"\bgh[opsu]_[A-Za-z0-9]{20,}\b",
            r"(?:密码|密钥|令牌)\s*[:：=]",
        ]
        return any(re.search(pattern, content or "") for pattern in patterns)

    @staticmethod
    def is_sensitive(content: str) -> bool:
        words = ("诊断", "疾病", "健康", "残障", "宗教", "政治", "收入", "住址", "身份证", "sexual", "medical")
        lowered = (content or "").casefold()
        return any(word.casefold() in lowered for word in words)
