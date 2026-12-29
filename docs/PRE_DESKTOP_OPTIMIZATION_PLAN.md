# Bobodan 桌面端打包前（`W5-RC-01`）全体优化与毕业论文冲优实施方案

> **版本**：v2.1（2026-12-28 定案，已完成 5 项产品与工程边界拍板）  
> **定位**：Wave A/B/B+ 完成后、Windows Electron + PyInstaller + NSIS 桌面打包（`W5-RC-01`）与毕业论文终稿冲刺前的**唯一整合优化施工文档**。  
> **权威关系**：遵循 [`README.md`](README.md) 权威链——排期优先级以 [`ROADMAP.md`](ROADMAP.md) 为纲，产品边界以 [`PROJECT_GUIDE.md`](PROJECT_GUIDE.md) 为准，视觉与动效硬约束以 [`DESIGN.md`](DESIGN.md) 为准。本文所有缺陷均经 5 路只读评审（真机隔离浏览器走查 + 前后端/学习/打包/论文源码审计）与 23 项 P0 独立交叉核验实锤（22 项完全确认、1 项边界纠偏、0 误报），并融合 `openhanako-reference`（Apache-2.0）与 `alma`（MIT，含 511 篇复盘）实战机制，零源码复制、零技术栈改写。

---

## 一、已拍板的 5 项核心决策（Locked Decisions）

以下 5 项设计决策已在开工前逐项确认，作为后续 `Wave 0 → Wave C1 → C2 → C3 → T1` 的硬约束：

| # | 决策主题 | 拍板结论 | 落地归属 |
|---|---|---|---|
| **D1** | **「学习计划」6 个后端 API 收口** | 在 `/review` 顶栏新增**极简折叠「当前学习计划」卡片**（消费现有 `GET /api/learning/plans`、`/today`、`POST /complete-task`，有活跃计划时展示今日任务与一键打卡，不新增一级导航）；同步修复 `learning/path.py` 缺今日日期/串课与 `workflow.py` 精确串匹配失灵，并将 `LearningPlan.deadline` 接入 SM-2 考前冲刺封顶。 | `Wave C3` |
| **D2** | **字体版权合规、自定义字体与 `mcp` 瘦身** | ① 用 **SIL OFL 1.1 开源霞鹜文楷（`LXGW WenKai GB Lite / Screen`）** 替换无再分发授权的商业字体仓耳今楷（`TsangerJinKai02`，3.92 MB），保留「文楷 / 宋体（Noto Serif SC）」双开源档位，打包构建彻底排除 `kami-reading/`；<br>② 设置 →「界面与阅读」新增**自定义阅读字体**能力（支持选择系统字体或导入用户自备 `.woff2/.ttf/.otf` 存至 `~/.bobodan/fonts/` 动态加载，100% 合规）；<br>③ 首版明确不做 MCP Web 运行时，将 `mcp` 拆出至可选依赖 `requirements-mcp.txt`（立省 ~29 MB Windows 原生二进制与 657 ms 冷启耗时，源码目录保留）。 | `Wave C2`（合规/拆依赖/换开源默认）+ `Wave C3`（自定义字体导入 UI） |
| **D3** | **全站核心术语统一** | 全站统一采用 **「资料库」**（收拢 ~26 处「学习项目 / 学习空间 / 项目工作台」漂移文案，与开题报告、API `/api/libraries`、隐私声明及备份恢复 100% 一致）；前端文件树对 `raw/inbox` 友好展示为中文「收件箱」并默认隐藏 0 份文件的预设空目录。 | `Wave 0`（文档口径）+ `Wave C3`（UI 文案统一） |
| **D4** | **阅读器目录交互形态** | 采用**融合形态**：平时为 OpenHanako 式**右缘 `64px` 悬停极细章节刻度 + 浮卡展开**（距顶避让阅读器工具栏、平时 `pointer-events: none` 零占位不挡划词）；点击右上角「目录」按钮可图钉切换为**推挤式固定侧栏**（自动收窄正文绝不遮挡正文与「原文/按小节」按钮，窄窗回退工具栏下抽屉）；目录项剥离重复的文档标题前缀。 | `Wave C1`（止血防遮挡）+ `Wave C3`（刻度浮卡精修） |
| **D5** | **开工顺序** | **先执行 `Wave 0`（优先清零 11 处文档/开题口径矛盾 + 修复 `service/citation_support.py` 真实回答 100% 误报 Bug 及回归测试）**，保障近期论文/材料交付口径零破绽；随后严格按 **`Wave C1 → Wave C2 → Wave C3 → Wave T1`** 顺序推进。 | `Wave 0` 立即先行 |

---

## 二、全维度实证问题清单（去重分级）

### 2.1 真机重度用户体验硬伤（`ux-tester` 隔离实测：1 `pageerror` / 1 HTTP 500 / 1 意外 503 / 25 项痛点）

