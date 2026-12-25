# Bobodan 路线图

> **v2.8（2026-12-25，Wave A P0 清零 + CLI/Wiki 精简瘦身 + Wave B 解析/引文分栏 + Wave B+ 手写笔记双引擎校对）** · 分支：`main` · 验证：后端 1,857、Vitest 468。剩余发布阻塞见 §4。
>
> **这是唯一的"现在做什么"文档，控制在两屏。** 只写四件事：当前基线、当前批次、下一批候选、发布阻塞项。交付经过写进 [`../CHANGELOG.md`](../CHANGELOG.md)；v1.5 及以前的完整路线（W1–W5 交付长表、A0–A4、E1–E18、G1–G5 的复测记录）原样归档在 [`archive/delivery/ROADMAP_HISTORY_2026-09_11.md`](archive/delivery/ROADMAP_HISTORY_2026-09_11.md)，只用于追溯。

---

## 1. 当前基线（唯一状态表）

只列**未关闭**或**本轮刚关闭**的条目。已关闭的旧条目不在这里重复——要追溯去看 CHANGELOG 或归档。

| ID | 工作流 | 事项 | 状态 | 证据 / 下一步 |
|---|---|---|---|---|
| W1-E6.2 | W1 学习闭环 | 掌握度统一消费契约（事实 / 估计 / 调度三分） | `已验证` | `learning/contract.py`；`tests/test_mastery_contract.py` 23 条；已合入 main |
| QA-LIVE-01 | 横贯 | 真实后端核心闭环门禁（只替换模型） | `已验证` | `tests/test_live_core_loop.py` 14 条：导入→检索→出题→作答→复习→重启、批改失败、跨库隔离、引用链路、预检索范围、资料移动撤销冲突、整库备份与干净目录恢复 |
| W2-EVID-01 | W2 检索 | 引用校验第一阶段：确定性引用标签 + 运行时引用门禁 | `已验证` | `rag/citations.py`、`CitationPolicy`；`tests/test_citation_policy.py` 12 条 + 真实链路 5 条；2026-11-26 真实模型与真机集中体验抽查通过 |
| W2-EVID-02 | W2 检索 | 引用支持度：引用真实但结论与原文矛盾时给风险信号 | `已验证` | `service/citation_support.py` 在 `final_answer` 后检测极性/约束/复杂度/低重合度偏差，只产 `support_warnings` 风险提示（「请核对原文」），不修改原文回答也不阻断 `CitationPolicy`；`ChatMessage` 折叠展示；26 条双语基准 `scripts/eval_citation_support.py`（P=1.000 / R=1.000 / F1=1.000 / FPR=0.000），`tests/test_citation_support.py` 6 条 |
| W2-CITE-CODE-01 | W2 检索 | Markdown 代码示例中的引用形状文本保持原样 | `已验证` | `citations.ts` 在 Markdown AST 解析后只转换普通文本节点；`ChatMessage.test.tsx` 覆盖正文、行内代码和围栏代码 |
| FE-ONBOARD-01 | 横贯 | 跳过引导不提交空偏好或默认开关 | `已验证` | `OnboardingDialog.test.tsx`；跳过与完成分别处理 |
| GOV-01 | 治理 | 单一状态表、历史归档、Wiki 边界决策记录 | `已验证` | 本文即单一状态表；历史已归档；D-WIKI 已拍板（§5）；CHANGELOG 已切 0.13 / 0.14 / 0.15 |
| W1-DRAFT-01 | W1 | 暂离后恢复当前练习题的未提交答案 | `已验证` | `PracticePage.test.tsx`；草稿按资料库、练习与题目隔离，成功提交后清除 |
| W1-RES | W1 | 残留：练习页课程选择器；划线只能同步进正在编辑的笔记 | `已验证` | 阅读器选区「记笔记」与 `ReaderAnchorsPanel` 支持单条/全部保存或追加到关联笔记（`readerNoteDraft.ts` + `DocumentReader`）；练习页支持按课程/文件夹 `<DropdownSelect>` 限定范围并透传 `quiz/pipeline.py`（`practiceScope.ts` + `PracticePage`） |
| W1-QUALITY-01 | W1 | 题目 / 批改人工审阅集 + 模型评测记录 | `进行中` | 已完成 `deepseek-flash` 首轮全量基准（见 [`QUIZ_QUALITY_EVAL.md`](QUIZ_QUALITY_EVAL.md)），并已修复审阅暴露的单选题 B 选项偏置（`rebalance_single_choice`）、镜像重复 chunk / 雷同题干与管线未透传计划约束，以及 `fts_only` 弱字面擦边放行 `LocalEvidencePolicy`（`rag/evidence_quality.py`，离线 152 题验证 10/10 库外拦截、0 误杀）；待重跑真实模型抽检并人工审阅签字 `thesis/eval_results/quiz_review.md` 后标 `已验证` |
| W2-G4.2 | W2 | 召回评测扩充：人工集、去 basename 歧义、片段级指标、冻结判据 | `已验证` | `rag/recall_eval.py` 新增相对路径消歧、`hit@1`/`hit@3`/`chunk_hit@k`/`chunk_mrr`、`judge_hybrid_decision`、`--compare-fts` 与 `--format text|markdown|json|csv`；新增 8 篇多目录 `sample_corpus_v2/` + 40 题 `recall_cases_v2.jsonl`，`tests/test_recall_eval.py` 20 条通过；详见 [`RAG_EVAL.md`](RAG_EVAL.md) |
| W2-G5 | W2 | PDF 四级降级链（outline→heading→印刷目录→粗体） | `暂缓` | 真实库没有 PDF；有失败样本再谈 |
| W3-EMPTY-01 | W3 | 复习队列读取失败不显示为零任务 | `已验证` | AppShell 区分 loading / ready / error；`LearningContext.test.tsx` 覆盖读取失败 |
| W3-READER-01 | W3 | 阅读器区分读取失败、提取失败和无可读文本 | `已验证` | `readerEmptyState.test.ts`；空提取不再宣称索引仍在建立，请求失败有独立提示 |
| W3-TODAY-01 | W3 | Chat 主行动与首次短学习路径 | `已验证` | `welcomeAction.test.ts`、`ExperienceLessonPage.test.tsx`；进行中练习 / 复习优先，示例讲义 + 离线单选 + 原文锚点，草稿留在本机且不写题库/掌握度 |
| W5-PRIVACY-01 | W5 | 披露远程模型、联网研究、embedding 与 MCP 的数据边界 | `已验证` | 设置页明确远程服务按配置接收本次上下文或处理所需内容；`SecuritySection.test.tsx` |
| W3-PERF | W3 | 前端性能与一致性（审查 2026-11-11 余项，见 §3） | `进行中` | 已做：流式不再重解析历史、全局快捷键避开输入框、未定义 CSS 变量清零、「读取失败」不再显示成「空 / 尚未练习」 |
| AUDIT-P2 | 横贯 | 2026-11-11 审查 P2：错误码结构化、导入状态拆出 AppShell、`app.css` 清死规则 + 合并互相覆盖的规则 + 按原顺序拆成 7 个文件（构建产物逐字节不变）、quiz 测试迁到 ScriptedProvider、`kb_service.py` 3032 → 895 行（Wiki 维护与资料文件管理移到 mixin） | `已验证` | 每步全量门禁；拆分前后行为不变 |
| AUDIT-P1 | 横贯 | 2026-11-11 审查 P1 全部：CLI 证据门禁、检索不列全库、按 id 打开会话、失败与空分开、store 迁移按库一次、图谱随主题取色、AppShell 无关重渲染 | `已验证` | `service/turn_policy.py`；`KBService.search` 300 份资料 48.9ms → 13.1ms；回归均在旧代码上先红 |
| W4-RESTORE-01 | W4 | 整体备份 / 恢复与迁移失败演练 | `已验证` | `core/db.py::backup_sqlite`、`service/backup_service.py`、`/api/backup/*`、`BackupRestorePanel.tsx`；`tests/test_backup_service.py` 9 条 + `tests/test_live_core_loop.py` 干净目录异地恢复（不含密钥、原文/错题/引用/笔记/会话/全局偏好可核对）+ 恢复/迁移失败回滚演练 |
| W1-GRAPH-01 | W1 | 知识地图学习闭环增强：概念直达出题、图谱按掌握度着色、Chat 无感命中已审查图谱（不含候选、不替原文引用）、导入后与空状态批量概念提取 | `已验证` | `service/concept_service.py`、`service/turn_policy.py`、`core/prompt_blocks.py`、`web/backend/routers/graph.py`、`BatchExtractModal.tsx`、`GraphCanvas.tsx`、`ConceptSidebar.tsx`；`tests/test_turn_policy_concept_map.py`、`tests/test_web_backend.py`、`BatchExtractModal.test.tsx`、`ConceptSidebar.test.tsx`、`graphPalette.test.ts` |
| W1-GRAPH-02 | W1 | 复习页前置知识溯源与点击先补前置、学习计划接入前置依赖拓扑排序与环检测 | `已验证` | `graph/prerequisites.py`、`learning/path.py`、`service/learning_service.py`、`ReviewPage.tsx`；`tests/test_graph_prerequisites.py`、`tests/test_learning_service.py`、`ReviewPage.test.tsx` |
| WAVE-A | 横贯 | 12 项 P0 体验硬伤全量修复（出题/判题、视觉模型回退、阅读器、资料整理撤销、整库备份、深色模式、KaTeX 公式） | `已验证` | 提交 `4bd98cc`；后端/前端全量门禁 + 隔离真机浏览器动态验收（含深色模式与 1080×800 窄屏 0 溢出） |
| PRUNE-01 | 瘦身 | 退役交互式 CLI REPL 与 Wiki 生成/维护链路（迁移 `graph/extractor.py` 与 `atomic_io`），净删 14,196 行冗余代码 | `已验证` | 提交 `f53d7c2`；旧 `wiki/` 文件只读保留不进索引；移除 `prompt_toolkit` / `rich` 依赖 |
| WAVE-B / B+ | W1 / W3 | 解析器含图检测、对话一键记笔记与页内引文分栏、练习/题库/复习/设置打磨、手写笔记 VLM+OCR 双引擎防脑补 `[模糊]` 校对、多图拼页、原图持久化随备份走与单篇 `.md` 导出 | `已验证` | 提交 `2d0a6a5` + `2603a47`；`service/note_import_service.py`、`NotesPage.tsx`、`NoteMarkdownPreview.tsx`、`tests/test_note_import.py`、`NotesPage.test.tsx`；真机 0 错误通过 |
| W5-RC-01 | W5 | 锁定发布依赖；Windows Electron + PyInstaller 桌面打包与安装 / 升级 / 退出 / 卸载验收 | `未开始` | **唯一剩余发布硬门禁**；W4-RESTORE-01 与瘦身前置已全部满足 |

