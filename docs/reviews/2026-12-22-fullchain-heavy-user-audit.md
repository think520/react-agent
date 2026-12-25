# Bobodan 全链路重度体验审查、前后端根因清单与开源产品对标优化蓝图

> **审查日期**：2026-12-22 · **代码基线**：`main` HEAD `6b23973`  
> **整改闭环状态（2026-12-25）**：本清单中的 **Wave A（12 项 P0：`4bd98cc`）**、**CLI REPL / Wiki 退役瘦身（`f53d7c2`）**、**Wave B（解析器/笔记/引文分栏/练习设置：`2d0a6a5`）** 及 **Wave B+（手写双引擎防脑补/原图随备份/单篇导出：`2603a47`）** 已全部实施并通过全量测试与真机复验，详见 [`../ROADMAP.md`](../ROADMAP.md) 与 [`../../CHANGELOG.md`](../../CHANGELOG.md)。  
> **审查方式**：两轮隔离真机浏览器重度学习者全流程实测（Pass 1 共 106 步 + Pass 2 共 105 步，全部完成）+ 前后端全仓源码逐行审计（精确到 `file:line`）+ 10 余款 GitHub 开源学习助手/知识库产品横向对标。  
> **文档性质**：审查与整改输入文档（按 [`../README.md`](../README.md) 权威链属第 5 层；具体排期以确认写入 [`../ROADMAP.md`](../ROADMAP.md) 为准）。

---

## 0. 审查覆盖范围与证据等级

| 维度 | 覆盖情况 | 证据来源 |
|---|---|---|
| **真机重度用户实测（Pass 1）** | 已完成 6 大阶段（资料库同步/整理/阅读器 KaTeX & DeepSeek OCR、知识地图提取与审查、对话公式推导与原生图片附件、练习/题库/复习闭环、个人笔记预览），全程 0 控制台报错、0 HTTP 4xx/5xx | 隔离环境 `http://127.0.0.1:8765` 106 步实机记录与截图 |
| **真机深水区实测（Pass 2）** | 已完成全部 4 项复验（设置全页与本地备份创建/校验、深色模式 4 页 WCAG 计算对比度实测、`1080×800` 窄屏分屏 3 页溢出/重叠实测、`/review` 变式题与练习页 `问 AI` 实测），新增抓出 5 项源码审计易低估的实机严重 Bug（见 §5） | 隔离环境 `http://127.0.0.1:8765` 105 步实机记录、`getComputedStyle` 量化数据与截图 |
| **后端全仓源码审计** | 已完成 6 大核心域（出题流与批改、概念提取与图谱、资料整理/解析器/FTS5/RRF/分块、学习引擎/SM-2/计划/记忆、AgentLoop/多模态/用量、桌面生命周期/SQLite 并发/备份恢复） | 逐行核对 `quiz/`、`graph/`、`wiki/`、`rag/`、`learning/`、`service/`、`core/`、`providers/`、`web/backend/` |
| **前端全仓源码审计** | 已完成 6 大模块（资料库/阅读器/整理、全局布局/抽屉/深色主题/KaTeX/无障碍、对话流与引用/@与/命令、练习/题库/复习、知识地图/笔记、设置全页与残余页面） | 逐行核对 `web/frontend/src/**` 并实测验证 `remark-math@6` + `katex@0.19.1` 行为 |
| **GitHub 开源产品横向调研** | 已调研 NotebookLM / Open Notebook、SurfSense、Kotaemon、RAGFlow (DeepDOC)、MinerU / Docling、Anki + FSRS (`open-spaced-repetition`)、RemNote、MarginNote、Readwise Reader、Heptabase、Cherry Studio、AnythingLLM、Khoj / SiYuan / Zotero 7 | 公开仓库架构与交互范式对比 |

---

## 一、P0 级硬伤与数据/红线级缺陷（12 项，强烈建议优先修）

> 本节列出**会直接阻断核心学习流、破坏数据一致性、造成隐藏误判或严重遮挡交互**的前后端根因问题。

### P0-1：`逐题生成` 全链路 4 层叠加 Bug（卡死 + 跨库越权）

- **实机现象**：在 `/practice` 开启「逐题生成」后，`/api/quiz/pipeline/stream` 返回 HTTP 200，界面却永久卡死在 `已就绪 0 道，正在开始练习…`；关闭逐题生成走批量接口则 13s 正常出题。
- **前后端 4 层根因**：
  1. **后端压根没传 `llm`**：`web/backend/routers/quiz.py:79-88` 调用 `run_question_pipeline(..., config=config)` 漏传 `llm=`；`quiz/pipeline.py:142-155` 从未用 `config` 构造 LLM，导致 `quiz/pipeline.py:199, 208-219` 中 `generator = None`，每道题都发 `quiz_question_failed`，末尾却仍发 `pipeline_done` 且返回 `{"ok": True, "question_ids": []}`（`lines 242-249`）。
  2. **前端流式请求漏带资料库隔离头（触碰红线）**：`web/frontend/src/lib/api/transport.ts:179-188` 的 `streamQuestionPipeline` 使用裸 `fetch`，漏了 `X-Bobodan-Library-ID: getActiveLibraryId()`（`http.ts:23-25` 和 `streamChat` 都有），非默认资料库会直接查错库。
  3. **SSE 帧解析缺陷**：`transport.ts:207-225` 仅按 `"\n\n"` 切分（不兼容 CRLF），且流结束（`done`）时直接 `break` 丢弃缓冲区最后一帧；后端 `routers/quiz.py:103, 111` 缺少 `Cache-Control: no-cache` / `X-Accel-Buffering: no` 与心跳超时，客户端断开后无法在 1 秒内触发 `token.cancel()`。
  4. **前端状态机吞掉失败**：`hooks/useQuestionPipeline.ts:32-71` 未处理 `quiz_question_failed`，收到 0 题 `pipeline_done` 仍置 `status = "done"`；`PracticePage.tsx:226` 见 0 题拒绝开练，落入 `lines 438-443` 兜底分支永久显示 `已就绪 0 道，正在开始练习…`。
  5. **附加效率缺陷**：`quiz/pipeline.py:159-170` 阶段 1 检索出的 `chunks` 在阶段 3（`lines 211-213`）被彻底丢弃，重新跑 5 次独立 RAG，且 `_explore` 未接入 `QuestionGenerator._fallback_documents` 也没有注入 `personalization_context`。
- **修复方案**：
  - `quiz/pipeline.py` 自动从 `config` 初始化 `RuntimeService.create_provider(config)`；若最终 `not question_ids`，必须发射 `pipeline_failed`（`ok: False`）；将阶段 1 `chunks` 作为种子/兜底传入阶段 3 并支持 `_fallback_documents` 与 `personalization`。
  - `routers/quiz.py` 补齐 SSE 防缓冲响应头与 `events.get(timeout=1.0)` 保活心跳。
  - `transport.ts` 补齐 `X-Bobodan-Library-ID` 头与 CRLF/EOF 安全解析；`useQuestionPipeline.ts` 与 `PracticePage.tsx` 显式展示失败态与可重试按钮，并给逐题预览卡片补上 `<MathText>`（`PracticePage.tsx:459, 462`）。

---

### P0-2：非视觉模型贴图无预警 + 报错被吞 + 会话永久污染

- **现状隐患**：在 `/chat` 选择 `deepseek-chat` 等纯文本模型时粘贴图片，前端**无任何提示**；一旦发送，不只当轮失败，还**把整段会话永久污染坏掉**。
- **前后端根因**：
  1. **前端缺少视觉能力元数据**：`types.ts:343-361` 与后端 `web/backend/routers/settings.py:145`（`AgentService.list_providers`）只暴露 `supports_embedding`，没有 `supports_vision` / `capabilities.vision`，导致 `ChatPage.tsx:471-505, 714-741` 无法提前提醒。
  2. **后端吞掉可读错误**：`providers/openai_compat.py:101-118` 明明把上游 400 精准翻译为 `ProviderError("当前模型（deepseek-chat）不支持图片输入，请切换支持视觉（多模态）的模型后再试。")`，但 `web/backend/routers/chat.py:1999-2020` 的 `except Exception` 把它覆盖成了笼统的 `"The AI run failed. Please try again."`。
  3. **严重会话污染**：`core/agent_loop.py:338-343` 在调用 LLM 之前就把带 `attachments`（`type="image"`）的 `user` 消息写入 `session.messages`，`chat.py:2008, 2027` 的 `finally` 照常持久化；之后用户在同一会话里哪怕只发纯文本，历史消息仍携带 `image_url`（`openai_compat.py:129-131`），导致**这个会话往后每一轮都 100% 报 HTTP 400**。