1. **[P0] 非 DeepSeek 用户知识地图批量提取必崩 503 + 底层工具名泄漏**：配好自定义默认模型后，`web/backend/routers/graph.py:282,376` 与 `service/memory_consolidation.py:76` 仍硬读 `config.yaml` 的 `deepseek` 报缺 Key；未配 Key 时对话甩英文报错且无设置入口；练习页有 7 份资料却留空点出题时弹窗暴露底层工具名 **`question_generate`** 并误称无资料。
2. **[P0] 空模型时对话 `• 请选择` 弹 `160×8px` 空白条 + 设置谎报 `AI: 3/17 已配置`**：`ModelSelect` 渲染 0 子节点空框；本机未装/0 模型的 `ollama`/`lmstudio`/`vllm` 被标绿点计入已配置。
3. **[P0] 只读 PDF 暴露可点「编辑」按钮致 HTTP 500 + Uncaught `pageerror`**：点击 PDF「编辑」触发 `GET /api/kb/documents/{id}/content -> 500` 及 `localStorage` 异常，且空白编辑器「保存」按钮仍亮着可点。
4. **[P0] 阅读器 `chapter-rail` 目录浮层遮挡正文右侧与「原文/按小节」按钮**，直接拦截点击，且每条目录重复整篇文档标题前缀。
5. **[P0] 新增供应商点「保存」静默丢弃输入框内未点「添加」的模型 ID**（存成 `models: []` 致手写 VLM 失效），且「读取模型」后底部保存栏滚出视口未吸底。
6. **[P0] 冷启动倒置 + 空心 4 步引导**：首次打开 0 引导、术语四裂、「体验一节课/体验示例课」上下重复；建库后才弹的 `OnboardingDialog.tsx:88-112` 第 2 步无法填 Key、第 3 步无法上传首份资料、第 4 步却暴露无密钥时必报错的自动联网开关。
7. **[P0] 会话标题抓取被门禁丢弃的草稿并裸露原始 `**` Markdown**，展开过程块还露出系统前缀 `[Knowledge Bas...`。
8. **[P1] 高频交互与视觉细节**：
   - 点引文 `[1]` 不自动收文件树导致 1440px 下「四栏挤压」；右侧「本轮依据」Tab 在有 3 份来源后仍显示空占位；
   - DOCX 表格被压成单行 `|` 乱码；PDF 顶部暴露 `course_document` 英文与假摘要重复正文、`about:blank` 深灰原生栏；
   - 划词含公式带到对话复制出 KaTeX 双份换行乱码（未过滤 `.katex-mathml`），且「划线」正文无高亮标记；
   - 复习页裸露 **`掌握度 0.1875`**、**`正确答案是 false`**、原始反引号 `` `dist[v]` ``、内部前缀 `本地扩展 · course/inbox/`，且题库错题卡片缺少「变式重练」入口；
   - 知识地图默认隐藏细分概念造成 `Dijkstra` 孤立、无连边关系文字、Canvas2D 写 `var(--font-ui)` 退化为 **10px** 字体（违反 `DESIGN.md §5.3`），`ConceptSidebar` 将「需要复习」压成 4 行单字竖排（`需/要/复/习`）；
   - 浅色模式错题/前置徽章对比度仅 **`3.06:1`**（低于 WCAG AA `4.5:1`）；`1080×800` 窄窗三栏并开压折输入工具栏；`/` 命令面板倾倒 200 字底层 Skill 路由提示词；全站多处弹窗/重命名输入缺失中文 IME 合成守卫。

### 2.2 端到端流畅度与状态一致性瓶颈（前端 + 后端四段串联链）

> **核心架构联动警示**：下面四段共同制造了 Chat 响应慢与假流式体验。**绝不可只把 `AgentLoop` 改为 `emit_content=True` 而不先改造 `EventLog` 热路径内存化与 `Condition` 唤醒**，否则每 token 开关 SQLite + 20Hz 共锁轮询会被直接放大到逐字卡顿。

1. **[P0 联合链路]**
   - `web/backend/routers/chat.py:1375-1486`：`create_run` 返回 SSE 响应头前同步跑 `prepare_turn`（含 RAG/embedding 网络调用），阻塞 2–10s 拿不到 `stream_id`；
   - `service/turn_policy.py` + `service/evidence_policy.py:21-31`：`unavailable` 无索引不早停空转 ~20s；`LocalEvidencePolicy` 不认 `kb_seed` 触发双重检索与整段重写；
   - `core/agent_loop.py:369-371`：强制 `emit_content=False` 假流式（TTFT = 完整耗时 10–30s，取消时丢失全部已缓冲内容并将 `cancelled.reason` 写入 `assistant_done.content`）；
   - `core/event_log.py:55-76` + `web/backend/run_pump.py:32`：每 token 开关 SQLite + 4 条 PRAGMA，并与 20Hz 轮询共抢 `StreamStore._lock`。
2. **[P0] 流式中途切会话 / 切页不中止 SSE，导致跨会话串写与强行跳回 `/chat`**（`pages/ChatPage.tsx:200-244,266-269`、`chatActions.ts:242`、`lib/chatStateLedger.ts:45-50`）。
3. **[P0] 阅读器滚动四级雪崩（掉帧至 1–5 FPS）**：`DocumentReader.tsx:324-339` 非 passive `scroll` 每像素写 Zustand `persist`（`localStorage.setItem`）→ `ReaderPage.tsx:68` 订阅 `scrolls` 整页重渲染 → 未 memo 全文 Markdown/KaTeX 重解析 → `DocumentReader.tsx:423` 无依赖 `useEffect` 全 DOM 扫描。
4. **[P0] `DropdownSelect` 长列表一滚即关 + 向上展开压按钮**（`DropdownSelect.tsx:83-92`）。
5. **[P0] 主入口包体 257.6 KB gz（超 `DESIGN.md §17` ≤ 110 KB gz 红线 2.34×）+ 切页整壳闪白**：`AppShell.tsx:18-26` 静态导入全部 9 节设置与 `react-markdown`/`katex`，外加 **797.6 KB** 冗余 KaTeX `.ttf`/`.woff`；`App.tsx:26` 唯一 `<Suspense>` 在 `AppShell` 外层。
6. **[P0 隔离契约] SSE 续传 `openResume` 漏传 `X-Bobodan-Library-ID`**（`lib/api/transport.ts:356-366`，多标签跨库并发或空活跃库时违规）+ `AppShell.tsx:112-130,312-360` `loadScopedData` 无序号守卫且切库漏清 `useRagBackfillStore` / `useHandoffStore` / `useReaderTabsStore` / `bobodan:draft-stash:*` / 进行中导入。
7. **[P1] 流式击穿与长周期卡顿**：
   - `useChatStream.ts:73-90` 每 token `setLastWireAt` 击穿 30fps `StreamBuffer`；`ChatTranscript.tsx:20-26` 对带 `run_summary` 的全量历史穿透重渲染；流式 Markdown O(N²) 重解析；
   - `NotesPage.tsx:1190-1315` 分栏无防抖且重渲染全部历史笔记全文 `MathText`；
   - 聊天附图 6 MB × 6 Base64 直嵌 `.session/*.json` 拖垮 `GET /api/chat/sessions`；`kb_service.py:260-272` 上传全量重读 `raw/inbox/` 算 SHA-256；
   - `useBackendHealth.ts:21-40` 断线 >30s 泄漏无限重连循环且冷启动自动恢复不重拉 `settings`/`libraries`；
   - 多处内存泄漏（`NotesPage` Blob URL 与 `useConfirm` 卸载 `setState(updater)` 失效、`DocumentReader` 1s 定时器不清、`PracticePage` 辅导流无 abort）。

