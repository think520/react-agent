"""Tests for core/paths.py frozen (PyInstaller) and dev path resolution."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from core.paths import (
    bundle_root,
    is_frozen,
    resolve_app_data_dir,
    resolve_config_path,
    resolve_frontend_dist,
    resolve_skills_dir,
)
from core.skills import load_skills_from_dir
from providers.factory import ProviderFactory
from service.runtime_service import RuntimeService
from tools.skill_tools import load_skill
from types import SimpleNamespace


def _make_fake_meipass(root: Path) -> Path:
    meipass = root / "_meipass"
    (meipass / "skills" / "deep-reading").mkdir(parents=True)
    (meipass / "skills" / "deep-reading" / "SKILL.md").write_text(
        "---\nname: deep-reading\ntitle: 精读\ndescription: Frozen test skill\n---\n\n# Frozen Skill Body\n",
        encoding="utf-8",
    )
    (meipass / "web" / "frontend" / "dist").mkdir(parents=True)
    (meipass / "web" / "frontend" / "dist" / "index.html").write_text(
        "<!doctype html><html><body>frozen-dist</body></html>",
        encoding="utf-8",
    )
    (meipass / "config.yaml").write_text(
        "llm:\n  default_provider: deepseek\n  providers:\n    deepseek:\n      type: deepseek\n      api_key_env: DEEPSEEK_API_KEY\n      model: deepseek-chat\nskills:\n  enabled: true\n  dir: skills\n",
        encoding="utf-8",
    )
    return meipass


def test_dev_mode_bundle_root_and_resolvers():
    assert is_frozen() is False
    root = bundle_root()
    assert (root / "config.yaml").is_file()
    assert (root / "skills").is_dir()
    assert resolve_config_path().is_file()
    assert resolve_skills_dir().is_dir()
    assert resolve_frontend_dist() == (root / "web" / "frontend" / "dist").resolve()


def test_resolve_app_data_dir_respects_env_and_default(monkeypatch, tmp_path):
    custom = tmp_path / "custom-home"
    monkeypatch.setenv("BOBODAN_HOME", str(custom))
    assert resolve_app_data_dir() == custom.resolve()

    monkeypatch.delenv("BOBODAN_HOME", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("HOMEDRIVE", raising=False)
    monkeypatch.delenv("HOMEPATH", raising=False)
    assert resolve_app_data_dir() == (tmp_path / ".bobodan").resolve()


def test_frozen_mode_resolves_all_paths_from_meipass_regardless_of_cwd(monkeypatch, tmp_path):
    meipass = _make_fake_meipass(tmp_path)
    unrelated_cwd = tmp_path / "unrelated-cwd"
    unrelated_cwd.mkdir()
    app_home = tmp_path / "app-home"
    app_home.mkdir()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setenv("BOBODAN_HOME", str(app_home))
    monkeypatch.delenv("BOBODAN_CONFIG", raising=False)
    monkeypatch.delenv("BOBODAN_FRONTEND_DIST", raising=False)
    monkeypatch.chdir(unrelated_cwd)

    assert is_frozen() is True
    assert bundle_root() == meipass.resolve()
    assert resolve_config_path() == (meipass / "config.yaml").resolve()
    assert resolve_skills_dir(workspace=unrelated_cwd) == (meipass / "skills").resolve()
    assert resolve_frontend_dist() == (meipass / "web" / "frontend" / "dist").resolve()

    # ProviderFactory.load_config works from unrelated CWD in frozen mode
    cfg = ProviderFactory.load_config("config.yaml")
    assert cfg["llm"]["default_provider"] == "deepseek"

    # RuntimeService.load_default_config & build_context find frozen skills
    default_cfg = RuntimeService.load_default_config()
    assert default_cfg["llm"]["default_provider"] == "deepseek"
    ctx = RuntimeService.build_context(default_cfg, str(unrelated_cwd))
    assert Path(ctx.skills_dir).resolve() == (meipass / "skills").resolve()
    assert ctx.skill_count == 1
    assert "deep-reading" in (ctx.skills_prompt or "")

    # core.skills.load_skills_from_dir handles missing workspace/skills fallback in frozen mode
    missing_ws_skills = os.path.join(str(unrelated_cwd), "skills")
    frozen_skills = load_skills_from_dir(missing_ws_skills)
    assert [s.name for s in frozen_skills] == ["deep-reading"]

    # tools.skill_tools.load_skill resolves frozen skills when session has no local skills dir
    session = SimpleNamespace(
        workspace_root=str(unrelated_cwd),
        active_skills_dir="",
        active_skill_names={"deep-reading"},
    )
    res = load_skill("deep-reading", session=session)
    assert res.ok is True
    assert "Frozen Skill Body" in res.content


def test_frozen_config_allows_user_override_in_app_data_dir(monkeypatch, tmp_path):
    meipass = _make_fake_meipass(tmp_path)
    app_home = tmp_path / "app-home"
    app_home.mkdir()
    override_cfg = app_home / "config.yaml"
    override_cfg.write_text("llm:\n  default_provider: openai\n", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setenv("BOBODAN_HOME", str(app_home))
    monkeypatch.delenv("BOBODAN_CONFIG", raising=False)

    assert resolve_config_path() == override_cfg.resolve()


def test_web_deps_get_config_uses_frozen_path(monkeypatch, tmp_path):
    from web.backend.deps import get_config, reset_dependency_caches

    meipass = _make_fake_meipass(tmp_path)
    unrelated = tmp_path / "user-dir"
    unrelated.mkdir()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(unrelated))
    monkeypatch.delenv("BOBODAN_CONFIG", raising=False)
    monkeypatch.chdir(unrelated)
    reset_dependency_caches()
    try:
        cfg = get_config()
        assert cfg["llm"]["default_provider"] == "deepseek"
    finally:
        reset_dependency_caches()