- **修复方案**：
  - 后端 `providers/catalog.py` 与 `list_providers` 补全 `supports_vision` 字段；`chat.py:1688` 在写入 `session.messages` 前做预检，若模型不支持视觉直接返回 HTTP 422 `vision_not_supported`；透传 `ProviderError` 4xx 可读文案；发送历史消息给非视觉模型时自动剔除历史 `image_url`（退化为占位文本说明），杜绝会话污染。
  - 前端 `ChatPage.tsx` 在附件区检测到图片 + 当前模型 `supports_vision === false` 时，在输入框上方显示琥珀色轻提示条，支持一键切换已配置的视觉模型。

---

### P0-3：整库备份异地恢复后，语义检索静默永久失效 + Windows 恢复锁冲突

- **根因（高危数据完整性缺陷）**：
  1. **向量索引假阳性死锁**：`service/backup_service.py:63, 85` 打包备份时特意排除了可重建的 `qdrant/` 目录，但**保留了 `embedding_signature.json` 且保留了 `knowledge.db` 中每条文档的 `vector_status='indexed'`**（`_rebase_knowledge_db_paths` `lines 152-211` 未重置）。干净目录恢复后，Qdrant 集合是空的，`rag_search` 看到签名合法直接查空集合（0 向量命中），同时 `backfill_vectors`（`rag/sqlite_store.py:551` 查 `WHERE vector_status != 'indexed'`）看到 **0 份待补跑文档**——语义检索彻底静默报废。
  2. **跨路径恢复破坏同步对账**：`backup_service.py:55` 原样打包含旧机器绝对路径的 `source_roots.json`，异地恢复后 `KBService._missing_declared_roots()`（`service/kb_service.py:190-208`）把 `scan_incomplete` 永久标 `True`，同步删除对账失效；且 `_rebase_knowledge_db_paths` 只改了 `documents.path`，漏改了 `directory_entries.path`（`rag/sqlite_store.py:966`）。
  3. **事件循环阻塞、OOM 与 Windows 句柄竞态**：`web/backend/routers/backup.py:48-62, 118, 149` 无上传大小上限、在 `async def` 中同步执行 ZIP/SHA-256/SQLite；`backup_service.py:602, 711` 用 `zf.read()` 整块读入内存；`restore_global=True`（`lines 752-772`）在清理缓存和暂停后台任务前就覆盖 `personal-knowledge.db` / `usage.db`，Windows 易触发 `WinError 32`；前端 `BackupRestorePanel.tsx:242-249` 未清空 `input.value` 导致同名重试不触发、恢复后未自动刷新 `AppShell` 资料库列表（`line 157`）。
- **修复方案**：
  - 恢复时自动重置 `UPDATE documents SET vector_status='pending', vector_indexed_hash=NULL, vector_error=NULL`、清除 `embedding_signature.json`、同步重写 `directory_entries.path` 与剔除失效外部 `source_roots.json` 绝对路径。
  - 路由改为 `run_in_threadpool` + 流式解压（`shutil.copyfileobj`）+ 上传/解压总字节上限；恢复前先暂停 `MemoryConsolidationService` 并调用 `close_all_connections()`（含 `KBSQLiteStore`）。

---

### P0-4：资料库整理「前后端两头断链」，`raw/inbox/` 文件完全不可整理

- **实机现象**：Web 上传进来的 `raw/inbox/未整理_线性代数_特征值速记.md` 和扫描讲义完全没出现在整理建议里；点一次「看看有什么可以整理的」后，只给一条“把根目录散文件塞进「未归类」”，且 **`让 AI 归类` 按钮永久消失再也点不到**；OCR 完左侧目录树灰点不自动变绿。
- **前后端根因**：
  1. **后端硬排除 `raw/inbox/`**：所有 Web 上传文件都保存在 `{workspace}/raw/inbox/`（`service/kb_service.py:75-78, 349`），但 `service/library_files.py:348-372`（`_loose_root_materials`）**只扫顶层根目录**还把 `raw` 当成普通目标目录；且 `_apply_organization`（`lines 565-568`）写死 `if "/" in relative: continue`，从底层禁止移动 `raw/inbox/` 里的任何文件。
  2. **AI 归类上下文太贫瘠**：`service/library_files.py:387-452` 只把裸文件名列表和已有目录名（甚至含 `raw`）发给 LLM，不传 `knowledge.db` 中已提取的文档标题和摘要，遇到 `lecture03.pdf` / `第4章.pptx` 只能盲猜。
  3. **前端状态机吞掉 AI 按钮**：`web/frontend/src/pages/library/LibraryTreePanel.tsx:145-153` 只在 `organizeProposals === null` 时渲染 `看看有什么可以整理的` 与 `让 AI 归类`；点击一次后状态变成数组（`[]` 或 `[...]`）且永远回不到 `null`（`libraryActions.ts:292-305, 328`）。
  4. **OCR 后状态不回写资料库**：`DocumentReader.tsx:687-713` 仅更新组件局部 `ocrDocOverride`，没有 `onDocumentUpdated` 回调通知 `LibraryPage` 刷新 `tree` 和 `documents`，所以左侧树保持灰点，切走标签再切回甚至退回「未提取」状态。
- **修复方案**：
  - 后端 `_loose_root_materials` 同时纳入根目录与 `raw/inbox/`，排除 `raw` 作为目标文件夹，允许 `_apply_organization` 移动 `raw/inbox/<name>`；AI 整理 prompt 注入 `{path, title, summary[:120]}`。
  - 前端将 `规则检查` / `让 AI 归类` / `重新扫描` 做成常驻顶栏动作，不再随状态消失；给 `DocumentReader` 增加 `onDocumentUpdated` 回调联动刷新文件树与文档列表。

---

### P0-5：含图 PPTX / 图文混排 PDF 误判 `complete` 永久隐藏 OCR 入口 + 解析器漏内容

- **背景痛点**：用户明确指出「OCR 主要服务导入的 PDF 或含图 PPT 资料」。但源码审计发现，一份 **20 页全是公式截图、仅每页带一个 4 字标题的 PPTX**，目前会被后端直接判为 **`extraction_status = "complete"`**，导致阅读器**根本不显示 `DeepSeek OCR 识别` 按钮**！
- **根因**：
  1. **PPTX 按 3 页合组计单元且无视图片**：`rag/parsers/pptx_parser.py:116-163` 每 3 页合并为 1 个 `SourceSection`，只要某页有标题就 `has_text=True`；`rag/parsers/report.py:93-97, 125-128` 按合组后的 section 计数，只要非空就判 `complete`，**完全忽略 `slides_without_text > 0` 和 `reported_images > 0`**。
  2. **死代码告警 Bug**：`rag/parsers/report.py:116` 的 `if image_count and not chars: warnings.append("images_not_recognized")` 检查的是默认恒为 `0` 的形参 `image_count`，而非实际统计出的 `reported_images`（`line 99`），且要求 `chars == 0`。
  3. **PDF / PPTX / DOCX / Markdown 解析缺口**：
     - `rag/parsers/pdf_parser.py:48-72` 只判 `extract_text().strip() == ""`，**不统计 `page.images`**——只要扫描件上有页眉/页码，就被判正常而非扫描页。
     - `rag/parsers/pptx_parser.py:30-84` **丢失 PPT 表格**（未读 `shape.has_table`）、**丢失组合图形（GROUP）内文字**，遇到坏文件吞异常返回 `[]` 误报 `empty`。
     - `rag/parsers/docx_parser.py:29-106` 漏读文本框（`w:txbxContent`）、页眉页脚与脚注。
     - `rag/parsers/markdown_parser.py:15, 50-94` 会把围栏代码块（```` ```python ````）里的 `# 注释` 误切成新章节，且**静默丢弃第一个 `#` 标题之前的导言正文**。
- **修复方案**：
  - `report.py` 改按真实页/幻灯片粒度统计，修复 `effective_images = reported_images or image_count`；只要 `slides_without_text > 0`、`scanned_pages > 0` 或满足「低文本高图密度」（如 `effective_images >= 3` 且单页均字数 `< 80`），即降级为 `extraction_status="partial"` 并输出 `images_not_recognized` / `low_text_image_heavy`，让阅读器自动亮出 DeepSeek OCR 入口。
  - 补全 PPTX 表格与递归 GROUP 解析、PDF `page.images` 检测、DOCX 文本框读取、Markdown 跳过代码块且保留首标题前导言。

---

### P0-6：阅读器「原文」视图 `划线` 100% 报错 + 记笔记丢失章节定位

- **实机现象**：用户在最常用的 `原文` 视图划词点 `划线`，无论公式还是普通文本都报错 `这段选区不在任何小节里，暂时无法划线。`，且悬浮操作栏不关闭盖住报错。
- **根因**：
  - `web/frontend/src/components/DocumentReader.tsx:961` 的 `原文` 视图直接渲染单一 `<ReactMarkdown>`，DOM 中没有任何 `[data-chunk-id]` 属性（仅 `按小节` 视图 `line 997` 挂了该属性）。
  - `lib/readerAnchors.ts:55-77` 强制依赖 `element?.closest("[data-chunk-id]")`，找不到就返回 `null` 触发报错（`DocumentReader.tsx:473`）。
  - 连锁影响：已有划线在 `原文` 视图永远画不出 `<mark>`（`DocumentReader.tsx:440-462`）；在 `原文` 视图点 `记笔记` 也会丢失 `chunkId` 和 `heading`（`DocumentReader.tsx:630`）。
