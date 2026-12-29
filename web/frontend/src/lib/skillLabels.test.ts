import { describe, expect, it } from "vitest";

import { getSkillShortDescription, SKILL_SHORT_LABELS } from "./skillLabels";

describe("getSkillShortDescription", () => {
  it("prefers runtime short_description when provided", () => {
    expect(
      getSkillShortDescription({
        name: "deep-reading",
        short_description: "自定义短说明",
        description: "A very long routing prompt that should never be displayed in full",
      }),
    ).toBe("自定义短说明");
  });

  it("falls back to curated Chinese label map", () => {
    expect(
      getSkillShortDescription({
        name: "socratic-persona",
        description: "Very long routing prompt ".repeat(10),
      }),
    ).toBe(SKILL_SHORT_LABELS["socratic-persona"]);
  });

  it("truncates unknown skill descriptions to a concise clause", () => {
    const out = getSkillShortDescription({
      name: "custom-skill",
      description: "这是一段非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常长的路由说明。第二句会被截断。",
    });
    expect(out.length).toBeLessThanOrEqual(39);
    expect(out.endsWith("…")).toBe(true);
  });
});