## 2. 当前批次

同一时间只有**一个主交付批次 + 一个不互相阻塞的验证批次**。

- **主批次：已完成 Wave A P0 清零、CLI/Wiki 瘦身减重（-14,196 行）、Wave B 核心体验与 Wave B+ 手写笔记双引擎校对闭环**；下一主交付批次：**`W5-RC-01`**（Windows Electron + PyInstaller `onedir` + NSIS 桌面端打包与安装 / 升级 / 退出 / 卸载验收，当前唯一剩余发布硬阻塞）。
- **验证批次：已完成 Wave A/B/B+ 隔离沙箱真机浏览器全页验收（深色模式 + 1080×800 窄屏 0 溢出 + 0 报错）与 `W2-EVID-01` 真实模型抽查**。

## 3. 下一批候选（按依赖排序）

来自 2026-11-11 全项目审查（前端 / 后端 / 工程卫生三份结论汇总在 CHANGELOG 同日条目）。已在本分支修掉的不再列。

| 优先级 | 候选 | 为什么 | 粗估 |
|---|---|---|---|
| P3 | 增量同步按 `(mtime, size)` 短路 | **2026-11-11 实测降级**：真实库（538 MB 磁盘、47 份已索引资料）无变化同步只要 0.1 s、每次只哈希 8.9 MB；收益不到 0.1 s，却要引入「改了内容但 mtime 没变」的漏检风险。资料量到千份级再做 | M |
| P3 | 测试 fake 继续迁移（剩 54 处，`test_llm_fake.py` 有只减不增的棘轮）：`test_agent_loop.py` 等多为刻意回放原始流帧 / 截断 finish_reason 的用例，逐个判断再迁 | 一次性硬迁会丢掉边界覆盖 | M |