- **修复方案**：在 `anchorDraftFromRange` 中当 `closest("[data-chunk-id]")` 为空时，通过 `resolveQuoteOffsets(section.text, quote)` 在 `sections` 中反查命中的 `chunk_id` 与字符偏移（复用给 `saveNoteFromSelection`）；`原文` 视图同样根据 `readerAnchors` 渲染 `<mark>`；点击操作或报错后立即收起悬浮工具条。

---

### P0-7：全局右抽屉、`问 AI` 浮层、通知条大面积遮挡 + `1080×800` 全站横向溢出

- **实机量化数据（Pass 1 + Pass 2 实测证实）**：
  - **练习页 `问 AI` 哪怕在 `1440×900` 宽屏也 100% 盖死「提交答案」**：`.practice-ai-drawer`（`390×682px`）与 `.practice-container` 重叠 **`360.33px × 682px`**，横切题干与全部 4 个选项（重叠 `303.67px`），**100% 遮挡 `提交答案` 按钮（`102.33×40px`）**；按 `Escape` 无法关闭，且发送问题后 `PracticePage.tsx:360` **从未调用 `setAiQuestion("")`** 清空输入框！
  - **`1080×800` 分屏全站横向溢出 `+43.33px`**：`/chat`、`/library`、`/practice/bank` 整页宽度撑到 `1123.33px`（因 `base.css:46-48` 设 `minmax(720px, 1fr)`）；打开 `学习书桌`（`304px`）与聊天输入框重叠 `228.33px`、**100% 遮挡发送按钮**，切去 `/library` 仍卡在屏上不收起；`/library` 开 3 个标签时第 3 个标签及其 `×` 关闭按钮超出右边界 **`+87.33px`** 被裁切。
  - **知识地图 `概念详情` & 通知条**：`1440×900` 下 `.concept-sidebar` 嵌入右侧抽屉无自身关闭按钮，点 `×` 仅退回 `学习书桌` 继续挡住右侧 `16 个待审查概念候选`；通知条不自动消失且压住顶栏右侧图标。
- **根因**：
  1. `hooks/useLayoutTier.ts:18` 设 `rightAutoCollapsed: width < 1288`，主流 `1280px` 笔记本全部落入 `.right-collapsed` 悬浮覆盖；`AppShell.tsx:307-310` 切路由未重置 `rightPreview`/`leftPreview`，且缺桌面点击外部与 `Esc` 关闭；`base.css:46-48` `minmax(720px, 1fr)` 导致 `1080px` 必溢。
  2. `base.css:841` 的 `.practice-ai-drawer` 使用 `position: fixed; right: 0; width: 390px` 盖住居中作答区，`PracticePage.tsx:360, 585` 缺 `Escape` 关闭和发送后清空输入。
  3. `stores/noticeStore.ts:32-46` 对 `info`/`success` 通知无自动关闭；`base.css:634` 的 `top: 18px; right: 18px` 正好压在 `68px` 顶栏右侧按钮上。
- **修复方案**：
  - `base.css:46-48` 取消硬编码 `720px` 最小列宽（改 `minmax(0, 1fr)`）；`AppShell` 路由切换重置 `rightPreview`/`leftPreview` 并补 `Esc`/点击外部关闭；知识地图与练习页 `问 AI` 在桌面端改为 **Flex/Grid 推挤分栏**，补 `Esc` 关闭与发送后 `setAiQuestion("")`。
  - `noticeStore` 为 `info`/`success` 增加 5 秒自动消失（hover 暂停），桌面位置下移到 `top: 76px; right: 18px`。

---

### P0-8：选择题 `A A.` 重复前缀背后暗藏「高危批改误判雷区」

- **实机现象**：单选选项渲染为 `A A. ...`、`B B. ...`。
- **前后端耦合根因（切忌只改前端！）**：
  - `quiz/generator.py:59, 194` 让 LLM 输出并保留 `"A. 分治法"` 格式。
  - `PracticePage.tsx:557-561, 573` 渲染圆形字母标 `<span>{choice.marker}</span>` 旁再拼 `option` 原文，且把 `value` 设为整段 `option` 文本。
  - **致命隐雷**：`quiz/evaluator.py:100-107`（`_evaluate_choice`）判分时遍历提交字符串：`for ch in normalized: if ch in "ABCD": normalized = ch; break`。如果将来去掉选项前的 `"A. "` 而继续提交选项全文，选 A 项 `"Dijkstra 算法"` 会提取出首字母 **`D`** 并错判为选了 D！
  - 此外，三套出题 Prompt（`quiz/generator.py:17-110`）均未指示用 `$...$` 输出数学公式，导致理科题吐出纯字符 `ln(1+x)=x/(1+ξ)` 没能享受 KaTeX 渲染；简答题批改在 `service/quiz_service.py:333-337` 遇 LLM 异常静默退回朴素子串匹配，且 `quiz/evaluator.py:139-142` 中 `actual in expected` 会让只答一个 `"的"` 字也得 `partial`。
- **修复方案**：
  - 前端提交 `value: choice.marker`（`"A"`–`"H"`）并在展示层剥离前导 `^[A-Ha-h][.．、)）]\s*`；后端 `_evaluate_choice` 改为严格首锚定正则 `^\s*(?:选\s*)?([A-H])(?:\s*[.、,，)）:：]|\s*$)`。
  - 给 `quiz/generator.py` 三套 Prompt 统一加上 `$...$` / `$$...$$` LaTeX 规范（含 JSON 双反斜杠要求）；修复简答题批改的静默降级和单字子串白给分。

---

### P0-9：单文档检索「后过滤召回悬崖」+ 切分器劈断公式 + RAG 设置改完不生效

- **后端深层根因**：
  1. **召回悬崖**：`rag/hybrid.py:154-206` 先全局查 Qdrant `top_k=30`，再在 Python 里用最多 30 次 N+1 `sqlite.get_document()` 过滤 `course`；`service/kb_service.py:1097, 1119` 限定 `document_ids` 时先全局取 `top_k=20` 再在 Python 里筛——资料库一上规模，针对某篇讲义提问会直接 **0 命中**。
  2. **公式与证明被拦腰劈断**：`rag/chunker_v2.py:138, 185-204, 263` 按空行/标点/定长切分且直接 `buffer[-350:]` 截取 overlap，完全不保护 `$$...$$`、`\begin{proof}...\end{proof}`、代码块与 Markdown 表格；更严重的是 `_merge_short_chunks`（`lines 246-249`）合并短块后**不重算 `chunk["id"]`**，导致移动/重命名文档时 `chunk_id` 与新哈希失配。
  3. **RAG 配置改完不生效**：`tools/rag_search.py:8-22` 的模块级 `_config_cache` 从未被 `settings.py:243, 499` 的 `reset_dependency_caches()` 清掉，用户在设置里换了 Embedding 模型后对话检索仍用旧配置，直到重启进程。
- **修复方案**：把 `document_ids` / `course` 过滤下推到 SQLite FTS5 `WHERE` 和 Qdrant `Filter(must=[MatchAny(...)])`；`chunker_v2.py` 将块级公式/代码块/表格视为不可拆分的原子块、overlap 对齐行/句边界、合并短块后重算 `_make_chunk_id`；去掉 `tools/rag_search.py` 的私有永久缓存。

---

### P0-10：漏网 KaTeX、`\tag{*}` 报红、双折叠条卡死与知识地图数字 `0` / `19 vs 8`

- **实机现象**：
  - 4 处页面仍泄漏原始 `$...$`：资料库阅读区顶部的文档摘要卡、`/notes` 笔记列表卡、知识地图候选/概念侧栏/原文摘录、复习页错题题干。
  - 模型输出单行 `$$\ln(1+x)=\frac{x}{1+\xi}.\tag{*}$$` 在 KaTeX 中报红。
  - 对话流式结束后，下方仍挂一条卡在 `正在处理 · 共 6 个步骤` 的折叠条。
  - 知识地图工具栏写 `19 个待审查概念候选`，弹窗里只显示 `8` 且审完 8 个直接弹窗提示「审查完成」自动关闭；来源行末尾多出一个孤立数字 **`0`**（如 `...不等式证明0`）。
