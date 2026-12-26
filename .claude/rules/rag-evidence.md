---
paths:
  - "rag/**"
  - "service/evidence_policy.py"
  - "service/turn_policy.py"
  - "service/citation_support.py"
  - "service/kb_service.py"
  - "core/agent_loop.py"
  - "agents/**"
  - "tools/**"
  - "web/backend/routers/kb.py"
---

# RAG 与证据引用约束（按路径加载）

> 详细契约见 `docs/ARCHITECTURE_AND_CONTRACTS.md` §4 与 `docs/rag_design.md`。

- 知识型回答以 `rag_search` 的原始 chunk 为证据骨架（不存在 `library_search` 工具）；`concept_map_query` 只读已审查图谱补结构。证据门禁由 `service/evidence_policy.py` + AgentLoop 结束前校验共同构成——Prompt 只是指导，不是质量保证；stale 概念证据可展示关系但不能满足原文证据门禁。
- 引用用 `[Sxxxxxx]` 标签（`rag/citations.py::cite_label` 确定性生成），必须来自本轮证据；`CitationPolicy` 只核对「引用真实」，不核对「引用支持结论」。
- 配置错误不可静默降级。`knowledge.db` 不存在时返回 `retrieval_mode="unavailable"` 不回退旧 JSON；无向量能力返回 `fts_only` 且前端必须让降级可见；流式输出一旦已 yield 内容，中途失败不得从头重试。