### 2.3 学习效率与核心教学闭环硬伤

1. **[P0] `kb_seed`（最长 4,000 字）写入 `user.content`**（`core/agent_loop.py:341-347`）：前后端零剥离，刷新/切回历史即爆 4,000 字教材墙，且破坏 `core/session.py:173` `remove_failed_turn_for_retry` 严格匹配。
2. **[P0] `directory_grep` 零命中陷阱**（`rag/query_router.py:13-22`、`rag/orchestrator.py:140-179`）：裸 `r"引用"` 误杀 C++/Python 提问；先算完高质量 `hybrid` 后扔掉，把整句送纯文本 `find()` 且跳过全部 PDF/DOCX/PPTX 返回 0 命中。
3. **[P0] `document_ids` 未下推 + 出题管线丢向量配置 & 漏 Wiki 隔离**（`service/kb_service.py:1109-1145`、`quiz/generator.py:619-631`、`quiz/pipeline.py:124-135`）：仅从全库 top-20 后置过滤大库必漏检；出题漏传 `config`、`collection="material"` 与 `weak_hit` 门禁；`kb_service.py:1141` 仍残留旧 `wiki` 人工置顶。
4. **[P0] SM-2 同日多题连对 5 分钟直冲 45 天 + 无视 `LearningPlan.deadline`**（`learning/scheduler.py:55-88`、`service/quiz_service.py:403`）。
5. **[P0] `ConceptExtractor` 跑完 `2N+2` 次付费调用后硬截断前 12 条**（`graph/extractor.py:199-233,397`）：第 4 节之后概念与关系白烧 Token 全丢弃；无跨文档前置关系。
6. **[P1] 刷题/掌握度/解析/笔记闭环断点**：
   - 逐题管线盲规划（不看文档大纲、不传 `weak_concepts`）+ 串行 1+N 次慢、不避历史题干、`_fallback_documents` 永切前 8 块；简答批改不传 `explanation` 致 23.3% 正确被误降 `partial` 且 0% 缓存命中；**错题变式答对后无 `variant_of` 关联，原错题永留错题本**；
   - 掌握度零时间遗忘衰减、概念名未归一化违背 D9、手动标 `needs_review` 排明天不进今日队列；
   - 3–4 轮对话即触发压缩而 `structural_checkpoint` 蒸发全部前文结论（`SUMMARIZER_PROMPT` 死代码）；
   - DOCX 原生公式 `<m:oMath>` 100% 丢失、单 `\n` 使 `chunker_v2` 退化为硬切公式/代码块、短块合并丢页码、`mode="full"` 同步清空付费 DeepSeek OCR；
   - 划线与手写/个人笔记无法一键出巩固题、`personal_knowledge_fts` 忽略 BM25 `rank`、后台 90s 记忆整理不查已确认项持续堆重复候选。

### 2.4 Windows 桌面打包（`W5-RC-01`）与产品生命周期硬阻塞

1. **[P0 必中 `WinError 32`] SQLite 跨线程关连接静默失败**：`core/db.py:44-73` 默认 `check_same_thread=True`，Python 3.13.9 实测跨线程 `close()` 抛 `ProgrammingError` 被 `except Exception: pass` 静默吞掉；`_WAL_ENABLED`/`_MIGRATED` 无锁；`MemoryService`/`ConceptService`/`UsageService` 每请求新建不关。
2. **[P0 取消失效 & 烧钱] `GuardedProvider` 吞 `RunCancelled` + `/replay` 僵尸流**：`core/stream_guard.py:196-205` 在首包前/重试间隙取消时把 `RunCancelled` 重包成 `ProviderError`；`routers/chat.py:1185-1215` `/replay` 缺 `finally: note_disconnect`；`openai_compat.py` 每次新建 `httpx.Client(timeout=300)`。
3. **[P0 高危安全] 本地 8000 端口零鉴权 / 零 Host·Origin·CSRF 防护 + 明文密钥**：`web/backend/app.py:48-138` 易被恶意网页通过 DNS Rebinding 或 `multipart/form-data` 简单 POST 扫盘、还原备份、绕过确认联网或通过 `fetch-models` 做本地 SSRF；`provider.json` 明文存 Key。
4. **[P0 数据一致性] `workspace_write_lock` 生产代码 0 调用** + `run_document_ocr`/`move_document` 非事务 + `library_service._atomic_json` 固定 `.tmp` 竞态 + 同会话无写互斥。
5. **[P0 PyInstaller 必崩] 动态导入 + 零 `sys._MEIPASS` + 缺 `socksio`**：`rag/parsers/__init__.py:46-52` `importlib.import_module` 打包后 4 类解析器静默全挂；`config.yaml`/`skills`/`FRONTEND_DIST` 未适配冻结路径；缺 `httpx[socks]` 在 Clash/v2rayN `ALL_PROXY=socks5://` 下必崩。
6. **[P0 桌面劫持] 6 处 `ReactMarkdown` 无 `target="_blank"`**（Electron 点击外链整窗跳离）+ **全局无 `window` 拖拽 `preventDefault()`**（拖偏整窗跳 `file://`，拖文件夹仅读 0 字节句柄）。
7. **[P0 合规与体积]** 未授权默认字体（D2 已定用霞鹜文楷替换）+ `mcp` 冗余二进制（D2 已定拆可选）+ `requirements.txt` 未锁定 + `THIRD_PARTY_NOTICES.md` 残留已删依赖。
8. **[P0 Sidecar 契约]** 缺零孤儿退出联动（强杀后锁死 Qdrant）、缺无 TOCTOU 端口握手、缺单实例锁、缺脱敏轮转日志、未适配 OneDrive `FOLDERID_Documents`。
9. **[P1 长周期断层]** `tools/rag_search.py` 与 `specialists.py` 静态配置缓存“重启才生效”；路径含 `#`/`%`/`?`（如 `C# 课程`）炸裸拼 SQLite URI（`library_files.py:169`、`diagnose.py:37`）；`backup_service.py` 漏备 `.bobodan/organize/` 且同机恢复默认覆写原库指向；缺升级前库快照、NSIS 卸载契约、一键脱敏诊断包与桌面复习提醒；新建库仍创建退役 `wiki/` 空目录。