- **根因**：
  1. **单行 `$$...$$` 判成行内模式**：实测 `remark-math@6.0.0` 把单行 `$$...$$` 解析为 `inlineMath`（`displayMode: false`），导致 `\tag{*}` 触发 `ParseError`；`markdownMath.ts:32` 提前早退未把单行 `$$...$$` 升格为多行块级 `\n$$\n...\n$$\n`。
  2. **双过程条 + 丢失 `tool_call_id`**：`ChatMessage.tsx:135-136` 同时渲染 `<RunSummary>` 和 `<ProcessFoldBlock>`；后端 `web/backend/events.py:75-89` 把 `TOOL_START` 和 `TOOL_END` 当两条独立状态发且丢了 `tool_call_id`（`settlement_started` 更没有结束事件）；前端 `chatFold.ts:130-145` 只追加不原位更新，且 `processFold.ts:24-25` 用 `list[0].message`（即首帧 `"正在处理"`）做折叠标题！另 `chatActions.ts:245-247` 结算后延迟 600ms 才清 `status` 会多闪一次气泡。
  3. **数字 `0` 脏字符**：`graph/concept_store.py:76, 527-532` 直接返回 SQLite 整数 `"location_stale": 0`，前端 `ConceptSidebar.tsx:356` 写 `{ev.location_stale && <span>⚠</span>}`，JSX 把 `0` 原样渲染成字符 `0`。
  4. **候选数 `19 vs 8`**：`CandidateReviewPanel.tsx:35, 87, 120` 写死 `const BATCH = 8` 强切前 8 条并丢弃 `r.count`，标题显示 `candidates.length`（`8`），且审完 8 条 `lines 158-162` 直接 700ms 后自动关闭弹窗，用户以为 19 条全审完了。
- **修复方案**：
  - 全部漏网位置接入 `<MathText>`（`LibraryReadingArea.tsx:259`、`DocumentReader.tsx:1006, 1036, 1065`、`ReaderAnchorsPanel.tsx:83`、`NotesPage.tsx:324, 327`、`KnowledgeMapPage.tsx:518, 522, 597, 608`、`CandidateReviewPanel.tsx:426-455`、`ConceptSidebar.tsx:268-423`、`ReviewPage.tsx:143-144`、`RagSearchTestCard.tsx:155`、`MemoryManagerPanel.tsx:245` 及 `/review` 展开的 `复习排序依据` 个人知识摘要）。
  - `markdownMath.ts` 将非代码块内的独立单行 `$$...$$` 升格为多行块级，且设置 `errorColor: "var(--danger)"`。
  - `events.py` 带上 `tool_call_id`、前端 `chatFold.ts` 原位流转状态、`ChatMessage.tsx` 与 `<RunSummary>` 合二为一、结束后清理残留 `running` 步骤。
  - 后端把 `location_stale` 转 `bool` + 前端改 `Boolean(ev.location_stale)`；`GET /api/graph/candidates` 支持分页并展示 `8 / 19`、批末自动拉下一批。

---

### P0-11（Pass 2 实机新抓）：深色模式聊天输入框文字对比度仅 **1.12:1**（几乎隐形）

- **实机量化证据**：切至深色模式（`html[data-theme="dark"]`）后，聊天正文与 KaTeX 对比度达 `13.97:1` 极清晰，但用户每天打字的 `.composer` 仍是浅奶白底 `#faf8f2fa` 配浅米白字 `--ink`（`#ece7dd`），实测对比度仅 **`1.12:1`**（肉眼几乎看不见自己打了什么字！）；同时 `.bobodan-process` 仅 **`1.08:1 / 1.03:1`**、`.run-summary` 仅 **`1.54:1 / 2.53:1`**、知识地图 `.km-candidate-alert` / `.btn-sm` 仅 **`1.83:1`**、阅读器引文高亮 `.reader-prose section.highlighted` 仅 **`2.73:1`（标题）/ `4.05:1`（正文）**。
- **根因**：`web/frontend/src/styles/base.css:338` 硬编码 `.composer { background: rgba(250, 248, 242, 0.98); }`（仅在 `line 927` 的媒体查询中改过，未在 `[data-theme="dark"]` 中覆盖）；`base.css:183, 212, 825` 与 `knowledge-map.css:131, 451` 同样硬编码浅色 rgba/白色字。
- **修复方案**：将 `.composer`、`.bobodan-process`、`.run-summary`、`.user-message`、`.reader-prose section.highlighted`、`.mobile-nav` 全部切换为语义 CSS token（`var(--paper-soft)` / `var(--clay-wash)` / `var(--blue-wash)`），并把深色模式下以 `var(--blue)` / `var(--clay)` 为底的按钮文字统一改为 `var(--paper-soft)`，补 L2 Playwright `getComputedStyle` 深色对比度回归。

---

### P0-12（Pass 2 实机新抓）：`/review` 错题「生成变式题」兜底跨学科漂移（高数错题竟出成朴素贝叶斯！）

- **实机现象**：在 `/review` 对错题 **「柯西中值定理」** 点击 `生成变式题`，耗时 **19.75s** 后弹出 `"变式生成失败，已按同一概念重新出题。"`，结果落到 `/practice/3` 竟然出了一道完全无关的 **「朴素贝叶斯拉普拉斯平滑」**（来源 `01_bayes_theorem_notes.md`）！
- **后端根因（与后端源码审计精准印证）**：
  1. `quiz/generator.py:553` 变式生成缺少 JSON 重试（且无 LaTeX 规范），一旦首次解析失败直接触发 `variant_failed`。
  2. `service/quiz_service.py:621-624` 的 `concept_fallback` 通道重新调用出题时，**遗漏传入原错题的 `original.sources` 对应 `document_ids`**，仅靠概念名做全库模糊检索，导致跨文档漂移到了毫不相干的课程资料。
- **修复方案**：在 `quiz/generator.py:553` 增加 1 次 JSON 修复重试并使用 `_is_near_duplicate_stem` 去重；在 `service/quiz_service.py:621-624` 强制把原错题关联的 `document_ids` 透传给 `concept_fallback`（若原文档不存在再按原 `course` 兜底，绝不无提示跨学科出题）。

---

## 二、P1 级全栈工程债、性能瓶颈与体验断层（9 大类）

### 2.1 知识地图提取性能与图谱语义一致性

| 问题 | 精确位置 | 影响 | 建议改法 |
|---|---|---|---|
| **7 片段串行 15–16 次 LLM 耗时 >2 分钟** | `wiki/extractor.py:171-233` | 扫描与局部关系全串行阻塞 | `ThreadPoolExecutor(max_workers=3)` 并发提取 + 合并过短相邻块（上限 ~4000 字） |
| **逐段进度被服务层丢弃** | `service/concept_service.py:881-882`、`graph/concept_store.py:97-110` | UI 干等 `scanning_sections` 无进度条 | 给 `concept_extraction_runs` 加 `section_count`/`completed_sections` 字段并透传前端 |
| **关系类型 Schema 漂移（6 vs 9）** | `graph/concept_store.py:33` vs `wiki/extractor.py:104` | `/api/kb/relationships` 拒收 `影响`/`优化`/`示例` | 收敛为单一常量导入 |
| **已确认概念的入边关系丢失** | `service/concept_service.py:949-990` | 仅挂载 `r["from"] == item["name"]`，跳过已有 A 后 `A → B` 丢失 | 当 `from` 已确认时将关系挂到 `to` 候选或待审关系表 |
| **显式删文档 2 次同步才标 stale** | `service/kb_service.py:813-853`、`obsidian/sync.py:185, 851` | 用户手动归档资料后概念仍显示证据有效 | `delete_document()` 立即删除文档索引行并触发 `mark_document_evidence_stale` |
| **崩溃重启后任务僵死 10 分钟** | `web/backend/app.py:27`、`service/concept_service.py:829` | 启动恢复沿用默认 `timeout_seconds=600` | 启动 `lifespan` 显式传 `timeout_seconds=0` |
| **批量提取弹窗默认复选过期项** | `BatchExtractModal.tsx` | 每次打开都勾上已归档/旧文件 | 仅默认勾选 `extraction_status="complete"` 且未提取过的现存文档 |

### 2.2 SQLite 并发热点与流式 I/O 开销

- **`EventLog` + `RunPump` 高频开关连接**：`core/event_log.py:56-96` 未继承 `SQLiteStoreMixin`，每次 token 写入和 `RunPump.tail()`（`web/backend/run_pump.py:32, 92-113`）每秒 20 次轮询都在重复 `sqlite3.connect` + 5 条 PRAGMA + close，且 `StreamStore._lock` 串行读写、`prune()` 脱离锁保护（`web/backend/sse.py:149-179`）。**改法**：继承 `SQLiteStoreMixin` 并用 `threading.Condition` 取代 50ms DB 轮询。
- **`usage.db` 未开 WAL**：`service/usage_service.py:24` 设 `wal=False`，高并发下读设置页阻塞写入。
- **`InteractionService` 每次调用跑 DDL**：`service/interaction_service.py:139-174` 绕过连接池与 `schema_migrated`，和题库/学习/个人知识抢占同一 `bobodan.db`。
- **缺库级写锁 & 缺停机清理**：`obsidian/sync.py::sync_sources` 无 per-workspace 写锁，导入/移动/向量补跑并发易打架；`KBSQLiteStore` 未注册进 `core/db.py::_LIVE_STORE_CONNS`；`web/backend/app.py:46` 的 `lifespan` 停机后**零清理逻辑**（未关连接、未关 Qdrant 锁、未停后台泵）；`resolve_library` 中间件（`app.py:56-58`）每个请求都从磁盘重读 `libraries.json`；`web/backend/import_runs.py:62-112` 无完成记录淘汰机制。

