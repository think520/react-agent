import { ShieldCheck } from "lucide-react";

import { SettingsSection } from "../SettingsPrimitives";

/** 设置 · 安全与隐私（2026-10-17 S5；Wave C2 同步本地安全墙与 DPAPI 加密事实）。 */
export function SecuritySection() {
  return <>
    <SettingsSection title="密钥存储" description="API key 保存在本机应用数据目录的 provider.json 中，在 Windows 上自动使用系统 DPAPI 当前用户凭据加密，不会写入资料库、备份包或日志。">
      <p className="settings-model-hint">密文绑定当前 Windows 用户账户；换机器或更换系统账户后请重新填写密钥，编辑供应商时留空或保留脱敏占位符会维持原密钥不变。</p>
    </SettingsSection>

    <SettingsSection title="本地安全边界" description="本地服务仅监听回环地址，入口强制校验 Host / Origin / Sec-Fetch-Site 防止跨站调用与 DNS Rebinding，桌面模式启用会话级 Bearer 令牌鉴权。">
      <p className="settings-model-hint">远程模型地址探测会阻止非 HTTP(S) 协议与云元数据地址，同时允许本机 Ollama / LM Studio / vLLM 等本地模型服务。</p>
    </SettingsSection>

    <SettingsSection title="日志与诊断" description="只记录请求元数据（时间、模型、token 数、错误码），不保存提示词或资料正文。">
      <p className="settings-model-hint">用量记录可在「AI 与模型 → AI 用量」里查看；没有遥测上报通道，数据不会离开本机。</p>
    </SettingsSection>

    <SettingsSection title="平台边界" description="原始资料只读；任何移动、重命名都在你确认后执行，且可一键撤销。">
      <p className="settings-model-hint">远程模型仅在你主动发起请求时接收本次构造的上下文。联网研究会把搜索词发送给所配置的搜索服务；使用远程 embedding 时，用于索引的文本片段也会发送给对应服务。</p>
    </SettingsSection>

    <section className="settings-boundary"><ShieldCheck size={20} /><div><strong>本地优先</strong><p>不会批量上传整个资料库；按 Provider、embedding、联网研究和可选 MCP 配置，本次上下文或处理所需内容可能发送到对应远程服务。应用数据保存在本机；卸载前请自行备份。</p></div></section>
  </>;
}