### 2.5 毕业设计与答辩论文 3 颗致命“数据雷”

1. **核爆雷 #1：引用支持度 `FPR=0.000` 实测为 100% 误报** — `e2e_rag_results.jsonl` 48 轮真实回答触发的全部 **15 条 `support_warnings` 15/15 全为误报**（7/15 来自 `service/citation_support.py:276-309` `_extract_labeled_blocks` 把 `kb_seed` 末尾脚部提示词解析成原文并反盖短摘要；2/15 极性正则无宾语误撞；6/15 中文元陈述/表格碎片/双源综合子句误杀）。
2. **核爆雷 #2：评测滞后、0 人工签字、死代码漏计与图文矛盾** — `thesis/eval_results/` 停留在 2026-12-07；`quiz_review.jsonl` **0/37 人工签字**且仍是修复前坏样本（100% 单选、73% 选 B、0% D、97% medium）；`e2e_rag_results.jsonl` **0/96 人工复核**，仍存 `unanswerable` 越界率 `0.600`；`scripts/eval_e2e_rag.py:202-205` 监听不存在的 `status` 事件致 96 行 `guard_retries` 全记 0；`sim_curve.csv`（seed 0：`fixed 0.414 > random 0.365`）与 5 种子均值表（`random 0.399 > fixed 0.371`）直接矛盾。
3. **核爆雷 #3：与开题 v5 承诺脱节 + 11 处文档口径打架** — 开题承诺 4 组消融 × 3 状态 × 4 任务，实际仅 2 变体、**0 次 `hybrid`**、`honest_degradation` 只查工具元数据不查正文、`bobodan` 均值延迟暴增 **+40.6%（9.02s→12.68s，无索引空转 20s）**；RGB 信息整合倒退 `-10pp` 且隐藏反事实列；存在 **11 处明确文档/开题矛盾**（详见 `Wave 0` 清单）。

---

## 三、OpenHanako × Alma 实战机制融合规格与红线防御

### 3.1 强烈推荐吸收的核心机制映射

