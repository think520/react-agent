---
paths:
  - "graph/**"
  - "service/concept_service.py"
  - "service/legacy_graph_migration.py"
  - "web/backend/routers/graph.py"
---

# 知识地图与概念提取约束（按路径加载）

> 详细契约见 `docs/ARCHITECTURE_AND_CONTRACTS.md` §4「知识地图和迁移」。

- 知识地图只包含用户已审查的概念和关系；未审查候选只显示状态摘要，不参与回答。
- 概念提取已迁至 `graph/extractor.py`；旧 `wiki/`、旧 `graph_query` 与旧图谱存储（`graph/local_store.py`、`graph/neo4j_store.py`、`graph/store.py`、`graph/schema.py`）已退役，不得恢复。
