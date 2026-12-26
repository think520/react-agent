# AGENTS.md

Bobodan（波波蛋）是本地优先、Chat-first 的个人学习助手。按 `docs/README.md`「按任务查文档」定位（边界/发布 `docs/PROJECT_GUIDE.md`、命令/目录/契约 `docs/ARCHITECTURE_AND_CONTRACTS.md`）；领域契约按路径/主题拆分在 `.claude/rules/` 与 `.agents/rules/`。本文件为唯一指令源，`CLAUDE.md` 保持同文（由 `tests/test_architecture_boundaries.py` 守护）。

## 红线（全局随时适用）

- 资料库请求必须带正确 library 上下文，不能跨库读取资料、错题或学习事件。
- 原始资料是知识型回答与练习的事实来源；历史 Wiki、概念摘要和个人知识不得冒充原文证据。AI 不得擅自修改、移动或删除原始资料；任何移动/重命名只在用户确认后执行且可一键撤销（见 `docs/LIBRARY_TREE_DESIGN.md:81`）。
- `.knowledge/` 可重建，但旧 `rag_index*.json`、`graph_store.json`、旧 Markdown memory/daily 与 `wiki/` 只读保留用于迁移；删除或归档用户数据前必须先验证精确路径与迁移结果，迁移完成前不得静默删除。
- 配置错误不可静默降级；流式输出一旦已 yield 内容，中途失败不得从头重试。
- 已退役功能不得重新接回：旧 CLI REPL、Wiki 生成/维护与 `/wiki` 命令、旧 memory save/recall/daily 工具、旧 `graph_query`（概念提取在 `graph/extractor.py`；17 个已删除模块由 `scripts/check_architecture.py` 与钩子强制拦截）。

## 编码纪律

- 修改前先定义可验证成功条件，优先写回归测试复现 bug；改动保持 minimal，不顺手重构邻近代码。
- 本机 Windows PowerShell 5.1 PATH 无 `rg`，文本检索用内置工具或 PowerShell `Select-String`。
- 编辑时保留用户已有未提交改动。
- 当前发布目标是 Windows 桌面端；除非用户重新要求，不执行移动端验收。

## Git

- Commit 仅一行简洁英文 conventional prefix（无 body）；不提交 API key、个人配置、`.knowledge/`、构建产物或临时文件。
- 仅在用户明确要求时 `git push`（amend / force-push 须先确认）。