| 领域 | 融合来源与精确机制 | 落地到 Bobodan |
|---|---|---|
| **UI 布局与阅读质感** | OpenHanako `SidebarLayout` + Alma `sidebar_narrow.go`（边界跨越瞬间逐级折叠伴随栏/左栏、尊重用户手动状态、`useSidebarResize` 透明事件盾牌与 `body.resizing` 禁过渡）+ OpenHanako `ChapterRail` + Alma `chatview_title`（`scrollTop > 10px` 淡入 1px 顶栏发丝边）+ Alma `messages_markdown` / `w5_codeblock`（无外框去竖线极简表格、`QuoteItalic = false` 中文引用非斜体、超长代码块 `Sticky` 吸顶 Copy + Wrap、复制剥离末尾 `\n`）+ OpenHanako `AnchoredPortal` / `SettingsModalShell` / `ProviderStep`（放行自身滚动、吸底 Footer、过滤非 ASCII 误粘贴、测连放行） | 根治四栏挤压、目录遮挡、DOCX 表格乱码、长下拉滚不动、供应商弹窗丢模型与保存键裁切、冷启动空心引导 |
| **UX 唯一状态账本与防打架滚动** | Alma `threadStateLedger.ts`（`entryFence` + `requestedAt` + `SendKey` 不可变行键 + `reason:'reset'`）+ OpenHanako `streaming-slice`（按 `(libraryId, sessionId)` 键控后台并行流、完成只标侧栏未读红点绝不强跳 `/chat`）+ `core/session-health.ts`（读时自愈孤儿 `toolResult`）+ Alma `PM-154` / OpenHanako `useContinuousBottomScroll`（`wheel` 意图优先 `pinDisengagedRef`、`ResizeObserver` 同时测内容/Footer/输入栏视口收缩、`1 - exp(-dt/85)`、`scrollerEpoch`）+ Alma `ux1_stop`（**Stop→Send `350/500ms` Coyote Time 鼠标防误发** + 四层 `Esc` 责任链）+ 双重 IME 守卫 + `uxSplitError` / `ux4_conn`（1.5s 静默/10s 手动 Retry）+ OpenHanako `ToolGroupBlock`/`ProcessFoldBlock` | 彻底消灭切会话串流、滚底打架、停止键误发、拼音选词误关窗、英文报错与内部工具名泄漏 |
| **动效体系与 Windows 单色视觉触觉** | 严守 `DESIGN.md §11`（过冲 `≤ 2%`、`LazyMotion + m`）：吸收 Alma `menuPop`（180ms 进 / 120ms 出同用 `ease-out`，退场快于进场，可中断）+ OpenHanako `useAnimatePresence`（50 行零包体纯 CSS 退场）+ **Win32 禁用全屏弹窗 `backdrop-filter`** + **Win32 4px 静默滚动条** + 独立 `--scrim-*` 令牌 + Alma `p3_animclock`（`25fps` 前台 / `10fps` 后台共享低频动画时钟）+ OpenHanako `hana-stream-tail-in`（100ms 末尾渐显跳过 KaTeX/代码）+ **Windows 无外设单色「视觉触觉」4 件套**（`mcCopySweep` 复制 8% 柔扫 / `45ms` 墨蓝 1px 发丝定位环 / 固定槽位 `120ms` 图标交叉 / `2px` 状态轻落并豁免 `tabular-nums`）+ 暖纸 `splash.html` 200ms 交接 | 零包体增重下实现 60fps 原生桌面高级质感，全面支持 `prefers-reduced-motion` |
| **前端渲染性能** | Alma `PM-019` / `PM-210` + OpenHanako `MarkdownContent`：33–40ms 脱离 React 节流缓冲（`lastWireAt` 改 ref）+ **顶层块级增量冻结 `splitStreaming`**（前 `N−2` 块 `React.memo` 冻结，提速 7.3×–7.5× 且保护划词选区）+ **组件 `key` 剥离 `isStreaming`** + 按消息对象 `WeakMap` 派生缓存 + 滚动回调只读 `scrollTop` + 图片头尺寸预留 `aspect-ratio` & Blob URL LRU + 剔除 797.6 KB 冗余 KaTeX `.ttf/.woff` | 压回 `≤ 110 KB gz` 首屏预算，消除流式卡顿、阅读器雪崩与切页闪白 |
| **后端流、SQLite 与本地安全** | OpenHanako `session-stream-store` + Alma `wshub/turns`（活跃 `run_id` 内存环形队列 `deque(maxlen=4000)` + `Condition` 唤醒，SQLite 仅 1s 节流/检查点落盘）+ Alma `turns/watchdog`（三层看门狗，**等待用户点击 HTTP 409 确认卡期间 `AfterActive` 暂停计时** + 本地 Ollama 放宽宽限）+ Alma `store.go`（`uriPath` 转义 `%`/`?`/`#`、`auto_vacuum=INCREMENTAL` 先于 `WAL`、`BEGIN IMMEDIATE`）+ SHA-256 `writeOnce` 附件落盘 + OpenHanako `size:mtime_ns` 会话投影缓存 + Alma `originguard`（`Host` + `Origin` + `Sec-Fetch-Site` 入口直接 403）+ 256-bit `BOBODAN_API_TOKEN` + 分窗 CSP + `"********"` 脱敏补丁 + Windows DPAPI/`safeStorage` + `log-redactor` 脱敏 | 根治真流式锁争用、`WinError 32`、`C#` 路径炸库、Base64 膨胀与本地跨站/DNS Rebinding 漏洞 |
| **Windows Electron / Sidecar / NSIS** | `vite.config.preload.js` 单文件 `preload.bundle.cjs` + Python 自绑 `127.0.0.1:0` 写 `server-info.json` 消 TOCTOU + `windowsHide: true` 零黑框 + `5ms` 首 5s 高频探活（`Proxy: nil` 绕过 Clash）+ Defender 双时钟（90s→5min）+ `OnSpawn` 早退登记 + **`BOBODAN_STDIN_WATCHDOG=1` 环境变量管道 EOF 瞬停（免 C++ 编译与杀软误报）** + `before-quit` 三段关闭（含 `will-prevent-unload`）+ **`app.setAppUserModelId`**（防 Win 10/11 静默吞复习 Toast）+ 可执行文件打开强制 Reveal + Copy+Truncate `10MB × 5` 脱敏轮转日志 + GPU 软渲染自愈 + OpenHanako **NSIS 五铁律**（`CRCCheck off`、**`icacls "$INSTDIR" /grant *S-1-15-2-2:(OI)(CI)(RX)`** 防 GPU `0x80000003`、按 `$INSTDIR` 清旧进程、per-user 安装、卸载绝不删用户资料目录）+ Alma **`--self-test` 无窗沙箱 JSON 打包门禁** | 一次性扫平 `W5-RC-01` Windows 桌面端真机部署全链路地雷 |

### 3.2 明确不照搬 & 许可证毒药 / 反向踩坑红线

- **不照搬技术栈与越界能力**：不换 Go/MyGo UI 或 Hono/Node 后端、不引入 WebSocket（`ROADMAP §6`）、不引入角色拟人/情绪块/社交 IM/移动端/云中继/Computer Use/多 Agent 控制台/插件市场/自建 OTA/TipTap/虚拟滚动库/36 节设置。
- **严禁触碰许可证毒药**：绝不引入 Alma 内置的 `@strudel/web`（AGPL-3.0）、`elkjs`（EPL-2.0）、Twemoji 图形（CC-BY 4.0）、184 格大图 Sprite 及 macOS 私有 `MTActuator` (`haptictool`)。
- **规避两家自身反向坑**：① 绝不抄 OpenHanako 全局 `:focus-visible { outline: none !important }`（破坏键盘无障碍）；② 绝不抄 OpenHanako 顶层静态全量 `import motion`（破坏 110 KB 预算）；③ 绝不抄 Alma 将弹窗 Footer 放进 `Scroll` 内部（导致保存键滚出视口，撞 Bobodan L2-5 契约）。

---

## 四、五阶段分批执行路线图（`Wave 0 → C1 → C2 → C3 → T1`）

### Wave 0：答辩与文档排雷 + `citation_support` 止血（约 0.5–1 天，立即先行）

**目标**：消除近期向导师汇报/写论文时最易露馅的 11 处口径矛盾，拆除「`FPR=0.000` 实为 100% 误报」核爆雷。

1. **修复 `service/citation_support.py` 100% 误报 Bug 并补回归测试**：
   - 修复 `_extract_labeled_blocks`（`service/citation_support.py:276-309`）：保留 `kb_seed` 单行条目的首行原文，显式截断 `KB_SEED_NOTE` / `CITATION_INSTRUCTION` 脚部提示词，防止脚部提示词覆盖真实来源摘要；
   - 过滤 Markdown 表格碎片与元说明陈述（如“本地资料里这一节…”）；收紧 `_PREDICATE_POLARITY_PAIRS` 要求极性词项共享核心宾语/主题词；兼容双标签联合引用的证据聚合校验；
   - 在 `tests/test_citation_support.py` 补齐基于真实 `kb_seed` 文本与上述误报样本的回归用例（先红后绿），并在 `e2e_rag_results.jsonl` 48 轮真实回答上复测核验误报率骤降。
