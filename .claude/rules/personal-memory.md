---
paths:
  - "memory/**"
  - "service/memory_service.py"
  - "service/memory_consolidation.py"
  - "web/backend/routers/memory.py"
---

# 个人知识与记忆存储约束（按路径加载）

> 详细契约见 `docs/ARCHITECTURE_AND_CONTRACTS.md` §4「个人知识与手写笔记」。

- 个人知识使用结构化 SQLite 存储，按全局和资料库隔离；旧 Markdown memory / daily 只读保留用于迁移。
- 旧 `.bobodan/memory/*.md` 和 `.bobodan/daily/*.md` 不再写入、不再注入 system prompt；个人知识不能冒充原文证据，也不进入概念图谱。
