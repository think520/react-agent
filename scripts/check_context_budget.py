"""Guardrail ensuring always-loaded agent context stays within strict ceilings.

Ratchet down MAX_ROOT_BYTES / MAX_ROOT_LINES whenever AGENTS.md shrinks further.
"""

from __future__ import annotations

import fnmatch
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Ratchet ceiling: post-slimming baseline is 2,149 B / 23 lines (down from 4,102 B / 35 lines).
MAX_ROOT_BYTES = 2250
MAX_ROOT_LINES = 26
MAX_AGENT_RULE_DESC_CHARS = 220

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.S)


def _extract_frontmatter(text: str) -> str | None:
    m = _FRONTMATTER_RE.match(text)
    return m.group(1) if m else None


def _parse_paths_list(fm: str) -> list[str]:
    paths: list[str] = []
    in_paths = False
    for raw in fm.splitlines():
        line = raw.rstrip()
        if re.match(r"^paths\s*:\s*$", line):
            in_paths = True
            continue
        if in_paths:
            m = re.match(r"^\s*-\s*(.+?)\s*$", line)
            if m:
                val = m.group(1).strip().strip('"').strip("'")
                if val:
                    paths.append(val)
                continue
            if line.strip() and not line.startswith((" ", "\t")):
                in_paths = False
        elif re.match(r"^paths\s*:\s*\[(.+)\]\s*$", line):
            inner = re.match(r"^paths\s*:\s*\[(.+)\]\s*$", line).group(1)
            for item in inner.split(","):
                val = item.strip().strip('"').strip("'")
                if val:
                    paths.append(val)
    return paths


def _glob_has_match(repo_root: Path, pattern: str) -> bool:
    norm = pattern.replace("\\", "/").lstrip("./")
    if "*" not in norm and "?" not in norm and "[" not in norm:
        return (repo_root / norm).exists()
    # Handle ** prefix/suffix quickly via Path.glob
    try:
        for hit in repo_root.glob(norm):
            if hit.is_file():
                return True
    except ValueError:
        pass
    # Fallback fnmatch against tracked top-level dirs
    for path in repo_root.rglob("*"):
        if any(part in (".git", ".venv", "node_modules", ".trial") for part in path.parts):
            continue
        if path.is_file():
            rel = path.relative_to(repo_root).as_posix()
            if fnmatch.fnmatch(rel, norm):
                return True
    return False


def check_context_budget(
    repo_root: Path = REPO_ROOT,
    *,
    max_root_bytes: int = MAX_ROOT_BYTES,
    max_root_lines: int = MAX_ROOT_LINES,
) -> list[str]:
    violations: list[str] = []

    agents_path = repo_root / "AGENTS.md"
    claude_path = repo_root / "CLAUDE.md"
    if not agents_path.is_file():
        return ["AGENTS.md is missing."]

    agents_raw = agents_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    agents_bytes = len(agents_raw.encode("utf-8"))
    agents_lines = len(agents_raw.splitlines())

    if agents_bytes == 0:
        violations.append("AGENTS.md must not be empty.")
    if agents_bytes > max_root_bytes:
        violations.append(
            f"AGENTS.md is {agents_bytes} bytes, exceeding ceiling {max_root_bytes} bytes. "
            "Move topic-specific rules to .claude/rules/ & .agents/rules/ or compress."
        )
    if agents_lines > max_root_lines:
        violations.append(
            f"AGENTS.md has {agents_lines} lines, exceeding ceiling {max_root_lines} lines."
        )

    if not claude_path.is_file():
        violations.append("CLAUDE.md is missing.")
    else:
        claude_raw = claude_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if claude_raw != agents_raw:
            violations.append("CLAUDE.md has diverged from AGENTS.md.")

    # Every .claude/rules/*.md must be path-scoped and match real files
    claude_rules = repo_root / ".claude" / "rules"
    if claude_rules.is_dir():
        for rule_file in sorted(claude_rules.rglob("*.md")):
            rel = rule_file.relative_to(repo_root).as_posix()
            fm = _extract_frontmatter(rule_file.read_text(encoding="utf-8"))
            if not fm:
                violations.append(
                    f"{rel}: missing YAML frontmatter with paths:; unscoped .claude/rules/ "
                    "files load on every turn."
                )
                continue
            patterns = _parse_paths_list(fm)
            if not patterns:
                violations.append(
                    f"{rel}: missing non-empty paths: list; unscoped rules are forbidden."
                )
                continue
            for pat in patterns:
                if not _glob_has_match(repo_root, pat):
                    violations.append(f"{rel}: paths pattern '{pat}' matches no files in repo.")

    # Every .agents/rules/*.md must be trigger: model_decision with concise description
    agents_rules = repo_root / ".agents" / "rules"
    if agents_rules.is_dir():
        for rule_file in sorted(agents_rules.rglob("*.md")):
            rel = rule_file.relative_to(repo_root).as_posix()
            fm = _extract_frontmatter(rule_file.read_text(encoding="utf-8"))
            if not fm or not re.search(r"(?m)^trigger\s*:\s*model_decision\s*$", fm):
                violations.append(
                    f"{rel}: must set 'trigger: model_decision' so it does not load unconditionally."
                )
                continue
            desc_m = re.search(r"(?m)^description\s*:\s*(.+?)\s*$", fm)
            if not desc_m:
                violations.append(f"{rel}: missing single-line description in frontmatter.")
            else:
                desc = desc_m.group(1).strip().strip('"').strip("'")
                if len(desc) > MAX_AGENT_RULE_DESC_CHARS:
                    violations.append(
                        f"{rel}: description is {len(desc)} chars (max {MAX_AGENT_RULE_DESC_CHARS})."
                    )

    return violations


def main() -> int:
    violations = check_context_budget(REPO_ROOT)
    if violations:
        print("Context budget check failed:", file=sys.stderr)
        print("\n".join(violations), file=sys.stderr)
        return 1

    agents_raw = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    print(
        f"Context budget passed (AGENTS.md: {len(agents_raw.encode('utf-8'))}/{MAX_ROOT_BYTES} B, "
        f"{len(agents_raw.splitlines())}/{MAX_ROOT_LINES} lines)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