2. **修复评测脚本两处统计缺陷**：
   - 修复 `scripts/eval_e2e_rag.py:202-205` `guard_retries` 死代码监听（改为读取 `AgentLoop` 真实重试事件/字段）与 `_detect_honest_degradation`（改为校验回答正文是否实际披露降级）；
   - 修复 `scripts/eval_learning_sim.py:358` 导出 5 种子均值曲线而非单次 `seed=42`，消除 `sim_curve.csv` 与表格图文矛盾。
3. **一次性清零 11 处文档与开题口径矛盾**：
   - `docs/PROJECT_GUIDE.md`：移除已退役的 AI Wiki 现役描述与“首版不做 OCR”、把「导出到 Obsidian」降回规划边界、同步题量 `[2/5/10]` 与当前 6 项导航；
   - `docs/DESIGN.md`：修正 §3.3「设置页不得编辑 API Key」与实际冲突、统一 9 节设置计数与右栏仅 `/chat` 渲染说明；
   - `docs/LIBRARY_TREE_DESIGN.md`：移除 §7「明确不做 OCR」过期条；
   - `README.md` / `PRIVACY.md` / `THIRD_PARTY_NOTICES.md`：明确 MCP 拆为可选/非桌面首发、移除 `THIRD_PARTY_NOTICES.md` 已删除的 `prompt_toolkit`/`rich` 并标注霞鹜文楷替换计划、补全 `events.db` 与 `.bobodan/traces/` 隐私披露；
   - `thesis/build_proposal_v5.py` & `thesis/bobodan_course_defense_ppt169_20261227/design_spec.md`：同步删除已退役 CLI `prompt_toolkit/rich` 与 MCP 核心层表述、更新多 SQLite 分库架构口径、统一 KV 缓存命中率与测试计数标注口径。
   - **验收门禁**：`pytest tests/test_citation_support.py tests/test_architecture_boundaries.py` 全绿；11 处矛盾逐条核销。

---

### Wave C1：体验止血、真流式四段联合修复与前端唯一状态账本（3–4 天）

**目标**：彻底解决“假流式慢、切会话串流、阅读器掉帧、真机崩溃与主包超标”。

1. **后端四段真流式联合改造**：
   - `core/event_log.py` + `web/backend/run_pump.py`：活跃 `run_id` 改内存有界环形队列 `deque(maxlen=4000)` + `Condition` 唤醒，SQLite 仅对检查点与 1s 节流快照复用连接写盘；
   - `web/backend/routers/chat.py`：`create_run` 50ms 内先返回 `run_started` + `stream_id`，将 `prepare_turn`/`MemoryInjector`/`prune` 移入 `event_stream()`；`/replay` 改读者引用计数并补 `finally: note_disconnect()`；
   - `service/turn_policy.py` + `service/evidence_policy.py` + `core/agent_loop.py`：`unavailable` 无索引早短路（<0.5s）；`LocalEvidencePolicy` 承认有效 `kb_seed`；无前置工具阻塞时开启真流式 `emit_content=True`；取消路径保留已输出半成品，修复 `GuardedProvider.complete_stream` 放行 `RunCancelled`；
   - `core/agent_loop.py:341-347` + `core/session.py`：`kb_seed` 移入 `turn_context`，`user.content` 永存干净原提问（含历史读时剥离与孤儿 `toolResult` 自愈）；修复会话标题不抓废弃草稿且剥离 `**`/`#`。
2. **前端多会话唯一账本、流式块冻结与真机 P0 清零**：
   - 按 `(libraryId, sessionId)` 键控重构流式状态账本（`entryFence` + `SendKey` + 后台流仅标未读绝不 `navigate('/chat')`）；`transport.ts` `openResume` 补带快照 `X-Bobodan-Library-ID` + `sleep` 响应 abort + reader `finally` 释放；`AppShell` 切库统一 `resetAllLibraryScopedStores()` 与 `loadScopedData` 序号守卫；
   - `useChatStream` 将 `lastWireAt` 改 `useRef`、33–40ms 脱离 React 节流缓冲；落地顶层块级增量冻结 `splitStreaming`（`key` 剥离 `isStreaming`）+ `WeakMap` 派生缓存 + 拆出独立 `Composer` 组件；强化 `useStickyBottomScroll`（`pinDisengagedRef` + `ResizeObserver` 观测输入栏收缩 + `scrollerEpoch`）；
   - **真机 P0 清零**：`routers/graph.py` 与 `memory_consolidation.py` 统一读 `preferences.ai.default_provider`；只读 PDF/DOCX/PPTX 隐藏「编辑」+ 后端返回 409 + 加载失败禁「保存」；修阅读器滚动 `160ms` 被动防抖 + 去掉 `ReaderPage` 顶层 `scrolls` 订阅 + 补齐高亮 `useEffect` 依赖 + 目录先改推挤/避开工具栏不遮挡；修 `DropdownSelect` 捕获 `scroll` 放行自身面板与上下翻转；修新增供应商底部吸底保存 + 自动收纳未点添加的模型 ID；统一中文无 Key 引导错误卡（删 `question_generate` 暴露）+ 空 `ModelSelect` 友好引导 + 0 模型本地服务不标绿；
   - **主包瘦身**：`<Outlet />` 内层加 `<Suspense>` 消除切页闪白；`React.lazy` 拆分 `SettingsDialog` / `CommandPalette` / `ChatWorkspacePreview` 等，压回 `≤ 110 KB gz`。
   - **验收门禁**：全量 `.\scripts\quality.ps1` 绿灯；真机 TTFT `< 1.5s`、`unavailable` `< 0.5s`；20KB 长公式流式与阅读器稳定 60fps；主包 `≤ 110 KB gz`；非 DeepSeek 全流程 0 报错。

---

### Wave C2：桌面安全、稳定性基建与 `W5-RC-01` Windows 打包就绪（3–4 天）

