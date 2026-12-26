---
trigger: model_decision
description: Use when editing knowledge graph, concept extraction, or personal knowledge/memory storage (graph/, memory/, service/concept_service.py, service/memory_service.py).
---

# 知识地图与个人知识约束

> 详细契约见 `docs/ARCHITECTURE_AND_CONTRACTS.md` §4「知识地图和迁移」「个人知识与手写笔记」。

- 知识地图只包含用户已审查的概念和关系；未审查候选只显示状态摘要，不参与回答。
- 概念提取已迁至 `graph/extractor.py`；旧 `wiki/`、旧 `graph_query` 与旧图谱存储（`graph/local_store.py`、`graph/neo4j_store.py`、`graph/store.py`、`graph/schema.py`）已退役，不得恢复。
- 个人知识使用结构化 SQLite 存储，按全局和资料库隔离；旧 Markdown memory / daily 只读保留用于迁移。
- 旧 `.bobodan/memory/*.md` 和 `.bobodan/daily/*.md` 不再写入、不再注入 system prompt；个人知识不能冒充原文证据，也不进入概念图谱。
