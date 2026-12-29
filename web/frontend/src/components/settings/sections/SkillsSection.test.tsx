import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SkillsSection } from "./SkillsSection";
import type { SettingsSummary, UserPreferences } from "../../../types";

afterEach(cleanup);

const basePreferences: UserPreferences = {
  schema_version: 4,
  revision: 1,
  assistant: {
    display_name: "Bobodan",
    teaching_style: "guided",
    answer_depth: "standard",
    feedback_strength: "gentle",
  },
  user: {
    display_name: "",
    profile: "",
    long_term_goal: "",
  },
  appearance: {
    reading_font: "lxgw-wenkai",
    body_font_size: 16,
    content_width: 720,
    paper_texture: true,
    session_density: "comfortable",
    motion: "system",
    theme: "system",
    contrast: "normal",
  },
  ai: {
    default_provider: "deepseek",
    task_providers: {
      wiki_discovery: "default",
      wiki_drafting: "default",
    },
  },
  wiki: {
    default_mode: "standard",
    guide_completed: false,
    budget: {
      max_requests: 24,
      max_input_tokens: 300000,
      max_output_tokens: 40000,
    },
  },
  memory: { enabled: true },
  search: { provider: "auto", permission: "ask", jina_fallback: true },
  skills: { enabled_names: ["course-learning", "deep-reading"] },
};

const sampleSkills: SettingsSummary["skills"] = [
  {
    name: "course-learning",
    title: "课程精讲与资料问答",
    category: "learning",
    description: "基于原文与知识地图解答课程问题。",
    enabled: true,
    default_enabled: true,
    source: "built-in",
    capabilities: ["原文检索引用", "概念关联解析"],
  },
  {
    name: "deep-reading",
    title: "长文档与多资料精读",
    category: "learning",
    description: "梳理长论文与多份课件的脉络。",
    enabled: true,
    default_enabled: true,
    source: "built-in",
    capabilities: ["长文档精读", "多资料对比"],
  },
  {
    name: "socratic-persona",
    title: "苏格拉底式带学法",
    category: "persona",
    description: "先问后讲、一次一个问题。",
    enabled: false,
    default_enabled: false,
    source: "built-in",
    capabilities: ["先问后讲", "启发式引导"],
  },
];

describe("SkillsSection", () => {
  it("groups learning skills and persona separately with Chinese titles and toggles cleanly", () => {
    const patch = vi.fn();
    render(
      <SkillsSection
        skills={sampleSkills}
        preferences={basePreferences}
        patch={patch}
      />,
    );

    expect(screen.getByText("学习技能")).toBeInTheDocument();
    expect(screen.getByText("带学风格（Persona）")).toBeInTheDocument();
    expect(screen.getByText("课程精讲与资料问答")).toBeInTheDocument();
    expect(screen.getByText("长文档与多资料精读")).toBeInTheDocument();
    expect(screen.getByText("苏格拉底式带学法")).toBeInTheDocument();
    expect(screen.getByText(/原文检索引用、概念关联解析/)).toBeInTheDocument();

    // Enable persona skill (off -> on)
    const personaToggle = screen.getByRole("switch", { name: "苏格拉底式带学法 风格" });
    expect(personaToggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(personaToggle);
    expect(patch).toHaveBeenCalledWith({
      skills: { enabled_names: ["course-learning", "deep-reading", "socratic-persona"] },
    });

    // Disable a learning skill (on -> off)
    const readingToggle = screen.getByRole("switch", { name: "长文档与多资料精读 技能" });
    expect(readingToggle).toHaveAttribute("aria-checked", "true");
    fireEvent.click(readingToggle);
    expect(patch).toHaveBeenLastCalledWith({
      skills: { enabled_names: ["course-learning"] },
    });
  });
});
