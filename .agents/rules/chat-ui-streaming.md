---
trigger: model_decision
description: Use when editing web/frontend UI, chat streaming routers, or AgentService display/streaming behavior.
---

# 前端、界面与流式输出约束

> 任何 Web UI、组件、样式或页面改动前，先读 `docs/DESIGN.md`（视觉硬约束）与 `docs/FRONTEND_UPGRADE_PLAN.md`（前端实施细节）。

- 正文不展示模型原始思维链；过程只显示中文状态、工具摘要、引用和结构化 artifact。
- 配置错误不可静默降级。无向量能力返回 `fts_only` 且前端必须让降级可见；流式输出一旦已 yield 内容，中途失败不得从头重试。
- 当前发布目标是 Windows 桌面端；除非用户重新要求，不执行移动端验收。
