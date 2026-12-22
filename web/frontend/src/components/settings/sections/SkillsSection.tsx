import type { SettingsSummary, UserPreferences } from "../../../types";
import { SettingsRow, SettingsSection, SettingsToggle } from "../SettingsPrimitives";

type SkillItem = SettingsSummary["skills"][number];

function skillHint(skill: SkillItem): string {
  const parts = [skill.description];
  if (skill.capabilities.length) parts.push(`能力：${skill.capabilities.join(" · ")}`);
  return parts.join(" ｜ ");
}

/** 设置 · Skills：按学习技能与带学风格分组，直接呈现中文名称与真实能力边界。 */
export function SkillsSection({ skills, preferences, patch }: {
  skills: SettingsSummary["skills"];
  preferences: UserPreferences;
  patch: (patch: Record<string, unknown>) => void;
}) {
  const learningSkills = skills.filter((skill) => skill.category !== "persona");
  const personaSkills = skills.filter((skill) => skill.category === "persona");

  function toggleSkill(name: string, enabled: boolean) {
    const current = preferences.skills.enabled_names;
    const names = enabled
      ? Array.from(new Set([...current, name]))
      : current.filter((item) => item !== name);
    patch({ skills: { enabled_names: names } });
  }

  return (
    <>
      <SettingsSection
        title="学习技能"
        description="开启后，Bobodan 会在匹配的学习场景按需加载对应工作流，仅调用当前运行时允许的工具。"
      >
        {learningSkills.length ? learningSkills.map((skill) => (
          <SettingsRow
            key={skill.name}
            label={skill.title || skill.name}
            hint={skillHint(skill)}
          >
            <SettingsToggle
              label={`${skill.title || skill.name} 技能`}
              checked={preferences.skills.enabled_names.includes(skill.name)}
              onChange={(value) => toggleSkill(skill.name, value)}
            />
          </SettingsRow>
        )) : <p className="settings-empty">当前没有可用的内置学习技能。</p>}
      </SettingsSection>
      {personaSkills.length > 0 && (
        <SettingsSection
          title="带学风格（Persona）"
          description="默认关闭；开启后只影响提问与讲解节奏，绝不放宽原文证据门禁与练习卡边界。"
        >
          {personaSkills.map((skill) => (
            <SettingsRow
              key={skill.name}
              label={skill.title || skill.name}
              hint={skillHint(skill)}
            >
              <SettingsToggle
                label={`${skill.title || skill.name} 风格`}
                checked={preferences.skills.enabled_names.includes(skill.name)}
                onChange={(value) => toggleSkill(skill.name, value)}
              />
            </SettingsRow>
          ))}
        </SettingsSection>
      )}
    </>
  );
}
