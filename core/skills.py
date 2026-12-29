"""Skills discovery, loading, and prompt formatting."""

import logging
import os
from dataclasses import dataclass
from typing import Optional

import yaml

from core.paths import is_frozen, resolve_skills_dir

logger = logging.getLogger(__name__)

SKILL_FILENAME = "SKILL.md"


@dataclass
class Skill:
    name: str
    description: str
    file_path: str   # absolute path to SKILL.md
    base_dir: str     # skill directory
    title: str = ""
    short_description: str = ""
    category: str = "learning"  # "learning" | "persona"
    capabilities: tuple[str, ...] = ()
    default_enabled: bool = True


def parse_frontmatter(content: str) -> dict:
    """Parse YAML frontmatter delimited by --- lines."""
    if not content.startswith("---"):
        return {}
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        return yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return {}


def strip_frontmatter(content: str) -> str:
    """Return the Markdown body of a SKILL.md file without YAML frontmatter."""
    if not content.startswith("---"):
        return content.strip()
    parts = content.split("---", 2)
    if len(parts) < 3:
        return content.strip()
    return parts[2].strip()


def load_skills_from_dir(skills_dir: str | None) -> list[Skill]:
    """Scan a directory for skill subdirectories containing SKILL.md files."""
    skills = []
    if not skills_dir:
        skills_dir = str(resolve_skills_dir())
    elif not os.path.isdir(skills_dir):
        if not os.path.isabs(skills_dir):
            skills_dir = str(resolve_skills_dir(skills_dir))
        elif is_frozen() and os.path.basename(os.path.normpath(skills_dir)) == "skills":
            skills_dir = str(resolve_skills_dir("skills"))
    if not os.path.isdir(skills_dir):
        return skills

    for entry in sorted(os.listdir(skills_dir)):
        entry_path = os.path.join(skills_dir, entry)
        if not os.path.isdir(entry_path):
            continue
        if entry.startswith(".") or entry == "__pycache__":
            continue

        skill_md = os.path.join(entry_path, SKILL_FILENAME)
        if not os.path.isfile(skill_md):
            continue

        try:
            with open(skill_md, "r", encoding="utf-8") as f:
                content = f.read()
        except OSError:
            logger.warning("Failed to read %s", skill_md)
            continue

        frontmatter = parse_frontmatter(content)
        name = (frontmatter.get("name") or "").strip()
        description = (frontmatter.get("description") or "").strip()
        if not name or not description:
            logger.warning("Skipping %s: missing name or description in frontmatter", skill_md)
            continue

        raw_title = str(frontmatter.get("title") or "").strip()
        raw_short_description = str(frontmatter.get("short_description") or "").strip()
        raw_category = str(frontmatter.get("category") or "learning").strip().lower()
        category = raw_category if raw_category in {"learning", "persona"} else "learning"
        raw_caps = frontmatter.get("capabilities")
        capabilities = (
            tuple(str(item).strip() for item in raw_caps if str(item).strip())
            if isinstance(raw_caps, list)
            else ()
        )
        raw_default = frontmatter.get("default_enabled")
        default_enabled = True if raw_default is None else bool(raw_default)

        skills.append(Skill(
            name=name,
            description=description,
            file_path=os.path.abspath(skill_md),
            base_dir=os.path.abspath(entry_path),
            title=raw_title,
            short_description=raw_short_description,
            category=category,
            capabilities=capabilities,
            default_enabled=default_enabled,
        ))

    return skills


def _escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def format_skills_for_prompt(
    skills: list[Skill],
    *,
    include_location: bool = True,
) -> str:
    """Format skills as an XML catalog for injection into the system prompt."""
    if not skills:
        return ""

    if include_location:
        lines = [
            "",
            "The following skills provide specialized instructions for specific tasks.",
            "Use the read_file tool to load a skill's file when the task matches its description.",
            "When a skill file references a relative path, resolve it against the skill directory.",
            "",
            "<available_skills>",
        ]
    else:
        lines = [
            "",
            "The following built-in skills provide specialized study protocols for Bobodan.",
            "Use the load_skill tool with the exact <name> when a skill matches the user's request.",
            "",
            "<available_skills>",
        ]
    for skill in skills:
        lines.append("  <skill>")
        lines.append(f"    <name>{_escape_xml(skill.name)}</name>")
        if not include_location and skill.title:
            lines.append(f"    <title>{_escape_xml(skill.title)}</title>")
        if not include_location and skill.category == "persona":
            lines.append("    <category>persona</category>")
        lines.append(f"    <description>{_escape_xml(skill.description)}</description>")
        if include_location:
            lines.append(f"    <location>{_escape_xml(skill.file_path)}</location>")
        lines.append("  </skill>")
    lines.append("</available_skills>")
    return "\n".join(lines)


SKILLS_PROMPT_MARKER = "<!-- [skills_prompt] -->"


def build_skills_system_prompt(
    skills_dir: str,
    enabled_names: set[str] | None = None,
    *,
    loader_tool: str = "read_file",
) -> Optional[str]:
    """Load skills and return a complete system prompt string, or None if no skills."""
    skills = load_skills_from_dir(skills_dir)
    if enabled_names is not None:
        skills = [skill for skill in skills if skill.name in enabled_names]
    if not skills:
        return None

    use_load_skill = loader_tool == "load_skill"
    catalog = format_skills_for_prompt(skills, include_location=not use_load_skill)
    if use_load_skill:
        has_persona = any(skill.category == "persona" for skill in skills)
        persona_line = (
            "- An enabled `<category>persona</category>` skill governs teaching tone/pacing; "
            "you may call `load_skill` for it alongside one task skill when guiding the user.\n"
            if has_persona
            else ""
        )
        return (
            SKILLS_PROMPT_MARKER + "\n"
            "Before replying: scan the <available_skills> <description> entries.\n"
            "- If one task skill clearly applies: call `load_skill(name)` to load its full protocol, then follow it.\n"
            "- If multiple task skills could apply: choose the single most specific one.\n"
            "- If none clearly apply: do not call `load_skill`.\n"
            f"{persona_line}"
            "Constraints: load at most one task skill up front; only call tools present in your tool list."
            + catalog
        )

    return (
        SKILLS_PROMPT_MARKER + "\n"
        "Before replying: scan the <available_skills> <description> entries.\n"
        "- If exactly one skill clearly applies: read its SKILL.md at <location> with read_file, then follow it.\n"
        "- If multiple could apply: choose the most specific one, then read/follow it.\n"
        "- If none clearly apply: do not read any SKILL.md.\n"
        "Constraints: never read more than one skill up front; only read after selecting.\n"
        + catalog
    )


def list_skills(skills_dir: str) -> list[Skill]:
    """Public API to list available skills."""
    return load_skills_from_dir(skills_dir)


def find_skill_by_name(skills_dir: str, name: str) -> Optional[Skill]:
    """Find a skill by name."""
    for skill in load_skills_from_dir(skills_dir):
        if skill.name == name:
            return skill
    return None
