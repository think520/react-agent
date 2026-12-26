import uuid

from scripts.check_architecture import REPO_ROOT, find_retired_path_violations, find_violations
from scripts.check_context_budget import check_context_budget
from scripts.hook_context_guard import evaluate_hook


def test_current_repository_respects_declared_boundaries():
    violations = list(find_retired_path_violations(REPO_ROOT))
    for root in ("knowledge", "learning", "memory", "providers", "quiz", "rag", "web"):
        for path in (REPO_ROOT / root).rglob("*.py"):
            violations.extend(find_violations(path, path.read_text(encoding="utf-8")))

    assert violations == []


def test_router_storage_import_is_rejected():
    path = REPO_ROOT / "web" / "backend" / "routers" / "example.py"

    violations = find_violations(path, "import sqlite3\n")

    assert len(violations) == 1
    assert "Routers must call a service" in violations[0]


def test_rag_learning_import_is_rejected():
    path = REPO_ROOT / "rag" / "example.py"

    violations = find_violations(path, "from learning.store import LearningStore\n")

    assert len(violations) == 1
    assert "RAG must not depend" in violations[0]


def test_retired_module_import_and_path_are_rejected(tmp_path):
    path = REPO_ROOT / "service" / "example.py"
    violations = find_violations(path, "from cli.repl import main\nimport tools.wiki_tools\n")
    assert len(violations) == 2
    assert all("retired module" in v for v in violations)

    (tmp_path / "cli").mkdir()
    (tmp_path / "cli" / "repl.py").write_text("# retired\n", encoding="utf-8")
    path_violations = find_retired_path_violations(tmp_path)
    assert any("cli/repl.py" in v for v in path_violations)


def test_agents_md_and_claude_md_stay_in_sync():
    """Git checkouts break NTFS hardlinks; guard against multi-agent instruction drift."""
    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    claude_text = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert agents_text == claude_text, (
        "AGENTS.md and CLAUDE.md have diverged. Keep AGENTS.md as the single source "
        "and mirror identical content to CLAUDE.md."
    )


def test_always_loaded_context_respects_budget_and_scoping(tmp_path):
    assert check_context_budget(REPO_ROOT) == []

    # Reject oversized root and unscoped .claude/rules/
    (tmp_path / "AGENTS.md").write_text("x" * 3000 + "\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("x" * 3000 + "\n", encoding="utf-8")
    (tmp_path / ".claude" / "rules").mkdir(parents=True)
    (tmp_path / ".claude" / "rules" / "unscoped.md").write_text("# Always loaded\n", encoding="utf-8")
    violations = check_context_budget(tmp_path)
    assert any("exceeding ceiling" in v for v in violations)
    assert any("unscoped" in v for v in violations)


def test_context_guard_hook_enforces_safety_and_design_reminder():
    # Blocks retired path write in both Claude Code and Antigravity schemas
    cc_deny = evaluate_hook(
        {"tool_name": "Write", "tool_input": {"file_path": "wiki/index.md"}, "session_id": "t1"}
    )
    assert cc_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

    agy_deny = evaluate_hook(
        {
            "toolCall": {"name": "write_file", "args": {"Path": "cli/repl.py"}},
            "conversationId": "t1",
        }
    )
    assert agy_deny["decision"] == "deny"

    # Blocks force-push in both schemas
    force_deny = evaluate_hook(
        {"tool_name": "Bash", "tool_input": {"command": "git push origin main --force"}}
    )
    assert force_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Injects one-time DESIGN.md reminder on Claude Code frontend edit
    sid = f"test-session-{uuid.uuid4().hex}"
    fe_first = evaluate_hook(
        {
            "tool_name": "Edit",
            "tool_input": {"file_path": "web/frontend/src/App.tsx"},
            "session_id": sid,
        }
    )
    assert "docs/DESIGN.md" in fe_first["hookSpecificOutput"]["additionalContext"]
    fe_second = evaluate_hook(
        {
            "tool_name": "Edit",
            "tool_input": {"file_path": "web/frontend/src/App.tsx"},
            "session_id": sid,
        }
    )
    assert fe_second == {}