**目标**：清零全部 `WinError 32`、本地安全漏洞、PyInstaller 打包必崩点与合规阻塞，产出可安装可自检的 Windows RC 包。

1. **SQLite 铁律、并发写锁与存储去膨胀**：
   - `core/db.py` 改为进程级线程安全连接池（`check_same_thread=False` + 每连接 `RLock` + `wal_checkpoint(TRUNCATE)` 安全关闭），`_WAL_ENABLED`/`_MIGRATED` 加锁；所有只读/读写 SQLite URI 统一走 `uri_path()` 转义 `%`/`?`/`#`；新建库先 `auto_vacuum=INCREMENTAL` 再 `WAL`；写事务用 `BEGIN IMMEDIATE`；
   - 全仓统一 `core/atomic_io.py` 替代自写 `_atomic_json`；同步/导入/移动/整理/备份接入 `workspace_write_lock`；`run_document_ocr` 与 `move_document` 纳入单事务；修 `rag/retriever.py` 锁外 Use-After-Release 与 `tools`/`specialists` 静态配置缓存；
   - 聊天附图改 SHA-256 `writeOnce` 独立文件（`.bobodan/attachments/`）并随备份走；会话列表改 `size:mtime_ns` 修订签名缓存；`import_files` 按文件大小短路去重；`backup_service.py` 补 `.bobodan/organize/` 目录、流式写 ZIP 与同机恢复冲突保护。
2. **双层本地安全墙与依赖合规瘦身（落地 D2）**：
   - FastAPI 落地 `OriginGuard` 中间件（`Host` + `Origin` + `Sec-Fetch-Site` 入口直接 403）+ 启动 256-bit `BOBODAN_API_TOKEN` Bearer 鉴权 + 分窗 CSP + `"********"` 密钥脱敏补丁 + Windows DPAPI/`safeStorage` 加密 `provider.json` + `fetch-models` SSRF 防护；
   - 前端 6 处 `ReactMarkdown` 统一安全外链 + 全局 `window` 禁默认拖拽导航 + 文件夹递归导入；
   - **合规与瘦身**：引入 SIL OFL 1.1 **霞鹜文楷（`LXGW WenKai`）** 替换 `kami-reading/` 仓耳今楷并设为默认阅读字体，更新 `THIRD_PARTY_NOTICES.md`；将 `mcp` 拆至 `requirements-mcp.txt`；剔除 797.6 KB 冗余 KaTeX `.ttf`/`.woff`；升级 `httpx[socks]` + WinINet 代理兼容；锁定 `requirements.lock` + 生成 CycloneDX SBOM 与 `SHA256SUMS.txt`。
3. **PyInstaller + Electron 桌面壳 + NSIS 五铁律 + `--self-test`**：
   - 新增 `core/paths.py`（统一 `sys._MEIPASS` 冻结路径）；修复 `rag/parsers/__init__.py` 动态导入；
   - 落地 `desktop/`：`vite.config.preload.js` 单文件 `preload.bundle.cjs` + 暖纸 `splash.html` 200ms 交接 + `windowsHide: true` 零黑框 + Python 自绑 `127.0.0.1:0` 写 `server-info.json` + `5ms` 首 5s 探活（`Proxy: nil`）+ Defender 双时钟（90s→5min）+ `OnSpawn` 早退登记 + **`BOBODAN_STDIN_WATCHDOG=1` 管道 EOF 零孤儿退出** + `before-quit` 三段关闭（含 `will-prevent-unload`）+ 单实例锁 + `app.setAppUserModelId('com.bobodan.app')` + `will-navigate`/`setWindowOpenHandler` 双拦截 + 系统打开可执行文件强制 Reveal；
   - `SHGetKnownFolderPath` 适配 OneDrive 文档目录 + Copy+Truncate `10MB × 5` 脱敏轮转日志 + GPU 软渲染自愈 + 升级前自动 SQLite 快照 + 设置页「一键导出脱敏诊断包」；
   - 编写 `build/installer.nsh` 落地五铁律（`CRCCheck off`、`icacls "$INSTDIR" /grant *S-1-15-2-2:(OI)(CI)(RX)`、按 `$INSTDIR` 清旧进程、per-user 安装、卸载绝不删用户资料目录）；实现 `bobodan-server.exe --self-test` 无窗沙箱 JSON 门禁。
   - **验收门禁**：干净 Windows x64 环境 `--self-test` 全绿；无白屏无黑框启动、任务管理器强杀零孤儿进程、备份恢复 0 `WinError 32`、Clash `socks5` 代理正常、跨站 POST / DNS Rebinding 100% 403。

---

### Wave C3：学习效率飞跃、质感微动效与产品周期收口（3–4 天）

**目标**：打通核心学习算法瓶颈，补齐全部已拍板 UX 体验（D1–D4）与暖纸微动效。

1. **核心学习算法与检索/出题/复习提质**：
   - `document_ids` 与 `collection="material"` 下推至 SQLite FTS5 / Qdrant 原生过滤，删除 `kb_service.py:1141` 旧 Wiki 人工置顶；修 `directory_grep` 收窄 `r"引用"`、改在 `chunks` 检索并回退 `hybrid`；校准 `evidence_quality.py` 双向误杀/漏放与 FTS5 标题加权；
   - 出题管线全量透传 `config`/`collection="material"`/`weak_hit`；逐题规划喂入文档大纲、`weak_concepts` 与历史避重题干，共享文档前缀 `max_workers=3` 并发提速至 ~12s；简答批改拆 `system/user` 缓存前缀并传入 `explanation`；新增 `questions.variant_of` 列打通变式题答对消除原错题；
   - SM-2 落地**同日防膨胀冷却锁** + **接入 `LearningPlan.deadline` 考前冲刺封顶**；掌握度升级 `weighted-window/v2`（超期可提取度衰减、跨会话掌握门槛、概念名归一化对齐 D9、手标 `needs_review` 立即入今日队列）；修 `ConceptExtractor` 章节配额与先筛后抽关系（省 60%+ 费用）+ 跨文档轻量前置建议；
   - 三层流看门狗（等待确认卡期间 `AfterActive` 暂停计时 + 本地模型 1h 宽限）；修 DOCX `<m:oMath>` 公式与标准 Markdown 表格、`chunker_v2` 合并元数据与 OCR 按页抽取本地缓存；打通「基于笔记/划线出巩固题（标 `personal_note`）」与笔记 FTS `rank ASC` 排序、克制后台记忆整理去重；
   - 落地 **D1**：在 `/review` 顶栏加极简折叠「当前学习计划」卡片，修 `learning/path.py` 今日日期/过滤与 `workflow.py` 归一化匹配。
