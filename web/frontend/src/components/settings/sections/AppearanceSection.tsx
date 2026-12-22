import type { UserPreferences } from "../../../types";
import { BobodanEmblem } from "../../icons/BobodanIcons";
import { SettingsRow, SettingsSection, SettingsSegmented, SettingsToggle } from "../SettingsPrimitives";

type Appearance = UserPreferences["appearance"];

/** 设置 · 界面与阅读（2026-10-17 S2；2026-12-22 补全暖纸/深夜台灯双主题可视化预览卡）。 */
export function AppearanceSection({ appearance, patch }: {
  appearance: Appearance;
  patch: (patch: Record<string, unknown>) => void;
}) {
  return <>
    <SettingsSection title="阅读排版">
      <SettingsRow label="阅读字体">
        <SettingsSegmented label="阅读字体" value={appearance.reading_font} onChange={(value) => patch({ appearance: { reading_font: value } })} options={[{ value: "jin-kai", label: "今楷" }, { value: "noto-serif", label: "宋体" }]} />
      </SettingsRow>
      <SettingsRow label="正文字号">
        <SettingsSegmented label="正文字号" value={appearance.body_font_size} onChange={(value) => patch({ appearance: { body_font_size: value } })} options={[15, 16, 17, 18].map((value) => ({ value, label: String(value) }))} />
      </SettingsRow>
      <SettingsRow label="内容宽度">
        <SettingsSegmented label="内容宽度" value={appearance.content_width} onChange={(value) => patch({ appearance: { content_width: value } })} options={[{ value: 640, label: "窄" }, { value: 720, label: "标准" }, { value: 800, label: "宽" }]} />
      </SettingsRow>
    </SettingsSection>
    <SettingsSection title="主题">
      <SettingsRow label="主题">
        <SettingsSegmented label="主题" value={appearance.theme} onChange={(value) => patch({ appearance: { theme: value } })} options={[{ value: "system", label: "跟随系统" }, { value: "light", label: "浅色" }, { value: "dark", label: "深色" }]} />
      </SettingsRow>
      <div className="theme-preview-grid" role="group" aria-label="主题视觉预览">
        <button
          type="button"
          className={`theme-preview-card ${appearance.theme === "light" ? "active" : ""}`}
          onClick={() => patch({ appearance: { theme: "light" } })}
        >
          <img src="/assets/brand/hero/bobodan-chat-hero-960x600.webp" alt="浅色暖纸主题预览" loading="lazy" />
          <span><BobodanEmblem size={15} />暖纸浅色 · 日间书桌</span>
        </button>
        <button
          type="button"
          className={`theme-preview-card ${appearance.theme === "dark" ? "active" : ""}`}
          onClick={() => patch({ appearance: { theme: "dark" } })}
        >
          <img src="/assets/brand/hero/bobodan-chat-hero-night-960x600.webp" alt="深色台灯夜读主题预览" loading="lazy" />
          <span><BobodanEmblem size={15} />炭棕深色 · 台灯夜读</span>
        </button>
      </div>
      <SettingsRow label="高对比度" hint="加粗文字与描边，适合强光环境">
        <SettingsToggle label="高对比度" checked={appearance.contrast === "high"} onChange={(value) => patch({ appearance: { contrast: value ? "high" : "normal" } })} />
      </SettingsRow>
    </SettingsSection>
    <SettingsSection title="界面感受">
      <SettingsRow label="纸张纹理">
        <SettingsToggle label="纸张纹理" checked={appearance.paper_texture} onChange={(value) => patch({ appearance: { paper_texture: value } })} />
      </SettingsRow>
      <SettingsRow label="会话列表密度">
        <SettingsSegmented label="会话列表密度" value={appearance.session_density} onChange={(value) => patch({ appearance: { session_density: value } })} options={[{ value: "comfortable", label: "舒展" }, { value: "compact", label: "紧凑" }]} />
      </SettingsRow>
      <SettingsRow label="减少动态效果">
        <SettingsToggle label="减少动态效果" checked={appearance.motion === "reduced"} onChange={(value) => patch({ appearance: { motion: value ? "reduced" : "system" } })} />
      </SettingsRow>
    </SettingsSection>
  </>;
}
