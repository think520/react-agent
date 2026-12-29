import { useEffect, useRef, useState } from "react";
import { Check, Trash2, Upload } from "lucide-react";

import { api } from "../../../lib/api";
import type { CustomFontItem, UserPreferences } from "../../../types";
import { BobodanEmblem } from "../../icons/BobodanIcons";
import { SettingsRow, SettingsSection, SettingsSegmented, SettingsToggle } from "../SettingsPrimitives";

type Appearance = UserPreferences["appearance"];
type ReadingFontId = Appearance["reading_font"];

const FONT_OPTIONS: Array<{ value: ReadingFontId; label: string }> = [
  { value: "lxgw-wenkai", label: "霞鹜文楷" },
  { value: "jin-kai", label: "今楷" },
  { value: "noto-serif", label: "宋体" },
  { value: "system-sans", label: "黑体" },
  { value: "custom", label: "自定义" },
];

const FONT_META: Record<ReadingFontId, { title: string; badge: string; note: string }> = {
  "lxgw-wenkai": {
    title: "霞鹜文楷（LXGW WenKai）",
    badge: "SIL OFL 1.1 · 内置默认",
    note: "温润硬笔楷书，已内置 Regular + Bold 双字重离线打包，无需本机安装。",
  },
  "jin-kai": {
    title: "仓耳今楷（TsangerJinKai02）",
    badge: "仅作视觉对比",
    note: "当前仓库内置对照字体；打包发布前将按合规方案替换为开源字体。",
  },
  "noto-serif": {
    title: "思源宋体（Noto Serif SC）",
    badge: "SIL OFL 1.1 · 开源可商用",
    note: "传统出版印刷衬线体，高密度公式与专业教材下笔画锐利稳定。",
  },
  "system-sans": {
    title: "系统黑体（无衬线）",
    badge: "系统原生",
    note: "与界面 UI 保持一致的现代无衬线字体，屏幕快速扫读更利落。",
  },
  custom: {
    title: "自定义阅读字体",
    badge: "本机字体 / 本地导入",
    note: "支持填写任意系统已装字体名，或导入你自己的 .woff2 / .ttf / .otf 字体文件。",
  },
};

const QUICK_SYSTEM_FONTS = [
  { label: "霞鹜文楷等宽", family: "LXGW WenKai Mono" },
  { label: "华文楷体", family: "STKaiti" },
  { label: "楷体", family: "KaiTi" },
  { label: "仿宋", family: "FangSong" },
  { label: "微软雅黑", family: "Microsoft YaHei" },
];