## 4. 发布阻塞项

进入 Windows Prerelease 之前必须全部 `已验证`：

1. ~~**W4-RESTORE-01** 整体备份 / 恢复~~：`已验证`（干净目录异地恢复、不含密钥与迁移/恢复回滚已验收）。
2. **W5-RC-01** 干净机器安装、sidecar 生命周期、升级 / 退出 / 卸载契约（细则见 `PROJECT_GUIDE.md` 发布验收）。
3. ~~**W2-EVID-01 真实模型抽查**~~：`已验证`（2026-11-26 真机集中体验 + 真实模型抽查通过）。
4. 核心 P0（E6.2、QA-LIVE-01、EVID-01）保持绿灯。

---

## 5. 已拍板决策（不再重复讨论）

| 决策 | 内容 | 依据 |
|---|---|---|
| RAG embedding | 向量库 qdrant 本地；不内置 ONNX 模型；embedding 走用户自配 API + Ollama 可选离线档；`fts_only` 是一等公民形态 | 调研报告 ch10 |
| 桌面版推迟 | P5G.2 门禁化；sidecar / server-info / 契约测试三结论必须吸收 | PRE_DESKTOP |
| 教学闭环 | 模型管教学、引擎管算术；推进由已掌握内容计算，不用 stage counter | DeepTutor 对照 |
| 掌握度 | 事实（`mastery_attempts`）→ 估计（`learning.contract`）→ 调度（SM-2 只写 `next_review`）；保留 SM-2 是刻意的 | E6.2（2026-11-05） |
| D-WIKI Wiki & CLI 退役 | ① 交互式 CLI REPL 与 Wiki 生成/维护链路（`/wiki/*`、`/wiki plan` 等）已于 `f53d7c2` 正式退役，仅保留 `agent.py web` 与 `agent.py library` 管理子命令 ② 概念提取迁至 `graph/extractor.py` 继续服务知识地图 ③ 用户磁盘上若遗留旧 `wiki/` 文件只读保留（文件树隐藏、不进检索），绝不作为回答或出题证据 | 2026-12-25 负责人拍板打包前减法瘦身 |
| 引用 | 确定性标签 `[Sxxxxxx]` + 运行时门禁只核对「引用真实」；「引用支持结论」单列 EVID-02，结果只作风险信号 | EVID-01（2026-11-11） |
| 动效 | 三档 token + 两条缓动 + 三档 spring；Motion 受限使用（复杂弹窗 / 抽屉 / 消息出现 / 布局变化 / 拖拽），`LazyMotion` + `m` 按需加载 | `DESIGN.md` §11 |
| 测试政策 | 风险驱动分层；LLM 单缝 `ScriptedProvider`；真实后端闭环门禁只替换模型；浏览器只留冒烟与稳定流程 | `tests/README.md` |
| Lint | Python 只开抓真 bug 的规则（`ruff.toml`）；未用 import 存量单独一批清 | 2026-11-11 |

