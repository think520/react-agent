import { useRef, useState, type DragEvent } from "react";
import { ArrowLeft, ArrowRight, Check, Database, Sparkles, Upload, UserRound } from "lucide-react";

import { api } from "../lib/api";
import { useCompositionGuard } from "../lib/ime";
import type { DocumentSummary, SettingsSummary } from "../types";
import { BrandIllustration } from "./common";
import { Modal } from "../ui/Modal";

export interface LearningProfile {
  displayName: string;
  learningGoal: string;
  memoryEnabled: boolean;
  webEnabled: boolean;
}

export function OnboardingDialog({
  settings,
  documents,
  selectedDocumentIds,
  onToggleDocument,
  onComplete,
  onSkip,
}: {
  settings: SettingsSummary | null;
  documents: DocumentSummary[];
  selectedDocumentIds: string[];
  onToggleDocument: (documentId: string) => void;
  onComplete: (profile: LearningProfile) => void;
  onSkip: () => void;
}) {
  const [step, setStep] = useState(0);
  const [displayName, setDisplayName] = useState("");
  const [learningGoal, setLearningGoal] = useState("");
  const [memoryEnabled, setMemoryEnabled] = useState(true);
  const [apiKeyDraft, setApiKeyDraft] = useState("");
  const [savingKey, setSavingKey] = useState(false);
  const [connectionState, setConnectionState] = useState<"idle" | "testing" | "ready" | "failed">("idle");
  const [connectionMessage, setConnectionMessage] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadMessage, setUploadMessage] = useState("");
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const ime = useCompositionGuard();
  const provider = settings?.providers.find((item) => item.name === settings.default_provider)
    ?? settings?.providers[0];

  const steps = [
    { label: "确认资料库", icon: UserRound },
    { label: "AI 连接测通", icon: Sparkles },
    { label: "导入首份资料", icon: Database },
  ];

  function complete() {
    onComplete({
      displayName: displayName.trim(),
      learningGoal: learningGoal.trim(),
      memoryEnabled,
      webEnabled: false,
    });
  }

  async function saveAndTestConnection() {
    const providerName = provider?.name || settings?.default_provider || "";
    if (!providerName) {
      setConnectionState("failed");
      setConnectionMessage("请先在设置 → AI 与模型中选择一个模型服务商。");
      return;
    }
    setConnectionState("testing");
    setConnectionMessage("正在验证连接…");
    try {
      const trimmedKey = apiKeyDraft.trim();
      if (trimmedKey) {
        setSavingKey(true);
        await api.saveProvider({
          name: providerName,
          type: provider?.type || "openai_compat",
          base_url: provider?.base_url || "",
          model: provider?.model || "",
          api_key: trimmedKey,
          set_default: true,
        });
        setApiKeyDraft("");
        setSavingKey(false);
      }
      const result = await api.providerTest(providerName);
      setConnectionState("ready");
      setConnectionMessage(`${result.latency_ms}ms · 连接正常，可以开始对话和出题。`);
    } catch (reason) {
      setSavingKey(false);
      setConnectionState("failed");
      setConnectionMessage(reason instanceof Error ? reason.message : "连接验证失败，请检查 API Key 或地址。");
    }
  }

  async function handleUploadFiles(fileList: FileList | File[]) {
    const files = Array.from(fileList);
    if (!files.length || uploading) return;
    setUploading(true);
    setUploadMessage(`正在导入 ${files.length} 份资料…`);
    try {
      await api.importDocuments(files);
      setUploadMessage(`已导入 ${files.length} 份资料，完成后即可在资料库阅读与问答。`);
    } catch (reason) {
      setUploadMessage(reason instanceof Error ? reason.message : "导入失败，可稍后在资料库重新上传。");
    } finally {
      setUploading(false);
    }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (event.dataTransfer?.files?.length) {
      void handleUploadFiles(event.dataTransfer.files);
    }
  }

  return (
    <Modal
      backdropClassName="onboarding-backdrop"
      onClose={onSkip}
      labelledBy="onboarding-title"
      className="onboarding-dialog"
      // Forced first-run flow: no backdrop-click / Escape exit; the explicit
      // footer buttons are the only way through (or out).
      dismissible={false}
    >
      <header className="onboarding-header">
        <BrandIllustration state="listening" size={72} />
        <div><span>初次设置 · {step + 1}/3</span><h2 id="onboarding-title">{steps[step].label}</h2></div>
      </header>
      <div className="onboarding-progress" aria-hidden="true">{steps.map((item, index) => (
        <span className={index <= step ? "active" : ""} key={item.label} />
      ))}</div>

      <div className="onboarding-body">
        {step === 0 && <div className="onboarding-fields">
          <label>怎么称呼你<input value={displayName} {...ime.compositionProps} onChange={(event) => setDisplayName(event.target.value)} placeholder="可稍后补充" /></label>
          <label>最近最想完成的学习目标<textarea rows={3} value={learningGoal} {...ime.compositionProps} onChange={(event) => setLearningGoal(event.target.value)} placeholder="例如：两周内掌握图算法基础" /></label>
          <div className="boundary-settings">
            <label className="onboarding-memory-toggle">
              <span><strong>沉淀学习记忆</strong><small>记住你的目标、偏好与进度</small></span>
              <input type="checkbox" checked={memoryEnabled} onChange={(event) => setMemoryEnabled(event.target.checked)} />
            </label>
          </div>
        </div>}

        {step === 1 && <div className="connection-check">
          <span className={connectionState === "ready" ? "connection-mark ready" : "connection-mark"}><Sparkles /></span>
          <div className="onboarding-connection-body">
            <strong>{provider?.name || settings?.default_provider || "尚未选择模型"}</strong>
            <p>{connectionMessage || (provider?.configured ? "配置已保存，点击下方按钮一键测通。" : "填写 API Key 并点击一键测通；也可以先跳过，稍后在设置里配置。")}</p>
            {provider && (
              <div className="onboarding-key-row">
                <input
                  type="password"
                  value={apiKeyDraft}
                  {...ime.compositionProps}
                  placeholder={provider.configured ? "如需更换 API Key 可在此粘贴" : "粘贴 API Key…"}
                  aria-label="API Key"
                  onChange={(event) => setApiKeyDraft(event.target.value)}
                />
                <button
                  className="quiet-button"
                  type="button"
                  disabled={connectionState === "testing" || savingKey || (!provider.configured && !apiKeyDraft.trim())}
                  onClick={() => void saveAndTestConnection()}
                >
                  {connectionState === "testing" ? "正在测试…" : apiKeyDraft.trim() ? "保存并测通" : "一键测通"}
                </button>
              </div>
            )}
          </div>
        </div>}

        {step === 2 && <div className="onboarding-sources">
          <div
            className={`onboarding-dropzone${dragging ? " is-dragging" : ""}`}
            onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
          >
            <input
              ref={fileInputRef}
              type="file"
              multiple
              hidden
              accept=".pdf,.md,.txt,.docx,.pptx"
              onChange={(event) => {
                if (event.target.files?.length) void handleUploadFiles(event.target.files);
                event.target.value = "";
              }}
            />
            <Upload size={18} />
            <p>{uploadMessage || "拖入 PDF / Markdown / DOCX / PPTX 到这里，或点击选择首份资料"}</p>
            <button type="button" className="quiet-button" disabled={uploading} onClick={() => fileInputRef.current?.click()}>
              {uploading ? "导入中…" : "选择文件"}
            </button>
          </div>
          {documents.length > 0 && (
            <>
              <p>也可勾选资料库中已有的资料：</p>
              {documents.slice(0, 6).map((document) => <button className={selectedDocumentIds.includes(document.document_id) ? "selected" : ""} onClick={() => onToggleDocument(document.document_id)} key={document.document_id}>
                <span><strong>{document.title || document.source}</strong><small>{document.course || document.kind || "本地资料"}</small></span>
                {selectedDocumentIds.includes(document.document_id) && <Check size={16} />}
              </button>)}
            </>
          )}
        </div>}
      </div>

      <footer className="onboarding-actions">
        {step > 0 ? <button className="quiet-button" onClick={() => setStep((value) => value - 1)}><ArrowLeft size={16} />上一步</button>
          : <button className="quiet-button" onClick={onSkip}>跳过引导</button>}
        {step < 2
          ? <button className="primary-button" onClick={() => setStep((value) => value + 1)}>下一步<ArrowRight size={16} /></button>
          : <button className="primary-button" onClick={complete}><Check size={16} />开始学习</button>}
      </footer>
    </Modal>
  );
}