const COMPARE_SPECIMENS: Array<{ id: ReadingFontId; label: string; sampleFamily: string }> = [
  { id: "lxgw-wenkai", label: "霞鹜文楷", sampleFamily: '"LXGW WenKai", serif' },
  { id: "jin-kai", label: "仓耳今楷", sampleFamily: '"TsangerJinKai02", serif' },
  { id: "noto-serif", label: "思源宋体", sampleFamily: '"Noto Serif SC", serif' },
];

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** 设置 · 界面与阅读（含多字体实时排版对比预览、自定义系统字体与本地字体文件导入）。 */
export function AppearanceSection({ appearance, patch }: {
  appearance: Appearance;
  patch: (patch: Record<string, unknown>) => void;
}) {
  const [familyDraft, setFamilyDraft] = useState(appearance.custom_font_family || "");
  const [uploadedFonts, setUploadedFonts] = useState<CustomFontItem[]>([]);
  const [uploading, setUploading] = useState(false);
  const [fontError, setFontError] = useState("");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setFamilyDraft(appearance.custom_font_family || "");
  }, [appearance.custom_font_family]);

  useEffect(() => {
    if (appearance.reading_font !== "custom") return;
    let cancelled = false;
    void api.customFonts()
      .then((res) => { if (!cancelled) setUploadedFonts(res.fonts || []); })
      .catch(() => { /* 无后端或未导入字体时静默空列表 */ });
    return () => { cancelled = true; };
  }, [appearance.reading_font]);

  const meta = FONT_META[appearance.reading_font] ?? FONT_META["lxgw-wenkai"];
  const activeCustomLabel = appearance.reading_font === "custom"
    ? (appearance.custom_font_family || appearance.custom_font_file || "尚未指定（回退思源宋体）")
    : meta.title;

  function applySystemFont(family: string) {
    const trimmed = family.trim();
    setFamilyDraft(trimmed);
    setFontError("");
    patch({
      appearance: {
        reading_font: "custom",
        custom_font_family: trimmed,
        custom_font_file: "",
      },
    });
  }

  function applyUploadedFont(item: CustomFontItem) {
    setFamilyDraft(item.family);
    setFontError("");
    patch({
      appearance: {
        reading_font: "custom",
        custom_font_family: item.family,
        custom_font_file: item.id,
      },
    });
  }

  async function handleUploadFile(file: File | undefined) {
    if (!file || uploading) return;
    setUploading(true);
    setFontError("");
    try {
      const result = await api.uploadCustomFont(file);
      const saved = result.font;
      setUploadedFonts((prev) => [saved, ...prev.filter((item) => item.id !== saved.id)]);
      applyUploadedFont(saved);
    } catch (reason) {
      setFontError(reason instanceof Error ? reason.message : "字体导入失败，请确认文件为 .woff2 / .ttf / .otf。");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleDeleteFont(item: CustomFontItem) {
    setFontError("");
    try {
      await api.deleteCustomFont(item.id);
      setUploadedFonts((prev) => prev.filter((entry) => entry.id !== item.id));
      if (appearance.custom_font_file === item.id) {
        patch({
          appearance: {
            reading_font: "lxgw-wenkai",
            custom_font_file: "",
          },
        });
      }
    } catch (reason) {
      setFontError(reason instanceof Error ? reason.message : "删除字体失败。");
    }
  }

  return <>
    <SettingsSection title="阅读排版">
      <SettingsRow label="阅读字体" hint="对话长回答、资料阅读器与笔记正文会同步实时切换">
        <SettingsSegmented
          label="阅读字体"
          value={appearance.reading_font}
          onChange={(value) => patch({ appearance: { reading_font: value } })}
          options={FONT_OPTIONS}
        />
      </SettingsRow>

      <div className="font-preview-card" aria-label="阅读字体实时对比预览">
        <div className="font-preview-head">
          <strong>{activeCustomLabel}</strong>
          <span className="font-preview-badge">{meta.badge}</span>
        </div>
        <p className="font-preview-note">{meta.note}</p>
        <article className="font-preview-body">
          <h4>Dijkstra 最短路径与贪心选择性质</h4>
          <p>
            在所有边权非负的加权有向图 G = (V, E) 中，每次从未确定集合取出当前距离最小的顶点 u，其最短路径长度 d[u] 即被永久锁定。配合二叉堆可将时间复杂度优化至 <code>O((V + E) log V)</code>，适合作为 2026 年专业课复习的核心例题对照。
          </p>
          <blockquote className="font-preview-quote">
            「一旦图中出现负权边，已弹出顶点的距离可能被后续绕路继续松弛，贪心前提即失效。」
          </blockquote>
        </article>
        <div className="font-compare-strip" aria-label="三款字体同屏对比">
          {COMPARE_SPECIMENS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`font-compare-row ${appearance.reading_font === item.id ? "active" : ""}`}
              onClick={() => patch({ appearance: { reading_font: item.id } })}
            >
              <span>{item.label}</span>
              <strong style={{ fontFamily: item.sampleFamily }}>
                风起青萍之末，Dijkstra 最短路径与贪心选择 2026
              </strong>
            </button>
          ))}
        </div>
      </div>

      {appearance.reading_font === "custom" && (
        <div className="custom-font-panel">
          <div className="custom-font-chips" role="group" aria-label="常用系统字体快捷切换">
            <span>快捷切换系统字体：</span>
            {QUICK_SYSTEM_FONTS.map((item) => (
              <button
                key={item.family}
                type="button"
                className={`custom-font-chip ${!appearance.custom_font_file && appearance.custom_font_family === item.family ? "active" : ""}`}
                onClick={() => applySystemFont(item.family)}
              >
                {item.label}
              </button>
            ))}
          </div>
          <div className="custom-font-input-row">
            <input
              type="text"
              value={familyDraft}
              onChange={(event) => setFamilyDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.nativeEvent.isComposing) return;
                if (event.key === "Enter") {
                  event.preventDefault();
                  applySystemFont(familyDraft);
                }
              }}
              placeholder="输入本机已装字体名，如 LXGW WenKai Mono、KaiTi、FangSong"
              aria-label="自定义系统字体名称"
            />
            <button
              type="button"
              className="quiet-button"
              onClick={() => applySystemFont(familyDraft)}
            >
              应用名称
            </button>
          </div>
          <div className="custom-font-upload-row">
            <input
              ref={fileInputRef}
              type="file"
              accept=".woff2,.woff,.ttf,.otf"
              hidden
              onChange={(event) => void handleUploadFile(event.target.files?.[0])}
            />
            <button
              type="button"
              className="quiet-button"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload size={14} />{uploading ? "正在导入字体…" : "导入本地字体文件（.woff2 / .ttf / .otf）"}
            </button>
            <small>保存在本机 ~/.bobodan/fonts/，不上传云端</small>
          </div>
          {fontError && <p className="custom-font-error">{fontError}</p>}
          {uploadedFonts.length > 0 && (
            <div className="custom-font-list" aria-label="已导入的本地字体">
              {uploadedFonts.map((item) => {
                const isSelected = appearance.custom_font_file === item.id;
                return (
                  <div key={item.id} className={`custom-font-item ${isSelected ? "active" : ""}`}>
                    <div>
                      <strong>{item.family}</strong>
                      <small>{item.filename} · {formatBytes(item.size_bytes)}</small>
                    </div>
                    <button
                      type="button"
                      className="quiet-button"
                      disabled={isSelected}
                      onClick={() => applyUploadedFont(item)}
                    >
                      {isSelected ? <><Check size={13} />使用中</> : "使用"}
                    </button>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label={`删除字体 ${item.family}`}
                      onClick={() => void handleDeleteFont(item)}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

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