## 6. 明确不做

- 八引擎 RAG 矩阵、GraphRAG / LightRAG（FTS5 + Qdrant + RRF 够用，新增手段须评测证明失败）
- LangGraph / Postgres 租约 / 多 worker durable runner / S3
- 多用户 / IM 渠道 / subagent 商店 / 50+ provider 兼容层
- TTS / 语音克隆 / 视频渲染 / i18n×10
- 思维链 / mood 展示；WS 传输层；会话分叉树
- CSS multicol 真分页；Obsidian 深耦合；Neo4j；PDF / DOCX 编辑；虚拟滚动库
- Motion 全站动画化；内置 ONNX embedding 模型
- 移动端验收（当前发布目标是 Windows 桌面端）

## 7. 状态口径与完成定义

状态只用：`待核对`（开工前先核对代码）· `未开始` · `进行中` · `已验证` · `暂缓` · `取消`。

一项只有同时满足以下条件才能标 `已验证`：

1. 用户触发路径、成功结果、失败结果和恢复动作明确。
2. 服务端真相源与前端临时状态边界明确，没有第二套业务状态。
3. 高风险逻辑有针对性测试（核心闭环优先进 `tests/test_live_core_loop.py`）。
4. 用户可见文案不泄露内部实现、思维链、本地绝对路径或密钥。
5. 本文、`PROJECT_GUIDE.md` 或专题真相源已同步，不留相互矛盾的描述。

同一时间只允许一个主交付批次和一个验证批次；参考项目不能直接往本文增项，必须先证明现有能力无法满足用户目标。**模型负责语言，代码负责事实**——新增机制都不得动摇这条线。

## 8. 来源索引

- 交付经过：[`../CHANGELOG.md`](../CHANGELOG.md)；v1.5 及以前完整路线：[`archive/delivery/ROADMAP_HISTORY_2026-09_11.md`](archive/delivery/ROADMAP_HISTORY_2026-09_11.md)
- 评审：[`reviews/2026-10-20-roadmap-review.md`](reviews/2026-10-20-roadmap-review.md)（本版 P0 批次与 GOV-01 的来源）
- 工作池细项（H-R2.x、FE-P1/P2、O7/O8 等未关闭的长尾）：保留在归档版 §1 的 W3 / W4 表里，重新启用前按 §7 先 `待核对`
- 专题真相源：[`PROJECT_GUIDE.md`](PROJECT_GUIDE.md) · [`DESIGN.md`](DESIGN.md) · [`FRONTEND_UPGRADE_PLAN.md`](FRONTEND_UPGRADE_PLAN.md) · [`rag_design.md`](rag_design.md) · [`RAG_EVAL.md`](RAG_EVAL.md) · [`LIBRARY_TREE_DESIGN.md`](LIBRARY_TREE_DESIGN.md) · [`QUESTION_BANK_DESIGN.md`](QUESTION_BANK_DESIGN.md) · [`CANCELLATION_DESIGN.md`](CANCELLATION_DESIGN.md)
- 参考：[`REFERENCE_PROJECTS.md`](REFERENCE_PROJECTS.md) → [`Bobodan参考项目调研报告.md`](Bobodan参考项目调研报告.md)（2026-09-02 快照，历史参考）