### 2.3 中文检索与 FTS5 排序质量

- **CJK Bigram 去重抹平词频（TF）**：`rag/sqlite_store.py:779` 对 bigram 用 `dict.fromkeys()` 去重，导致核心术语在文档里出现 10 次和出现 1 次的 BM25 词频权重相同。
- **单字核心概念失明**：`_CJK_RUN_RE`（`line 763`）要求长度 ≥2，搜「熵」「图」「树」「栈」「群」「环」生成 0 个 bigram，无法在无空格中文里命中「信息熵」「有向图」。
- **目录索引缺 `search_text`**：`directory_entries_fts`（`lines 972-976`）无 bigram 列，被迫退回 `LIKE '%query%'`；`_build_fts_query` 未过滤高频停用双字词（如 `的是`/`可以`/`什么`）。
- **重复调 Embedding**：`rag/orchestrator.py:104-108, 145` 在 `auto` 回退 `directory_grep` 时重复执行两次 `self.hybrid.search`；`rag/retriever.py:137-149, 238` 用全局锁串行读查询且每次读都同步写盘记日志。

### 2.4 用量统计与 KV 缓存命中率可观测性

- **统计口径缺口**：目前只有 Chat 与 Wiki 写入 `usage.db`，**出题、批改、概念提取、记忆整理全部漏记**，用户无法知道真实 API 账单花在哪。
- **字段与时间窗 Bug**：`web/backend/routers/chat.py:1912-1919` 漏传 `duration_ms`；`service/usage_service.py:78, 109, 123` 写入带 `T` 的 ISO 时间却和 SQLite 空格分隔的 `datetime('now', ...)` 字符串比较，导致边界日偏移最多 24 小时。
- **前端展示不直观**：`ModelsSection.tsx:102-114` 藏在 `AI 与模型` 最底部，6 格塞进 4 列网格导致 `4+2` 边框错位；只给原始 `cache_read_tokens` / `cache_miss_tokens` 却**不算缓存命中率 %**，也不展示单轮耗时/命中率。

### 2.5 深色模式（`[data-theme="dark"]`）与 KaTeX 排版缺陷

- **7 处硬编码浅色/暗字导致深色对比度崩坏**（WCAG AA 要求 ≥4.5:1，以下实测仅 **1.5:1 ~ 2.7:1**）：
  - `base.css:172` `.user-message`（刺眼浅灰底配 `#26364c`）、`base.css:183` `.bobodan-process`（1.5:1）、`base.css:212` `.run-summary`（2.0:1）、`base.css:883` `.mobile-nav`；
  - `knowledge-map.css:131-132, 247, 451, 458` & `base.css:712`（浅蓝 `var(--blue)` 配纯白字 1.82:1，应改用 `var(--paper-soft)`）；
  - `base.css:481` `.memory-tabs button span`（浅陶土配纯白 2.09:1）；
  - `knowledge-map.css:56`、`.danger-text-button`（`base.css:714`）、`.wiki-run-estimate > p`（`base.css:706`）硬编码暗红/暗棕字（2.4–2.7:1）。
- **KaTeX CSS 异步加载覆盖字号**：`main.tsx:19` 动态导入 `katex/dist/katex.min.css` 晚于 `styles.css`，使 KaTeX 默认 `1.21em` 覆盖 `base.css:643` 的 `1.04em`。
- **窄侧栏文件名截断与多标签栏溢出**：`features.css:146` 给 `inline-flex` 设 `text-overflow: ellipsis`（CSS 规范不生效，硬裁无省略号）；`features.css:170-175` 与 `281-283` 存在**冲突的双重 `.reader-tab` 规则**，长标题直接把关闭按钮 `×` 挤出可视区；`LibraryReadingArea.tsx:183` 缺横向滚轮支持；`features.css:149` 隐藏了 `.library-tree-pending` 未提取角标。

### 2.6 学习闭环断点：笔记、题库、复习、学习计划与记忆

