import { useState } from "react";
import { Activity, Brain, Cpu, Database, Download, Gauge, Search, Wrench } from "lucide-react";

import { downloadDiagnosticsBundle } from "../../../lib/api/endpoints/diagnostics";
import { formatRuntimeKnowledgeStatus } from "../../../lib/retrievalStatus";
import type { RuntimeStatus } from "../../../types";
import { SettingsRow, SettingsSection } from "../SettingsPrimitives";

/** 设置 · 状态与关于（2026-10-17 S2；W5-RC-01 增加脱敏诊断包一键导出）。 */
export function StatusSection({ runtimeStatus }: { runtimeStatus: RuntimeStatus | null }) {
  const [exporting, setExporting] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  async function handleExportDiagnostics() {
    if (exporting) return;
    setExporting(true);
    setNotice("");
    setError("");
    let objectUrl = "";
    try {
      const { blob, filename } = await downloadDiagnosticsBundle();
      objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      const urlToRevoke = objectUrl;
      objectUrl = "";
      window.setTimeout(() => URL.revokeObjectURL(urlToRevoke), 60_000);
      setNotice(`已导出脱敏诊断包 ${filename}。`);
    } catch (reason) {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      setError(reason instanceof Error ? reason.message : "导出脱敏诊断包失败，请稍后重试。");
    } finally {
      setExporting(false);
    }
  }

  return <>
    <SettingsSection title="运行状态" description="只展示普通用户能理解并采取行动的状态。">
      {runtimeStatus ? <div className="runtime-grid">
        <div><Activity /><span><strong>后端</strong><small>连接正常</small></span></div>
        <div><Cpu /><span><strong>AI</strong><small>{runtimeStatus.providers.configured}/{runtimeStatus.providers.available} 已配置</small></span></div>
        <div><Search /><span><strong>联网搜索</strong><small>{runtimeStatus.search.permission === "auto" ? "模型自动" : "每次询问"} · {runtimeStatus.search.default} · {runtimeStatus.search.jina_fallback ? "Jina 后备开启" : "仅直接读取"}</small></span></div>
        <div><Database /><span><strong>资料索引</strong><small>{formatRuntimeKnowledgeStatus(runtimeStatus)}</small></span></div>
        <div><Brain /><span><strong>记忆</strong><small>{runtimeStatus.memory.enabled ? "已启用" : "已关闭"}</small></span></div>
        <div><Wrench /><span><strong>Skills</strong><small>{runtimeStatus.skills.enabled}/{runtimeStatus.skills.available} 已启用</small></span></div>
        <div><Gauge /><span><strong>版本</strong><small>{runtimeStatus.version}</small></span></div>
      </div> : <p className="settings-empty">正在读取状态…</p>}
    </SettingsSection>

    <SettingsSection
      title="诊断与排错"
      description="遇到启动缓慢、索引异常或连接报错时，可一键导出脱敏诊断包用于问题定位。"
    >
      <SettingsRow
        label="脱敏诊断包"
        hint="包含运行环境、版本、数据库表计数与完整性状态，以及脱敏后的最近日志。"
      >
        <button
          className="quiet-button"
          type="button"
          disabled={exporting}
          onClick={() => void handleExportDiagnostics()}
        >
          <Download size={15} />
          {exporting ? "正在导出诊断包…" : "一键导出脱敏诊断包"}
        </button>
      </SettingsRow>
      <p className="settings-model-hint">
        隐私边界：诊断包已自动剥离 API 密钥、访问令牌、原始资料正文、笔记与聊天记录。
      </p>
      {notice && <p className="settings-model-hint" role="status">{notice}</p>}
      {error && <p className="settings-warning" role="alert">{error}</p>}
    </SettingsSection>
  </>;
}
