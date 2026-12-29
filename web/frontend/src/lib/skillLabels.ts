/**
 * Concise Chinese labels for the `/` command & skill palette.
 * Never dumps 200-char routing prompts into the UI.
 */

export const SKILL_SHORT_LABELS: Record<string, string> = {
  "course-learning": "按课程章节系统学习，梳理主干与先修关系",
  "deep-reading": "精读指定文档，拆解核心论证与细节",
  "exam-prep": "围绕考纲与薄弱点规划备考与模拟训练",
  "socratic-persona": "苏格拉底式反问引导，启发你主动推导",
  "study-loop": "串联读、问、练、复盘的完整学习闭环",
};

export interface SkillLike {
  name: string;
  description?: string;
  short_description?: string;
}

const MAX_FALLBACK_CHARS = 38;

/**
 * Returns a concise Chinese description for a skill in the `/` palette:
 * 1. Backend-provided `short_description` (when present & non-empty)
 * 2. Curated `SKILL_SHORT_LABELS[name]`
 * 3. First short clause of `description`, capped at 38 chars.
 */
export function getSkillShortDescription(skill: SkillLike): string {
  const runtimeShort = typeof skill.short_description === "string" ? skill.short_description.trim() : "";
  if (runtimeShort) return runtimeShort;

  const curated = SKILL_SHORT_LABELS[skill.name];
  if (curated) return curated;

  const raw = (skill.description || "").replace(/\s+/g, " ").trim();
  if (!raw) return "启用该学习技能";
  const firstClause = raw.split(/[。；;\n]/)[0]?.trim() || raw;
  return firstClause.length > MAX_FALLBACK_CHARS
    ? `${firstClause.slice(0, MAX_FALLBACK_CHARS)}…`
    : firstClause;
}