- **个人笔记 (`/notes`)**：
  - 列表卡片只吐原始 Markdown/LaTeX，不可点击阅读，想看渲染效果必须先找 hover 才出现的铅笔图标点编辑再切预览；
  - 编辑器只有纯写/纯预览切换，缺少左右分栏实时公式预览（但 `ShortcutsDialog.tsx:35` 却宣传了 `Ctrl+\`）；
  - 点击关联资料跳转调用 `window.location.assign(...)`（`NotesPage.tsx:331`），触发**整页刷新**且直接丢弃已保存的 `ref.chunk_id`！
- **练习 & 题库 (`/practice`, `/practice/bank`)**：
  - 后端明明已支持 `count: 1..15` 与 `document_ids`，前端却写死 `生成 5 题`（`PracticePage.tsx:291, 473`、`practice.ts:57, 75`），且 `practiceScope.ts:45` 丢弃根目录单文件（导致实测出「微分中值定理」时混入贝叶斯题）；
  - 题库单选卡片不展示 `item.options`，展开「参考答案：B」根本不知道 B 是什么；`practiceSelection()`（`QuestionBankPage.tsx:370-378`）在练习集内筛选开练时漏传 `setId`；无批量勾选题、无删题操作；
  - 复习页 `ReviewPage.tsx:112` 未处理 `web_consent_required`，且缺少「一键开始今日全部到期复习」和分类筛选。
- **6 个学习计划 API 前端零调用**：`web/backend/routers/learning.py:46-52, 113-139` 实现了完整的学习计划与今日任务接口，但 `web/frontend/src/` 里**一处调用都没有**；且 `PlanWorkflowTracker._is_topic_mastered`（`learning/workflow.py:94-100`）用严格字符串匹配，概念 wording 差两字就无法自动勾完成。
- **记忆整理与个人知识边界混乱**：`service/memory_consolidation.py:152-167` 存了 `cursor` 却从未切片增量读取、忽略用户默认 Provider、单条出错 `break` 阻塞整条队列；`POST/PATCH /api/memory/knowledge`（`routers/memory.py:84-96`）漏掉写权限检查；阅读器划线 `document_anchors` 与 `personal_knowledge` 割裂，学生很难理解「个人知识」和「笔记」的区别。

### 2.7 设置页、死代码与微交互瑕疵

- **静默丢数据**：`SettingsDialog.tsx:199-200, 352-364` 只对 RAG 和 Providers 做了未保存拦截，修改 `MeSection` / `AssistantSection` 切 tab 或按 `Esc` 直接静默丢失。
- **自定义 Provider 重复出现两次**：`ProvidersPane.tsx:63-66, 279-281` 未把 `custom` 从 `configured`/`unconfigured` 中互斥排除。
- **按键 API 风暴**：`ModelsSection.tsx:95-99` 的 Wiki 预算输入框每次按键都发 `PATCH`，易触发 `preferences.revision` 竞态冲突。
- **设置搜索索引过期 + 空 tab**：`settingsSearchIndex.ts` 搜不到「主题 / 深色 / 暗色」，仍留着旧词「Web 安全 Skills」「实验开关」导致高亮定位失败；`ExperimentsSection.tsx` 是空壳占位页。
- **~400 行不可达 Wiki UI**：`LibraryPage.tsx:125, 129` 的 `maintenanceOpen` / `wikiPlanOpen` 永不为 `true`（`LibraryHeader.tsx:324-400` 从不可见），而聊天 `/wiki` 命令文案仍宣称打开 Wiki 维护工具。
- **快捷键弹窗错位**：`ShortcutsDialog.tsx:47` 关闭按钮误用 `<Keyboard>` 图标而非 `<X>`，漏列知识地图审核快捷键（`Enter/L/X/Space`）。

### 2.8 对话体验与引文跳转细节

- **对话划词栏缺「记到笔记」与「复制」**：`ChatTranscript.tsx:83-133` 把同一个写笔记动作叫成「存为知识」，还不给跳往 `/notes` 或追加到已有笔记的入口。
- **引文跳读 `Esc` 误退 & 静默落空**：`ReaderPage.tsx:118` 与 `DocumentReader.tsx:345, 399` 抢全局 `keydown`，按 `Esc` 关目录栏直接把用户踢回 `/chat`；chunk 失配时仍谎报「已定位到引用段落」（`DocumentReader.tsx:186, 914`）；KaTeX 异步渲染前提前 `scrollIntoView` 易发生滚偏。
- **`@mention` 与 `/` 粗糙点**：`@` 只能在输入框最末尾触发（`lib/mention.ts:5`），切到空的 `会话` tab 后菜单直接消失无法切回 `资料`；上下键选择不自动滚动列表；`/kb search` 不带尾空格会透传给模型。

### 2.9 Windows 桌面打包（`W5-RC-01`）前置阻塞清单

- `cli/web_serve.py:50-70`：`find_free_port()` 关闭探测 socket 再交给 `uvicorn` 存在 TOCTOU 抢端口风险。
- `cli/web_serve.py:107-115`：`_open_browser_later` 固定 `sleep(1.2s)`，多资料库启动慢时直接打开白页报错，应改为轮询 `/api/health`。
- `cli/web_serve.py:84`：`FileHandler` 无日志轮转，`%LOCALAPPDATA%\Bobodan\logs\web.log` 会无限膨胀，应换 `RotatingFileHandler`。
- `web/backend/static.py:17`：硬编码相对 `FRONTEND_DIST`，未适配 `sys._MEIPASS` 或 sidecar 环境变量。
- `LibrarySetupDialog.tsx:46-57`：手动清空目录路径时 `useEffect` 立刻覆写回默认路径，且缺 Windows 原生文件夹选择对话框。

---

## 三、GitHub 开源学习助手与顶尖 PKM 产品横向对标（借鉴与克制）

> 遵守 [`../ROADMAP.md`](../ROADMAP.md) 纪律：**参考项目只提供机制同构，不盲目堆功能**；所有建议均紧扣 Bobodan「本地优先、Chat-first、原文为真、Windows 轻量桌面」定位。

### 3.1 主流标杆产品能力与交互范式速览

| 标杆产品 / 开源项目 | 定位与强项 | 最值得 Bobodan 学习的机制 | Bobodan 应坚决克制（不抄） |
|---|---|---|---|
| **Google NotebookLM / Open Notebook**（MIT） | 资料驱动的研究学习工作台 | ① 点击引用 `[1]` **原位分栏高亮跳读**，不打断当前对话；② 资料勾选器决定当轮范围；③ 面向当前资料一键产学习指南/闪卡 | 多人播客 TTS 音频生成、云端锁定、SurrealDB 重型部署 |
| **Kotaemon**（Apache-2.0） | 开源可验证 RAG 阅读与问答标杆 | **Chat + 原文双栏联动**：点引用标直接在右侧定位到目标页/段落并高亮，验证完零跳转继续追问 | Gradio 界面栈、GraphRAG/LightRAG 多引擎矩阵 |
| **RAGFlow (DeepDOC) / MinerU / Docling** | 高精度学术文档解析流水线 | **版面/公式/表格原子化分块**思路 + 识别图文混排页、保留页码与公式结构给下游 RAG | 打包几 GB 本地 GPU 版面检测/OCR 模型（Bobodan 坚持轻量 + DeepSeek API OCR 显式确认） |
| **Anki + FSRS (`open-spaced-repetition`)** | 现代间隔重复算法黄金标准 | **FSRS-5 DSR 模型**（Difficulty/Stability/Retrievability），纯 Python ~80 行零依赖：告别 SM-2 "ease hell"、过期记忆真实衰减、同 90% 留存率下**复习量降 20–30%** | 复杂社区插件生态与极客化丑陋表单 |
| **RemNote / MarginNote** | 面向重度学生的读-记-练一体工具 | ① **划词阐释卡**：划线时鼓励写一句自己的话（主动回忆而非被动复制），且每条卡片永久带「回跳原文锚点」；② 摘录/错题直连概念与复习队列 | 无限嵌套大纲编辑器、重型 PDF 手写涂鸦画布 |
| **Readwise Reader** | 高频资料收集与分拣流 | **Inbox 收件箱工作台**：新导入/未分类资料置顶汇总，快捷键批量分类/打标/归档，消除“下载完课件就吃灰” | RSS/Newsletter 订阅器与云端同步服务 |
| **Heptabase / SiYuan (思源笔记)** | 深度思考与双向块级知识网络 | **块级双向反链**：在阅读器里一眼看到「哪些笔记、错题、概念引用了这份资料」，写笔记支持左右分栏实时公式预览 | 无限白板画布引擎、云端多人协作 |
| **Cherry Studio / AnythingLLM** | 开源桌面 AI 知识库工作站 | ① **模型能力徽章**（视觉/推理/向量）前置驱动输入护栏，不让用户踩 400 坑；② 清晰的本地用量/缓存/模型切换面板；③ 低相关性检索诚实预警 | 50+ Provider 杂烩、生图/MCP 商店堆砌导致侧栏过载 |
| **SurfSense / Khoj** | 本地 Agent 与第二大脑 | 混合检索 + RRF 透明披露、把“个人笔记/记忆”与“原始外部资料”在界面上用清晰心智区分 | 27+ 企业 SaaS 连接器、Docker Compose、定时新闻抓取 |

### 3.2 最适合 Bobodan 吸收的 8 项高 ROI 借鉴设计

1. **「引用分栏直跳」取代「整页切走」（借鉴 Kotaemon / NotebookLM）**
   - 在 `/chat` 点击 `[1]` / `[2]` 时，在右侧分栏抽屉直接滑出 `DocumentReader` 并高亮定位到对应 chunk（保留「全屏打开」按钮）；学生核对推导来源时不用丢掉对话上下文和滚动位置。
2. **「划词阐释 + 追加入课程主笔记」（借鉴 RemNote / MarginNote）**
   - 阅读器（含 `原文` 视图）与对话的划词栏统一提供 `记到笔记`：弹出轻量卡片，允许写 1 句自己的理解、选「新建笔记」或「追加到《高数中值定理笔记》」，自动保留 KaTeX 公式与 `[Sxxxxxx]`/chunk 回跳锚点。
3. **「Inbox 资料收件箱分拣台」（借鉴 Readwise Reader）**
   - 把 `raw/inbox/` 提升为资料库顶部醒目卡片（「收件箱：3 份待整理」），一键触发基于「文件名 + 标题 + 摘要 + 现有学科目录」的 AI 批量归类建议，保留现有的**确认前预览 + 执行后一键撤销**安全护栏，同时对收件箱内未提取/低文本高图扫描件提供「一次确认、排队批量 DeepSeek OCR」。
4. **「原子化数学分块 + 图文混排自动识别」（借鉴 MinerU / RAGFlow 轻量思想）**
   - 不引入重型本地视觉模型，仅在纯 Python 层的 `chunker_v2.py` 和 `parsers/report.py` 下功夫：公式块/证明/代码/表格不被劈断；PPTX 表格与低文本高图幻灯片自动标 `partial` 并推荐 DeepSeek OCR。
5. **「FSRS-5 记忆衰减与调度升级」（借鉴 `open-spaced-repetition` / Anki / RemNote）**
   - Bobodan 的 `learning/contract.py` 已经把「事实（`mastery_attempts`）→ 估计（`engine`）→ 调度（`scheduler`）」优雅解耦！可在独立决策确认后，用 ~80 行纯 Python FSRS-5 替代现有 SM-2：解决两次答错陷入 ease hell、解决 6 个月未复习依然显示 `100% 已掌握` 的认知失真，且与现有三态批改（`incorrect/partial/correct` → `Again/Hard/Good`）天生契合。
6. **「模型能力护栏 + KV 缓存省钱看板」（借鉴 Cherry Studio）**
   - 把 `supports_vision` 接入模型下拉与聊天附件区，纯文本模型贴图当场提示切换视觉模型；在设置页（以及可选的单轮折叠摘要里）展示 **7/30 天 KV 缓存命中率 %**、各环节（对话/出题/概念提取）Token 分布与估算节省费用——这同时也是毕业设计答辩极佳的量化亮点。
7. **「精准出题 + 考前一日复习闭环」（借鉴 NotebookLM Studio + RemNote）**
   - 练习页支持勾选**单篇/多篇具体资料** + 自选题量（`2 / 5 / 10`）+ 强制数学题输出 LaTeX；把当前前端 0 调用的「学习计划」后端接口与 `/review` 合并收敛为一个清爽的「今日复习清单（一键连刷到期错题与变式题）」，消灭多入口割裂。
8. **「资料反链面板」（借鉴 SiYuan / Obsidian）**
   - 在阅读器右侧已有 `relatedNotes` 基础上，整合呈现该资料关联的「已确认概念 + 错题数 + 笔记摘录」，点击直达，且全部经 `<MathText>` 渲染。

### 3.3 面向真实大学生的核心学习流补全：拍题/手写做题分析 + 笔记导入（含手写 OCR 识字识公式）

> 来自真实校园高频学习场景的补充共识：绝大多数学生日常并不是先有整洁 Markdown 才开始学习，而是从**拍题截图、手写解题草稿、拍黑板/GoodNotes 笔记**切入。

1. **场景 A：拍题截图 / 手写做题痕迹 → AI 诊断分析 → 顺手练变式题 → 记错因（主战场：`/chat`）**
   - **视觉模型优先**：拍题和手写解题痕迹常含几何图、函数图像、涂改划痕、箭头指向与草稿排版，**必须优先直通原生多模态视觉模型**，AI 逐行定位“哪一步错、为什么错、漏了什么前提”，而非直接甩答案。
   - **纯文本模型双选兜底**：若当前选中 `deepseek-chat` 等非视觉模型（见 P0-2），贴图时内联琥珀提示条提供二选一：**① 一键切换已配置视觉模型（推荐，保留涂改与图形）**，或 **② 显式确认走 DeepSeek OCR 识公式转文字后发送**（适合纯文字/公式题图）。
   - **解题后一键闭环**：AI 分析完成后，底部快捷动作直接衔接 **「基于这道题生成 2–3 道同类变式题」** 与 **「一键记入错因笔记（保留 KaTeX 公式与推导步骤）」**。
2. **场景 B：`/notes` 笔记导入（外部 `.md`/`.txt` + 手写笔记/板书拍照/GoodNotes PDF 经 OCR 快速入笔记）**
   - **通道 1（零费用秒导）**：支持在 `/notes` 直接导入本地 `.md` / `.txt`（已有 Obsidian/Typora 笔记、复习提纲等），可选批量导入与关联课程/资料。
   - **通道 2（手写/板书 OCR 速录，复用 `rag/ocr_deepseek.py`）**：上传手机拍照手写笔记（`jpg/png/webp`）或 GoodNotes/Notability 导出的扫描 PDF → 弹出暖纸 `.hitl-card` **显式确认**调 DeepSeek `/v1/tools/ocr` 识字与 LaTeX 公式（绝不静默上传）→ **落入“校对草稿态”**（左缩略原图可放大 + 中 Markdown 编辑 + 右实时 KaTeX 预览，附可选「AI 仅修公式语法与排版，不篡改原意」）→ 10 秒改完识错符号后保存进 `/notes`。
   - **入库后学习联动**：保存后的手写笔记可关联某份原始资料/课程，并支持一键触发「基于这篇笔记出 3 道自测题」（标明来自个人笔记）。
3. **严格守住 Bobodan 架构红线（资料库 vs 个人笔记边界）**：
   - **资料库 `/library`**：权威原始教材、PPT 课件、论文、扫描讲义（只读不动原件，是 `[Sxxxxxx]` 原文引用和知识型回答证据门禁的**唯一事实来源**）。
   - **个人笔记 `/notes`**：自己的手写笔记 OCR 电子化、外部 `.md` 导入、阅读划词摘录、AI 拍题错因复盘（可随时编辑整理与搜索，**绝不冒充原始教材证据**）。

### 3.4 本地主参考仓 `openhanako-reference` 前端 UI / 样式精确同构对照

> 本地路径：`F:\claude projects\openhanako-reference`（`0.450.0`，HEAD `9a6cabf8`，2026-10-11，Apache-2.0；遵循 [`../REFERENCE_PROJECTS.md`](../REFERENCE_PROJECTS.md) §4：**只借机制与样式思路，不复制品牌资产、不照搬 Electron/Hono 技术栈**）。遇到 Wave A/B 前端 UI、暗色主题或交互体验难题时，优先对照下表：

| Bobodan 当前痛点 | `openhanako-reference` 同构参考入口 | 可直接吸收的设计机制 |
|---|---|---|
| **`1080×800` 全站横向溢出 `+43.33px`**（P0-7） | `desktop/src/react/layout-constants.ts` | `CHAT_MIN_WIDTH = 400`（而非 `720px`），窄屏主区平滑收缩不撑破视口 |
| **深色模式 `.composer` 1.12:1 等 8 处崩坏**（P0-11） | `desktop/src/styles.css:127-169` | 全套语义变量（`--bg-card`/`--bg-input`/`--overlay-subtle`）驱动组件表面，暗色 `midnight` 主题跳过浅色纸纹亮度叠层，组件内零硬编码浅色 hex/rgba |
| **`NoticeCenter` 通知永不消失且压顶栏**（P0-7） | `desktop/src/react/stores/toast-slice.ts` + `ToastContainer.tsx` | 默认 `duration = 5000ms` 自动消失、`persistent` 显式声明（上限 3 条）、`dedupeKey` 防重复堆叠、带退出过渡动画与可选行动按钮 |
| **多标签栏长标题裁掉 `×` 关闭按钮**（P0-7 / §2.5） | `desktop/src/react/components/preview/TabBar.module.css` | `.tabList { overflow-x: auto; flex: 1; min-width: 0 }`、`.tabTitle { max-width: 110px; overflow: hidden; text-overflow: ellipsis }`、`.tabClose { flex-shrink: 0 }` 永不被挤出可视区 |
| **右抽屉滞留遮挡 & Chat ↔ 原文分栏预览**（P0-7 / §3.2） | `desktop/src/react/components/FloatSidebar.tsx` + `PreviewPanel.tsx` | 折叠态悬停面板带 `200ms` 进出防抖且动作后自动收起；文档预览面板与聊天采用推挤分栏并内建 `FloatingActions` + `ChapterRail` + `TabBar` |
| **双过程折叠条卡死 & HTML 实体 `&lt;` 泄漏**（P0-10 / §5） | `desktop/src/react/components/chat/process-fold.ts` + `ProcessFoldBlock.tsx` | 单一过程折叠数据源 + `htmlToPlainText` 统一解码 `&lt;/&gt;/&amp;/&nbsp;` |

---

## 四、分波次整改执行清单（从「能跑」到「重度好用的毕业作品」）

### Wave A：P0 止血与体验红线修补（建议优先立即执行）

- [ ] **A1. 修复 `逐题生成` 全链路**：`quiz/pipeline.py` 注入 `llm` + 0 题返回 `pipeline_failed` + 透传阶段 1 检索结果；`transport.ts` 补 `X-Bobodan-Library-ID` 与 CRLF/EOF 解析；`useQuestionPipeline` + `PracticePage` 展示真实错误与公式预览。
- [ ] **A2. 非视觉模型贴图护栏 & 根治会话污染**：暴露 `supports_vision`，`ChatPage` 贴图即时提示；后端预检拒收（422）+ 透传 `ProviderError` + 发送历史给非视觉模型自动剥离旧 `image_url`。
- [ ] **A3. 修复选项 `A A.` 与隐蔽批改雷区**：前端交 `choice.marker`、剥离展示前缀；后端 `_evaluate_choice` 严格首字母正则；三套出题 Prompt 补 LaTeX `$...$` 规范；去掉简答题批改静默降级与单字子串白给分。
- [ ] **A4. 修复备份恢复后语义检索失效**：恢复时重置 `vector_status='pending'`、清 `embedding_signature.json`、同步重写 `directory_entries.path` 与无效 `source_roots.json`；路由进线程池 + 流式解压。
- [ ] **A5. 修复阅读器 `原文` 视图 `划线` 与 `记笔记` 锚点**：`readerAnchors.ts` 反查 `sections` 映射 `chunk_id` 与偏移，原文渲染 `<mark>`，操作后立即收起工具条。
- [ ] **A6. 修复全局抽屉、知识地图侧栏、`问 AI`、通知条遮挡与 `1080×800` 横向溢出**：`base.css:46-48` 改 `minmax(0, 1fr)` 消除全站 `+43px` 溢出；切路由重置右抽屉、补齐宽屏关闭按钮与 `Esc`、知识地图/练习页改推挤布局（+ 发送后清空 `aiQuestion`）、通知条 5s 自动消失并下移至 `top: 76px`。
- [ ] **A7. 修补全部漏网 KaTeX、`\tag{*}`、双过程条与数字 `0` / `19 vs 8`**：11 处文本/卡片（含 `/review` 排序依据与 RAG 检索试跑片段 + HTML 实体解码）接 `<MathText>`；`markdownMath.ts` 提升单行 `$$...$$` 并配 `errorColor`；`events.py` 带 `tool_call_id` 合并单过程折叠条；修 `location_stale` 整数 `0` 渲染与候选分页。
- [ ] **A8. 打通 `raw/inbox/` 整理与 OCR 状态同步**：`library_files.py` 纳入 `raw/inbox/` 并喂标题/摘要给 AI；`LibraryTreePanel` 常驻 `让 AI 归类`；`DocumentReader` 补 `onDocumentUpdated` 回调刷新树节点状态。
- [ ] **A9. 紧急修复深色模式 `.composer`（1.12:1）等 8 处对比度崩坏 & KaTeX 异步字号覆盖**：全部换语义 CSS token，通过 WCAG AA（≥ 4.5:1）。
- [ ] **A10. 修复 `/review` 变式题兜底跨学科漂移**：`service/quiz_service.py:621-624` 强制透传原错题 `document_ids`，`quiz/generator.py:553` 补 JSON 重试。

### Wave B：学习心流与资料整理跃升（让重度学生真顺手）

- [ ] **B1. 升级解析器含图检测**：PPTX 表格/GROUP 解析 + 低文本高图幻灯片/混排 PDF 自动标 `partial` 唤出 DeepSeek OCR；修复 Markdown 代码块误切与丢导言；增加多扫描件一次确认排队批量 OCR。
- [ ] **B2. 升级「读 / 拍 → 问 → 记」与笔记导入三件套（核心学生场景）**：
  - `/notes` 卡片 KaTeX 渲染 + 点击阅读态 + **编辑态左右分栏实时公式预览**，跳资料改 SPA `navigate` 保留 `chunk_id`；
  - `/notes` **导入笔记**：支持本地 `.md`/`.txt` 直接导入，以及**手写笔记拍照 / GoodNotes 扫描 PDF 经显式确认 DeepSeek OCR 识字识公式 → 原图对照 + KaTeX 实时校对草稿（附可选 AI 修公式排版）→ 保存入笔记**（严守个人笔记不冒充原文证据红线）；
  - `/chat` 划词与整条回答补 **「一键记到笔记」** & `复制`；纯文本模型贴图提供「切视觉模型 / 显式确认 OCR 转公式」二选一引导；拍题/手写做题诊断后衔接「生成同类变式题」与「一键记错因笔记」；阅读器 `记笔记` 支持写一句想法 + 追加到已有课程笔记。
- [ ] **B3. 升级 `/practice` & `/practice/bank` & `/review`**：支持勾选单篇/多篇资料 + 自选题量（`2/5/10`）；题库显示单选选项并修 `setId` 透传；复习页支持「一键连刷今日到期项」并处理 `web_consent_required`。
- [ ] **B4. 升级对话引文分栏跳读与深色主题**：点击 `[1]` 在右分栏原地高亮预览原文；修复深色模式 7 处低对比度硬编码与 KaTeX 异步 CSS 字号覆盖；修复文件树省略号、标签栏重复 CSS 裁切、`ReaderPage` `Esc` 误退。
- [ ] **B5. 清理设置页隐患与死代码**：修 `MeSection`/`AssistantSection` 未保存防丢、自定义 Provider 重复、Wiki 预算防抖、搜索索引、空 `ExperimentsSection`、不可达 Wiki UI 及快捷键弹窗图标。

### Wave C：引擎内核、并发性能与算法升级（毕业设计技术深度加分项）

- [ ] **C1. RAG 精准化**：`document_ids`/`course` 过滤器下推至 SQLite & Qdrant；`chunker_v2.py` 保护公式/证明/代码/表格不被劈断并修合并后 `chunk_id`；去 `tools/rag_search.py` 私有永久缓存；优化 FTS5 CJK 词频与单字概念召回。
- [ ] **C2. 知识地图提取提速与进度透明**：3 并发提取 + 合并短块（单篇提取时间压降 ~65%），落库并展示 `completed_sections / section_count` 进度条，统一 `VALID_REL_TYPES` 与入边保留，修显式删除即刻标 stale 与启动 `timeout=0` 恢复。
- [ ] **C3. SQLite 并发消除**：`EventLog` 池化 + `threading.Condition` 取代 20Hz 轮询、`usage.db` 开 WAL、`InteractionService` 池化、`KBSQLiteStore` 纳管、`obsidian/sync` 加库级写锁、`lifespan` 优雅关停、缓存 `libraries.json`。
- [ ] **C4. 用量 & KV 缓存命中率全链路闭环**：补记出题/概念提取/记忆整理与 Chat `duration_ms`，修时间戳比较窗，在设置页展示 7/30 天 **KV 缓存命中率 %** 与各任务成本占比。
- [ ] **C5. 间隔重复 FSRS-5 评估与切换（需决策确认）**：评估是否更新 [`../ROADMAP.md`](../ROADMAP.md) §5 中「保留 SM-2」决策，用纯 Python FSRS-5 替换 `learning/scheduler.py` 并引入时间衰减掌握度；同时统一收拢或精简前端未调用的 6 个学习计划 API。

### Wave D：Windows 桌面版发布冲刺（`W5-RC-01`）

- [ ] 修复 `find_free_port` TOCTOU、`sleep(1.2s)` 改为 `/api/health` 轮询、`RotatingFileHandler`、`FRONTEND_DIST` 打包路径适配与原生目录选择器，完成干净机器安装/升级/退出/卸载验收。

---

## 五、第二轮深水区实机验收实测数据总表（Pass 2，105 步全部完成）

> 隔离环境 `http://127.0.0.1:8765`，全程 0 未捕获 JS 报错、0 HTTP 4xx/5xx；以下为实机采集的精确对比度、像素重叠、接口延迟与通过/失败结论（修复 Wave A/B 后可直接按此表做前后对照）。