2. **暖纸 UI/UX、自定义字体、融合目录与 Windows 视觉触觉（落地 D2/D3/D4）**：
   - **D2**：设置「界面与阅读」支持**自定义阅读字体**（选系统字体或导入 `.woff2/.ttf/.otf` 至 `~/.bobodan/fonts/` 动态 `@font-face`）；
   - **D3**：全站文案统一为 **「资料库」**，树视图友好展示「收件箱」并隐藏空预设目录，改造 `OnboardingDialog` 为 3 步实操（选库 → 填 Key 测通 → 拖首份资料）；
   - **D4**：阅读器实现**右缘 `64px` 极细刻度悬停浮卡 + 点击「目录」切推挤式固定侧栏**；
   - `SidebarLayout` 边界自适应退让（尊重用户手动状态）+ 拖拽事件盾牌；Stop→Send `350/500ms` Coyote Time + 全站双重 IME 守卫 + 四层 `Esc` 责任链 + `1.5s/10s` 断线宽限条；无外框表格 + 非斜体中文引用 + 超长代码块吸顶 Copy；划词过滤 `.katex-mathml` + 划线荧光高亮 +「本轮依据」按 `sig` 绑定；
   - 落地零包体 `useAnimatePresence`、Win32 禁用全屏 `backdrop-filter`、Win32 4px 静默滚动条、`25fps/10fps` 共享动画时钟、流式末尾渐显（跳过 KaTeX）与 Windows 单色「视觉触觉」4 件套；
   - 修复复习/题库格式泄漏（整数百分比、`正确/错误`、渲染反引号、可读文档名、题库错题增「变式重练」）、浅色徽章对比度 `≥ 4.5:1`、知识地图默认展示连边关系标签与真实字体、`ConceptSidebar` 排版、`/` 面板短中文简介、考前复习手册导出、Windows 托盘/Toast 复习提醒，以及新建库停止生成 `wiki/` 目录。
   - **验收门禁**：全量回归覆盖所有学习算法；1080×800 / 1440×900 浅深双色真机 0 缺陷；WCAG AA 对比度与 `reduced-motion` 100% 达标。

---

### Wave T1：毕业论文六维量化实验收口与答辩冲优（1–2 周，紧随 C1–C3）

1. **论文 4 大去流水账核心创新点**（紧扣《面向个人知识库的能力感知型检索增强智能体设计与实现》）：
   - ① 四维运行时「能力感知」建模与「自知—自述—自适」闭环（通道 × 索引 × 工具 × 证据，含 VLM→OCR 多模态分流，正交于 CRAG/Self-RAG）；
   - ② 免外部分词轻量双路混合检索（CJK 2-gram + 过滤下推 + Qdrant RRF）与 `fts_only` 弱命中证据门控；
   - ③ 程序控制流级双层证据/引用门禁（`LocalEvidencePolicy` + `[Sxxxxxx]` `CitationPolicy` + 真实低误报支持度预警）与前缀 KV 缓存友好型上下文工程；
   - ④ 基于同一原文真相源的教育学习闭环与「事实—估计—调度」三分掌握度契约（含前置依赖拓扑溯源与防膨胀/考前封顶 SM-2）。
2. **第五章「六维量化实验矩阵」全脚本复跑冻结**：
   - **Exp 1（中文多模式检索）**：扩充真实多格式库至 60–80 题（PDF/PPTX/DOCX/MD，含 50+ 换述题）+ `sample_corpus_v2` + `long_doc_corpus`，跑齐 `FTS5-only` vs `Vector-only` vs `Hybrid(RRF)` 与权重消融；
   - **Exp 2（核心 4 组消融 × 3 状态 × 2 模型）**：`Naive RAG` / `+Capability State` / `+Guardrails(No weak_hit)` / `Bobodan Full` ×（`hybrid`/`fts_only`/`unavailable`）×（`DeepSeek` + `Qwen2.5-7B` 或 `MiniMax`），**100% 人工复核越界率与回答级降级披露率**；
   - **Exp 3（公开 RGB 基准 + 引用支持度真实评测）**：RGB 扩至 80 组并正面剖析信息整合权衡；引用支持度在**真实 LLM 回答（≥80 句人工标注）**上汇报修 Bug 后的真实 `Precision/Recall/FPR`；
   - **Exp 4（系统工程压测 & KV 缓存受控多轮对照）**：10 组 × 5 轮受控多轮 KV 缓存与成本对比；Wave C1 真流式 TTFT 降幅 & 块冻结渲染提速；100 → 50k chunks SQLite/Qdrant 延迟、磁盘膨胀与内存拐点；
   - **Exp 5（学习闭环与调度仿真）**：重跑出题并完成 **100% 人工 5 维打分签字**关闭 `W1-QUALITY-01`；90 题三态批改；30 天 5 种子均值仿真对比 `Random / Fixed(3d,5d) / Bobodan SM-2 / FSRS-5`；
   - **Exp 6（12–15 人真机可用性与降级信任校准实验）**：标准 **SUS 量表** + 4 项任务完成率 + A/B 对比“静默降级 vs 显式降级卡”识破无依据回答准确率。
3. **6 章论文黄金结构**（2.0–2.5 万字：60% 核心技术与实验 + 25% 系统设计与实现 + 15% 综述与总结），配套 10 大答辩灵魂拷问反制数据全部锁死在最新代码基线上。
