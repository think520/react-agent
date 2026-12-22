"""Contract and drift-guard tests for Bobodan desktop/Web core skills."""

from __future__ import annotations

import os
import re
from types import SimpleNamespace

import pytest

from core.skills import (
    SKILLS_PROMPT_MARKER,
    build_skills_system_prompt,
    list_skills,
    strip_frontmatter,
)
from tools import TOOL_REGISTRY, execute_tool
from web.backend.capabilities import DEFAULT_ENABLED_WEB_SKILLS, WEB_SKILL_NAMES
from web.backend.routers.chat import _WEB_TOOL_NAMES
from web.backend.specialists import ensure_specialist_tools

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS_DIR = os.path.join(REPO_ROOT, "skills")

_RETIRED_OR_FORBIDDEN_TOOLS = frozenset({
    "read_file",
    "write_file",
    "list_dir",
    "change_dir",
    "stat_path",
    "http_request",
    "obsidian_sync",
    "obsidian_export_plan",
    "obsidian_export_quiz_summary",
    "knowledge_status",
    "learning_plan_progress",
    "quiz_start",
    "quiz_submit",
    "wiki_lint",
    "library_search",
    "graph_query",
})

_BACKTICK_IDENT = re.compile(r"`([a-z][a-z0-9_]+)`")


def test_builtin_skills_match_web_allowlist_and_have_complete_metadata():
    skills = list_skills(SKILLS_DIR)
    names = {skill.name for skill in skills}

    assert names == set(WEB_SKILL_NAMES)
    assert "aihot" not in names
    assert "obsidian-workspace" not in names

    by_name = {skill.name: skill for skill in skills}
    for skill in skills:
        assert skill.title, f"{skill.name} missing Chinese title"
        assert skill.capabilities, f"{skill.name} missing capabilities"
        assert skill.category in {"learning", "persona"}

    assert by_name["socratic-persona"].category == "persona"
    assert by_name["socratic-persona"].default_enabled is False
    assert "socratic-persona" not in DEFAULT_ENABLED_WEB_SKILLS
    assert DEFAULT_ENABLED_WEB_SKILLS == {
        skill.name for skill in skills if skill.default_enabled
    }


def test_builtin_skills_only_reference_available_web_tools():
    """Drift guard: core skills must never instruct the model to call CLI-only or retired tools."""
    ensure_specialist_tools({})
    known_tools = set(TOOL_REGISTRY.keys()) | _RETIRED_OR_FORBIDDEN_TOOLS

    for skill in list_skills(SKILLS_DIR):
        body = strip_frontmatter(open(skill.file_path, encoding="utf-8").read())
        mentioned = set(_BACKTICK_IDENT.findall(body))
        referenced_tools = mentioned & known_tools

        forbidden = referenced_tools & _RETIRED_OR_FORBIDDEN_TOOLS
        assert not forbidden, f"Skill {skill.name} references forbidden/CLI-only tools: {sorted(forbidden)}"

        non_web = referenced_tools - set(_WEB_TOOL_NAMES)
        assert not non_web, f"Skill {skill.name} references tools outside _WEB_TOOL_NAMES: {sorted(non_web)}"


def test_web_skills_prompt_uses_load_skill_and_hides_filesystem_paths():
    prompt = build_skills_system_prompt(
        SKILLS_DIR,
        set(DEFAULT_ENABLED_WEB_SKILLS),
        loader_tool="load_skill",
    )
    assert prompt is not None
    assert SKILLS_PROMPT_MARKER in prompt
    assert "load_skill" in prompt
    assert "read_file" not in prompt
    assert "<location>" not in prompt
    assert "SKILL.md" not in prompt
    assert SKILLS_DIR not in prompt
    assert "<name>course-learning</name>" in prompt
    assert "<name>deep-reading</name>" in prompt
    assert "<title>课程精讲与资料问答</title>" in prompt
    assert "socratic-persona" not in prompt


def test_load_skill_tool_enforces_allowlist_and_blocks_traversal():
    assert "load_skill" in TOOL_REGISTRY
    assert "load_skill" in _WEB_TOOL_NAMES

    session = SimpleNamespace(
        workspace_root=REPO_ROOT,
        cwd=REPO_ROOT,
        session_id="test-session",
        active_skills_dir=SKILLS_DIR,
        active_skill_names={"course-learning", "deep-reading"},
    )

    ok_result = execute_tool("load_skill", {"name": "deep-reading"}, session=session)
    assert ok_result.ok is True
    assert "delegate_doc_reader" in ok_result.content
    assert "---" not in ok_result.content.splitlines()[1]
    assert SKILLS_DIR not in ok_result.content
    assert ok_result.data["name"] == "deep-reading"
    assert ok_result.data["title"] == "长文档与多资料精读"

    # Disabled skill is blocked
    disabled_result = execute_tool("load_skill", {"name": "socratic-persona"}, session=session)
    assert disabled_result.ok is False
    assert "not enabled" in disabled_result.content
    assert SKILLS_DIR not in disabled_result.content

    # Path traversal / invalid names are blocked
    for bad_name in ("", "../course-learning", "course-learning/SKILL.md", "a\\b", "../../.env"):
        bad_result = execute_tool("load_skill", {"name": bad_name}, session=session)
        assert bad_result.ok is False
        assert "Invalid skill name" in bad_result.content


def test_settings_endpoint_respects_default_enabled_and_exposes_skill_metadata(backend_client):
    skills_root = backend_client.workspace / "skills"
    (skills_root / "course-learning").mkdir(parents=True)
    (skills_root / "course-learning" / "SKILL.md").write_text(
        "---\nname: course-learning\ntitle: 课程精讲与资料问答\ncategory: learning\n"
        "capabilities:\n  - 原文检索引用\n  - 概念关联解析\ndefault_enabled: true\n"
        "description: 课程问答。\n---\n\n# 课程精讲\n",
        encoding="utf-8",
    )
    (skills_root / "socratic-persona").mkdir(parents=True)
    (skills_root / "socratic-persona" / "SKILL.md").write_text(
        "---\nname: socratic-persona\ntitle: 苏格拉底式带学法\ncategory: persona\n"
        "capabilities:\n  - 先问后讲\ndefault_enabled: false\n"
        "description: 苏格拉底提问风格。\n---\n\n# 苏格拉底\n",
        encoding="utf-8",
    )

    response = backend_client.get("/api/settings")
    assert response.status_code == 200
    skills = {item["name"]: item for item in response.json()["skills"]}

    assert skills["course-learning"]["title"] == "课程精讲与资料问答"
    assert skills["course-learning"]["enabled"] is True
    assert skills["course-learning"]["capabilities"] == ["原文检索引用", "概念关联解析"]

    assert skills["socratic-persona"]["title"] == "苏格拉底式带学法"
    assert skills["socratic-persona"]["category"] == "persona"
    assert skills["socratic-persona"]["default_enabled"] is False
    assert skills["socratic-persona"]["enabled"] is False
    assert "SKILL.md" not in response.text


@pytest.fixture
def backend_client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from web.backend.app import create_app
    from web.backend.deps import reset_dependency_caches

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
llm:
  default_provider: dummy
  providers:
    dummy:
      type: deepseek
      api_key_env: DUMMY_API_KEY
      model: dummy-model
mcp:
  enabled: false
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("BOBODAN_CONFIG", str(config_path))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".bobodan-home"))
    monkeypatch.setenv("DUMMY_API_KEY", "test-key")
    reset_dependency_caches()
    try:
        client = TestClient(create_app())
        client.workspace = tmp_path
        yield client
    finally:
        reset_dependency_caches()