| 验收项 | 实机结论 | 精确量化实测数据与新发现 |
|---|---|---|
| **1. 设置全页交互（`1440×900`）** | **部分通过（4 项实锤 Bug / 3 项通过）** | ✅ **通过**：`学习技能` 分组与开关持久化（HTTP 200）；`记忆与数据` 5 个 tab 正常；`POST /api/backup/create` 创建 `283.7 KB` 备份并立即上榜；`POST /api/backup/verify`（HTTP 200，`valid: true`，校验通过 30 个文件 + 5 个 SQLite DB）；混合检索覆盖率 `6/6 (100%)`。<br>❌ **实锤/新发现**：搜 `"深色"` 返回空、搜 `"主题"` 漏掉 `界面与阅读`；用量 7 天卡片（`12 请求 / 87,459 输入 / 70,528 缓存读 / 16,931 未缓存`）缺缓存命中率 %（实为 **80.6%**）且 6 格塞 4 列留 2 空洞；`RAG 检索试跑`（1591 ms，5 命中）泄漏原始 LaTeX、`**命题**` 及 `&lt;` HTML 实体；`实验` tab 为空壳占位。 |
| **2. 深色模式 4 页对比度（`1440×900`）** | **不通过（核心输入/过程/徽章对比度崩坏）** | ✅ **达标**：`/chat` 正文与 KaTeX **`13.97:1`**、引文绿标 **`10.04:1`**、`/library` 正文与 KaTeX **`13.97:1`**、`/notes` 卡片 **`12.86:1`** 与预览 KaTeX **`13.97:1`**；点击 `[1]` 引文精准跳转并高亮滚至 `y=218.98px`（小瑕疵：返回按钮重复 `←` 图标）。<br>❌ **严重不达标（WCAG AA 要求 ≥ 4.5:1）**：`.composer` 输入框 **`1.12:1`**（几乎隐形，占位符 `2.75:1`）、`.bobodan-process` **`1.08:1 / 1.03:1`**、`.run-summary` **`1.54:1 / 2.53:1`**、知识地图 `.km-candidate-alert`/`.btn-sm` **`1.83:1`**、阅读器高亮段 `.reader-prose section.highlighted` **`2.73:1`（h3）/ `4.05:1`（正文）**；异步 `katex.min.css` 加载后覆盖了 `1.04em` 字号。 |
| **3. 窄屏桌面分屏（`1080×800`）** | **不通过（全站溢出 + 抽屉/标签遮裁）** | ❌ `/chat`、`/library`、`/practice/bank` 全站 `html` 宽度均撑到 **`1123.33px`**（横向溢出 **`+43.33px`**）；`/chat` 打开 `学习书桌`（`304px`）盖住输入框 `228.33px`、**100% 遮挡发送按钮**，切到 `/library` 仍滞留屏上；`/library` 开 3 个标签时第 3 个标签及其 `×` 按钮超出右缘 **`+87.33px`** 被裁切；`/practice/bank` 筛选下拉折 2 行但按钮未裁切。 |
| **4. `/review` 变式题 + 练习 `问 AI`（`1440×900`）** | **不通过（跨学科漂移 + 100% 遮挡提交）** | ❌ `复习排序依据 4` 展开后泄漏原始 `$...$` / `$$...$$`；对「柯西中值定理」点 `生成变式题` 耗时 **19.75s**，`variant_failed` 走 `concept_fallback` 竟出成无关的 **朴素贝叶斯拉普拉斯平滑题**（`01_bayes_theorem_notes.md`），且带 `A A.` 重复前缀、0 个 KaTeX 节点；点 `问 AI` 后 `.practice-ai-drawer` 与作答区重叠 **`360.33×682px`**、横切全部 4 个选项（`303.67px`）、**100% 遮死 `提交答案`（`102.33×40px`）**；按 `Escape` 不关闭抽屉，点「发送」后追问文本框**未清空**。 |
