# Skills 系统

Skills 是 Bobodan 的扩展指令系统。每个 skill 是一组针对特定任务的专业说明，agent 可以在需要时读取并遵循。

## 目录结构

```text
skills/
  course-learning/
    SKILL.md
  deep-reading/
    SKILL.md
  study-loop/
    SKILL.md
  exam-prep/
    SKILL.md
  socratic-persona/
    SKILL.md
```

## SKILL.md 格式

每个 skill 必须包含一个 `SKILL.md` 文件，格式为 YAML frontmatter + Markdown body：

```yaml
---
name: study-loop
title: 每日学习闭环与规划
category: learning
capabilities:
  - 今日任务引导
  - 学习路线规划
  - 练习卡生成
default_enabled: true
description: "引导 Bobodan 的每日学习节奏与完整学习闭环。"
---

# 每日学习闭环与规划（Study Loop）
```

字段说明：

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | 是 | skill 稳定标识（仅允许 `[a-z0-9][a-z0-9_-]*`），用于白名单、`load_skill(name)` 与 `/skill` |
| `description` | 是 | 一句话触发条件，用于模型判断何时加载 |
| `title` | 否 | 面向设置页的中文标题（缺省回退 `name`） |
| `category` | 否 | `learning`（默认）或 `persona`（带学风格，在设置页独立分组） |
| `capabilities` | 否 | 面向用户的真实能力标签列表 |
| `default_enabled` | 否 | 新配置默认是否开启（默认 `true`；`socratic-persona` 为 `false`） |

## 工作机制

1. 启动时扫描 `skills/` 目录，解析每个 `SKILL.md` 的 frontmatter 与元数据。
2. Web / 桌面运行时按 `WEB_SKILL_NAMES ∩ preferences.skills.enabled_names` 过滤，并将无本地路径（不暴露 `<location>`）的精简目录注入静态 `system` prompt（保持前缀 KV 缓存稳定）。
3. 当用户意图命中某项 skill 时，模型通过只读白名单工具 `load_skill(name)` 按需加载对应 `SKILL.md` 正文（仅接收精确名称，拒绝路径穿越和未启用技能，不依赖已禁用的 `read_file`）。
4. 对话中也可通过 `/skill <name> [任务]` 显式指定某项已启用的 skill。

## 产品边界

Skills 是内部任务策略与带学节奏，不是一等产品入口；设置页只展示中文标题、触发说明与真实能力标签，允许用户按需开关。所有 skill 只能引用当前 Web / 桌面运行时 `_WEB_TOOL_NAMES` 中真实存在的工具（由 `tests/test_desktop_skills_contract.py` 强制守护，禁止重新引入已退役的 CLI 工具）。

## 当前内置 skills

| Skill | 中文名 | 分类 | 默认开启 | 用途 |
|---|---|---|---|---|
| `course-learning` | 课程精讲与资料问答 | `learning` | 是 | 基于 `rag_search` 原文引用、`concept_map_query` 与授权联网解答课程概念 |
| `deep-reading` | 长文档与多资料精读 | `learning` | 是 | 编排 `delegate_doc_reader` + `rag_search` 梳理整篇论文/长讲义与多份课件对比 |
| `study-loop` | 每日学习闭环与规划 | `learning` | 是 | 以 `learning_status` 为入口推进今日复习、路线规划（`learning_path` / `delegate_planner`）与 `question_generate` 练习卡 |
| `exam-prep` | 考前冲刺与错题攻坚 | `learning` | 是 | 联合 `learning_status`、`bank_overview` / `bank_list` 错题筛选与前置依赖检查做靶向冲刺 |
| `socratic-persona` | 苏格拉底式带学法 | `persona` | 否 | 先问后讲、一次一个问题；严格服从证据门禁与服务端练习卡边界 |

> 历史退役：已移除与桌面学习助手定位无关或强依赖旧 CLI 的 `aihot`（Issue #6）与 `obsidian-workspace`。
