"""Safe read-only skill loader tool for the Web/Desktop agent runtime.

Unlike `read_file` (which is intentionally disabled on the Web/Desktop runtime),
`load_skill` accepts only an exact skill name (never a filesystem path) and
enforces the session's enabled allowlist (`session.active_skill_names`).
"""

from __future__ import annotations

import os
import re

from core.paths import resolve_skills_dir
from core.skills import find_skill_by_name, strip_frontmatter
from .base import ToolResult, register_tool

_VALID_SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def load_skill(name: str, session=None) -> ToolResult:
    """Load the Markdown protocol of an enabled built-in learning skill by name."""
    cleaned = str(name or "").strip()
    if not cleaned or not _VALID_SKILL_NAME.match(cleaned):
        return ToolResult(
            ok=False,
            content="Invalid skill name. Pass an exact skill name from <available_skills>.",
        )

    skills_dir = str(getattr(session, "active_skills_dir", "") or "").strip()
    enabled_names = getattr(session, "active_skill_names", None)

    if not skills_dir or not os.path.isdir(skills_dir):
        workspace_root = str(getattr(session, "workspace_root", "") or "").strip()
        resolved = resolve_skills_dir(
            skills_dir if (skills_dir and not os.path.isabs(skills_dir)) else "skills",
            workspace=workspace_root or None,
        )
        if resolved.is_dir():
            skills_dir = str(resolved)
        elif workspace_root and not skills_dir:
            skills_dir = os.path.join(workspace_root, "skills")

    if enabled_names is not None and cleaned not in enabled_names:
        available = ", ".join(sorted(str(item) for item in enabled_names))
        hint = f" Currently enabled skills: {available}." if available else " No skills are currently enabled."
        return ToolResult(
            ok=False,
            content=f'Skill "{cleaned}" is not enabled in this session.{hint}',
        )

    if not skills_dir or not os.path.isdir(skills_dir):
        return ToolResult(ok=False, content="Built-in skills directory is unavailable.")

    skill = find_skill_by_name(skills_dir, cleaned)
    if skill is None:
        return ToolResult(ok=False, content=f'Skill "{cleaned}" was not found.')

    try:
        with open(skill.file_path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except OSError:
        return ToolResult(ok=False, content=f'Failed to read skill "{cleaned}".')

    body = strip_frontmatter(raw)
    if not body:
        return ToolResult(ok=False, content=f'Skill "{cleaned}" has no instructions.')

    display_title = skill.title or skill.name
    return ToolResult(
        ok=True,
        content=f'<skill name="{skill.name}" title="{display_title}">\n{body}\n</skill>',
        data={
            "name": skill.name,
            "title": display_title,
            "category": skill.category,
        },
    )


register_tool(
    name="load_skill",
    description=(
        "Load the full study protocol of an enabled built-in skill listed in <available_skills>. "
        "Call this with the exact skill name before following a specialized workflow."
    ),
    params_schema={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Exact skill name from <available_skills>, e.g. 'course-learning' or 'exam-prep'.",
            }
        },
        "required": ["name"],
    },
    func=load_skill,
)
