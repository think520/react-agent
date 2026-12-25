# Bobodan AgentLoop KV 缓存优化与能力感知 OCR 规划（方案 A）

> 版本：v1.3（2026-12-25：M1–M3 全部落地，并经 Wave B1 含图低文本检测与 Wave B+ 手写笔记 VLM+DeepSeek OCR 双引擎防脑补校对闭环扩展验证；后端 1,857 passed、Vitest 468 passed）
> 权威位置：专题设计与实施规划文档，受 [`ROADMAP.md`](ROADMAP.md) 与 [`PROJECT_GUIDE.md`](PROJECT_GUIDE.md) 约束；排期与发布门禁以 `ROADMAP.md` 为准，不突破 `ROADMAP.md` §6 的「明确不做」红线。
> 核心拍板：**保留自研轻量 Python `core/agent_loop.py`（方案 A）**，不替换为 TypeScript/Node.js 运行时（DeepSeek Harness / Pi）或重型 Python 编排框架；集中吸收业界高命中 KV 缓存与上下文工程经验，并按三层能力感知模型接入 DeepSeek `/v1/tools/ocr` 解决扫描版 PDF / 图片识别缺口。

---

## 1. 为什么拍板方案 A（不换底层 Agent 框架）

### 1.1 缓存命中率的真相：决定它的是「发包结构」，不是「框架名字」

DeepSeek 的自动硬盘前缀缓存只看最终发到 `/chat/completions` 的 JSON 字节流：
1. 从 **第 0 个 token（包含 `tools` Schema 序列化结果）** 起逐字节完全一致；
2. 按 **64-token 块粒度** 对齐命中。

此前复跑评测缓存命中率仅 ~44%–58%，根因全部在业务层拼装方式（见 §3），而非自研 `AgentLoop` 架构本身。即使替换成任意开源 SDK，只要业务层仍在历史中间插删 `system` 消息、让工具返回双份原文、或按滑动窗口逐轮头删历史，命中率依然停留在 ~50%。

### 1.2 候选框架四维评估结论

| 候选方案 | 运行时与语言 | 对 Bobodan 的核心收益 | 不可接受的代价 | 结论 |
|---|---|---|---|---|
| **方案 A：保留 `core/agent_loop.py` + 精准改造** | 纯 Python（~916 行，零新运行时） | 0.5–1 天落地；多轮缓存可提至 80%–90%+；单次 `rag_search` 冗余 token 直降 ~50%；100% 保留 2044 条测试与毕业论文核心创新 | 需按本文 §3 补齐 4 条上下文工程不变量 | **采纳** |
| **DeepSeek Harness (`dsh`)** | TypeScript (~59 万行) + Cordis 插件内核 + Node.js ≥ 24.9（Python SDK 为 RPC 封装） | 原生面向 DeepSeek 缓存优化、append-only 会话日志、插件与沙盒矩阵完备 | 引入 Node.js 子进程套娃拖垮 `W5-RC-01` Windows 桌面打包；重型通用 OS 定位偏离学习助手；重写证据门禁与 168 个测试文件且削弱论文自研主线 | **不替换，只吸收机制** |
| **Pi Agent SDK (`earendil-works/pi`)** | TypeScript / Node.js（Python 仅社区 `pi --mode rpc` 桥接） | 极简状态机、清晰工具循环、社区沉淀了 `pi-cached-compaction` 缓存踩坑经验 | 跨进程 Node RPC；面向 Coding Agent，无 `response_guard`、`ask_user` 暂停续跑与 `narration/finish` 隔离 | **不替换，只吸收机制** |
| **PydanticAI** | 纯 Python（FastAPI 风格） | 模型无关、依赖注入优雅、`output_type` 结构化校验强 | 迁移主循环流式协议/暂停续跑/多策略重试成本 1–2 周，且**不自动解决 KV 缓存失效** | **主循环不替换；毕业后可局部用于纯结构化抽取** |
| **OpenAI Agents SDK / Claude Agent SDK / LangGraph** | Python / TS | 各自生态内快速起步 | 强绑定单家模型生态（OpenAI / Claude），或违背 `ROADMAP.md` §6（明确不做 LangGraph） | **不采纳** |

---

## 2. 开源 Agent 经验「留优去劣」对照表

遵循 [`REFERENCE_PROJECTS.md`](REFERENCE_PROJECTS.md) 的纪律：**只吸收经过验证的机制，明确剔除不符合 Bobodan 本地学习定位的设计，绝不照搬技术栈或破坏现有红线。**

| 参考来源 | ✅ 保留并吸收的好经验 | ❌ 明确去除/不照搬的坏点或错位设计 | 📍 映射到 Bobodan 模块 |
|---|---|---|---|
| **DeepSeek Harness (`dsh`)** | ① **Append-only 会话日志作为单一真相源**：历史轮次只追加不回改，保护从 token 0 开始的硬盘前缀缓存；<br>② **可重放的压缩边界与轨迹状态**：压缩不篡改原记录，而是产出稳定的压缩检查点视图；<br>③ **官方 `/v1/tools/ocr` 逐页版面解析**与视觉模型协同 | ① 不照搬 Cordis「万物皆插件」59 万行微内核与 YAML 补丁体系；<br>② 不照搬终端 bash / 任意文件编辑 / 沙盒执行矩阵（违反 Bobodan「原始资料只读、Web 禁用任意写/执行」红线）；<br>③ 不引入 Node.js 24 运行时依赖 | `core/agent_loop.py`<br>`core/session_compactor.py`<br>`rag/ocr_deepseek.py`（新增） |
| **Pi (`pi-agent-core` / `pi-coding-agent` / `pi-cached-compaction`)** | ① **极简核心 + 显式状态机**：循环保持小而透明，每一步状态可单测、可审计；<br>② **`pi-cached-compaction` 的核心教训**：压缩绝不更换系统提示、绝不丢弃工具定义、绝不把历史拍扁成破坏前缀的异构文本；<br>③ **工具输出防尾部截断**：保留关键错误/结尾摘要，不无脑截断前 2000 字；<br>④ **一次性辅助请求（摘要/标题）不污染主会话缓存结构** | ① 不照搬 **Git 式会话分叉树**（`ROADMAP.md` §6 明确不做会话分叉树，增加学习产品认知负担）；<br>② 不照搬 Pi 默认压缩里「把所有旧工具输出截成固定 2000 字符导致尾部报错丢失」的做法；<br>③ 不照搬 `pi --mode rpc` 子进程架构 | `core/session_compactor.py`<br>`tools/rag_search.py`<br>`core/agent_loop.py` |
| **Manus Context Engineering** | ① **将 KV Cache 命中率视为 Agent 第一性能与成本指标**；<br>② **工具遮罩而非动态删工具**：跨轮保持 `tools` 数组严格不变，把权限/阶段限制下沉到执行门禁，防止修改 token 0 处的工具区炸毁整条缓存；<br>③ **动态变量一律后置**：时间戳、当轮范围、临时状态放进末尾 `user` 消息而非顶部 `system`；<br>④ **大块结果外部落盘引用**（如完整检索结果留在 `ToolResult.data` / 本地库，喂给 LLM 的正文精简） | ① 不照搬重型云端容器文件系统离线卸载；<br>② 不使用底层 logit bias（DeepSeek/多数 OpenAI 兼容 API 不稳定支持工具级 logit mask，改用后端确定性 `ToolGate` + 提示词约束实现等价效果） | `web/backend/routers/chat.py`<br>`providers/openai_compat.py`<br>`tools/rag_search.py` |
| **Claude Code / Codex** | ① **严格稳定性分层**：`tools → 静态身份与规则 → 稳定偏好/技能 → 历史对话 → 当轮动态上下文`；<br>② **锯齿形批压缩（Hysteresis Compaction）**：不在满窗后每轮头删 1 条，而是到高水位一次性压缩前半段并锁定切分点，换取随后 15–20 轮 85%–95% 命中；<br>③ **确定性 JSON 序列化**：`sort_keys=True` 消除字典键序漂移 | ① 不照搬 Anthropic 专有 `cache_control` 私有字段耦合（Bobodan 必须兼容 DeepSeek 自动前缀缓存、OpenAI、MiniMax、Ollama）；<br>② 不照搬终端编码 Agent 的长自治循环（Bobodan 保留 `exploration_budget` + `SETTLEMENT_PROMPT` 控制单轮延迟与开销） | `core/prompt_layout.py`<br>`core/session.py`<br>`core/session_compactor.py`<br>`providers/openai_compat.py` |
| **PydanticAI** | ① **强类型输出契约 + 失败定向修复**：结构化任务用严格 Schema 校验减少无意义整轮重试 | ① 不引入新框架替换 `AgentLoop` 与自定义 SSE/HITL 协议 | `quiz/generator.py`（已有校验思路，保持轻量） |

---

## 3. Part A：AgentLoop KV 缓存与 Token 效率改造方案

经逐行代码审计，当前 Bobodan 存在 **5 处明确的缓存破坏点 / Token 漏斗**，按收益与风险从高到低分批改造：

### A1（P0）：消除 `rag_search` 工具输出双份正文冗余

- **现状根因**：[`tools/rag_search.py`](../tools/rag_search.py) 中 `content = json.dumps(data, ensure_ascii=False, indent=2) + "\n\n" + format_search_results(results)`，将每条命中 chunk 的完整 `text` 用 `indent=2` JSON 序列化一遍，紧接着又用 `format_search_results` 输出第二遍。
- **直接后果**：每次 `rag_search` 的 uncached tool-result token **凭空翻倍**，且作为历史消息在后续每一轮持续占用上下文窗口。
- **改造方案**：
  1. `ToolResult.data` 与 `ToolResult.artifacts` **保持 100% 不变**（前端卡片、指标统计、`CitationPolicy`、`citation_support`、`eval_e2e_rag` 全部无感兼容）。
  2. 发给 LLM 的 `ToolResult.content` 改为**单一紧凑结构**：
     - 顶部一行紧凑元信息头（非缩进单行 JSON 或精简键值行：`retrieval_mode`、`resolved_mode`、`semantic_available`、`semantic_reason.code`、`hit_count`、`evidence_status`、`grep_unreadable`）；
     - 紧跟 `format_search_results(results)`（唯一一份带 `[Sxxxxxx]` 标签的原文片段）；
     - `weak_hit` / `grep_unreadable` 中文提示保持不变。
- **验收条件**：单次 5-hit `rag_search` 的 `ToolResult.content` 字符数下降 **≥ 40%**；`CitationPolicy`、`citation_support`、`test_live_core_loop.py` 全部绿灯。

### A2（P0）：消除 `AgentLoop` 中间插删 `system` 消息，实现严格 Append-only

- **现状根因**：[`core/agent_loop.py`](../core/agent_loop.py) 在每轮开始将 `request_prompt`（含偏好、资料范围、会话引用、概念地图上下文）与 `turn_injections`（`memory_injector` / `before_turn` 钩子）作为 `role="system"` 插到当轮 `user` 消息之前，**并在 `finally:` 中将它们从 `session.messages` 删除**。
- **直接后果**：
  - 第 1 轮实际发送：`[sys:base] [sys:skills] [sys:mcp] [sys:request_1] [sys:mem_1] [user_1] [tool...] [asst_1]`
  - 第 2 轮实际发送：`[sys:base] [sys:skills] [sys:mcp] [user_1] [tool...] [asst_1] [sys:request_2] [sys:mem_2] [user_2]`
  - 第 2 轮在 `[sys:mcp]` 之后立刻发生前缀分叉，**第 1 轮的全部对话、工具调用和回答 100% Cache Miss**！
- **改造方案（吸收 `dsh` Append-only + Claude Code 稳定性分层）**：
  1. **静态/会话级稳定块固定留在头部 `system`（只注入一次，不删除）**：
     - `BASE_SYSTEM_PROMPT` → `SKILLS_PROMPT` → `MCP_PROMPT` → **会话级静态偏好摘要**（如默认教学风格，仅当用户在设置中修改时才在下一轮以尾注声明变更，不回改历史头部）。
  2. **轮次级动态上下文统一附着到当轮 `user` 消息尾部（与 `kb_seed` 同轨，不插独立 `system` 消息）**：
     - 新增统一封装块（如 `<bobodan_turn_context>...</bobodan_turn_context>`），按固定顺序收录：`request-scope`、本轮记忆注入、`concept-map-seed`、`session-references`、`slash_prompt`、`kb_seed`。
     - 该块随当轮 `user` 消息**永久留在模型上下文历史（`session.messages`）中**，保证第 `N+1` 轮发送时前 `N` 轮前缀**逐字节一致**；
     - **UI 渲染隔离**：在 `session.messages` 的 `user` 消息上同时保存干净的 `display_content`（或按约定 marker 在 `_public_messages` 剥离 `<bobodan_turn_context>` 与 `[Knowledge Base Context]`），确保前端历史气泡只展示用户原话，不泄露内部提示块。
  3. **纠偏与收尾消息处理**：
     - `response_guard` 触发的 `correction_prompt` 与 `SETTLEMENT_PROMPT` 仅作用于异常/超预算边界轮次，改为 `role="user"` 内部指令（或继续在轮末清理，因为正常 95%+ 轮次不触发）。
- **验收条件**：新增 **字节级前缀稳定性单测**——连续跑 3 轮（含工具调用、范围切换、记忆注入），捕获发往 `ScriptedProvider` 的 3 份 payload，断言**第 2 轮消息序列的前 `len(turn1_messages)` 项与第 1 轮最终请求逐字节 100% 相等**，第 3 轮与第 2 轮同理。

### A3（P1）：冻结会话级 `tools_schema` + 确定性 JSON 序列化

- **现状根因**：
  1. [`web/backend/routers/chat.py`](../web/backend/routers/chat.py) 每轮根据 `memory_enabled`、`search_permission`、`web_evidence` 动态从 `allowed_tool_names` 增删工具，直接改变了发送给模型的 `tools` 数组；在 DeepSeek 模板中 `tools` 位于 token 0，改动任意一个工具就会让整个会话缓存归零。
  2. [`providers/openai_compat.py`](../providers/openai_compat.py) 虽然按工具名排了序，但发送 JSON 时依赖 `httpx` 默认序列化（未显式 `sort_keys=True`），且 `_parse_tool_call` 中的 `json.dumps(args_str)` 未加 `sort_keys=True`。
- **改造方案（吸收 Manus 工具遮罩 + Codex 确定性序列化）**：
  1. **Web 会话固定发送完整的 `_WEB_TOOL_NAMES` 稳定工具 Schema 列表**（不因某轮 `web_evidence` 存在或 `search_permission` 变化而从 `tools` 数组里删除工具）；
  2. 实际的轮次权限边界（如禁 `web_research`、禁 `request_memory_confirmation`）**继续由后端 `allowed_tool_names` + `ToolGate`（`before_tool` 钩子）硬拦截**，并在当轮 `<bobodan_turn_context>` 里用一句话告知模型本轮禁用项（放在尾部，零影响前缀缓存）。
  3. 在 `OpenAICompatibleProvider._build_payload` 与 `_parse_tool_call` 中对嵌套对象统一执行规范化序列化（`json.dumps(..., ensure_ascii=False, sort_keys=True)`），并在 `complete` / `complete_stream` 直接发稳定 `content=canonical_json_bytes`，确保每次发包字节序绝对确定。
- **验收条件**：单测断言同一会话跨「普通轮 → 联网确认轮 → 带 `web_evidence` 轮」三轮请求时，发给模型的 `tools` 字段字节串完全一致，同时 `ToolGate` 仍能 100% 拦住越权工具调用。

### A4（P1）：锯齿形批压缩（Sticky Compaction）替代滑动窗口头删

- **现状根因**：
  1. [`core/session.py`](../core/session.py) `_trim_messages` 在超过 `max_messages` 后每次新消息都从最老 1 组弹出，导致每轮前缀全失效；
  2. [`core/session_compactor.py`](../core/session_compactor.py) `project_context` 在每次 `_build_context()` 都重新切片 `rest[-12:]` 并重算 `structural_checkpoint(rest[:start])`——一旦越过阈值，**后续每一次 LLM 请求（哪怕同一轮内调工具！）的 `checkpoint` 和尾部起点都在飘移，历史缓存命中率跌至 0%**。
- **改造方案（吸收 Claude Code / `pi-cached-compaction` 教训）**：
  1. **给 `Session` 引入持久化压缩锚点**（`compaction_cut_index: int = 0`、`compaction_checkpoint: dict | None = None`，随会话 JSON 落盘，兼容旧会话默认为 `0 / None`）；
  2. **锯齿形高/低水位触发**：
     - 平时 `_build_context()` 直接返回 `[leading_system_msgs + pinned_checkpoint(如有) + rest[compaction_cut_index:]]` —— **纯 Append-only，零飘移**；
     - 只有当投影后的估算 token 超过高水位（`context_window - output_reserve`）时，才推进一次 `compaction_cut_index` 到低水位（例如留足 ~40% 预算空间，保留完整 `assistant(tool_calls)+tool` 原子组），增量合并生成新的 `pinned_checkpoint` 并锁定。
  3. **保留尾部关键错误摘要**：优化 `structural_checkpoint` 提取工具结果时，同时采样头部与尾部最后 300 字符（吸收 Pi 踩坑教训，防止漏掉末尾报错）。
  4. 调大或停用 `Session.max_messages` 的逐条硬头删，把上下文长度控制统一收口到基于 token 的锯齿形批压缩。
- **验收条件**：长会话单测（连续 25 轮越过压缩阈值）证明：压缩触发后连续 5 轮的 payload 前缀完全一致（仅在尾部追加），不再逐轮重建 checkpoint。

### A5（P2）：评测与批量批改脚本的缓存友好模式（按需启用）

- 针对 [`scripts/eval_quiz_quality.py`](../scripts/eval_quiz_quality.py) 批改基准（单题仅 ~210 tokens 导致 0% 缓存命中）：
  - 将 `GRADING_PROMPT` 拆成 `role="system"`（静态三态评分标准 + 3 条代表性 `correct / partial / incorrect` few-shot，总长跨过 ~512 tokens 稳定前缀线）与 `role="user"`（仅放动态 `{question} / {expected_answer} / {student_answer}`），或评测脚本提供 `--batch-size 5` 批量评分模式，把批改 API 消耗压低 60%–80%。
  - 遵循本次约束：**不自动跑真实模型**，等准备更新毕业论文数据时由你手动触发。

---

## 4. Part B：三层能力感知 PDF / 图片 OCR 解析方案

将扫描版 PDF、含图 PPTX 与拍照题图纳入 Bobodan 的「**能力感知（自知—自述—自适）**」体系，同时严守 `PRIVACY.md`（不静默上传用户资料）与 `ROADMAP.md` §6（不在安装包内置重型本地模型）。

```mermaid
flowchart LR
    U["用户导入 PDF / PPTX / 图片"] --> L0["第 0 层：本地文本层提取<br/>pypdf / python-docx / python-pptx"]
    L0 --> CHK{"extraction_status?"}
    CHK -->|complete| IDX["写入 knowledge.db<br/>零费用 · 纯本地"]
    CHK -->|empty / partial| REPORT["自知与自述<br/>导入报告 & 阅读器显式提示缺字页数<br/>绝不静默上传"]
    REPORT -->|"用户确认：云端 OCR"| L2["第 2 层：DeepSeek /v1/tools/ocr<br/>rich_layout_recognition<br/>复用 DeepSeek Key · 逐页返回"]
    REPORT -->|"用户确认：本机离线试读"| L1["第 1 层（可选）：Windows WinRT OCR<br/>零模型体积 · 纯本地免费"]
    L2 --> MERGE["按 page_start 合并写回 knowledge.db<br/>标记 extraction_method=deepseek_ocr"]
    L1 --> MERGE
```

### 4.1 三层能力边界与计费/体积权衡

| 层级 | 引擎 | 适用场景 | 安装包体积增量 | 隐私与成本 |
|---|---|---|---|---|
| **第 0 层（默认）** | 现有 `pypdf` / `python-docx` / `python-pptx` | 原生电子版文档（占多数场景） | `0 MB` | 100% 本地、免费 |
| **第 1 层（可选离线兜底）** | Windows 原生 WinRT OCR（`winrt` / 系统内置中文语言包） | 隐私敏感、不想外发云端的纯印刷体扫描件 | `~0 MB` | 100% 本地、免费；复杂公式/多栏排版能力弱 |
| **第 2 层（推荐云端主力）** | **DeepSeek 官方 `POST /v1/tools/ocr`**（`purpose="rich_layout_recognition"`） | 扫描版教材 PDF、含公式/表格/图表的课件与图片 | `0 MB` | **必须经用户二次确认才上传**；复用已配 DeepSeek API Key；按成功页数计费（约 \$0.225 / 千页，失败页不计费），支持最高 100 MiB / 1000 页 |
| **第 2 层后备（非 DeepSeek 用户）** | OpenAI 兼容视觉模型（如硅基流动 / 百炼 Qwen2.5-VL / Qwen3-VL） | 用户未配 DeepSeek Key 但配了其他视觉供应商 | `0 MB` | 仅在用户主动选择时逐页调用 |

### 4.2 DeepSeek `/v1/tools/ocr` 接入设计要点

1. **新增模块 `rag/ocr_deepseek.py`（纯域模块，不依赖 `web/` 或 `cli/`）**：
   - 使用 `httpx.Client` 发送 `multipart/form-data` 到 `{base_url}/v1/tools/ocr`（默认 `https://api.deepseek.com/v1/tools/ocr`），支持 `CancelToken`、上传超时 120s / 总超时 180s；
   - 校验文件大小（≤ 100 MiB）与格式白名单（`.pdf / .png / .jpg / .jpeg / .webp / .gif / .bmp / .tiff / .docx / .pptx`）；
   - 解析返回的 `pages: [{index, text, finish_reason}]`，逐页映射为 Bobodan 现有 `SourceSection` + `ExtractionReport(parser="deepseek_ocr")`，合并保留部分页已有原生文本兜底，并把 `finish_reason == "length"` 记入 `warnings`（`ocr_page_truncated`）如实告知用户（绝不静默截断）。
2. **仅补跑空页 / 显式确认（不重解析已有文本层的文档）**：
   - 新增服务接口 `KBService.ocr_status()`、`KBService.run_document_ocr(document_id, confirmed=True, purpose=..., cancel_token=...)` 与路由 `GET /api/kb/ocr/status`、`POST /api/kb/documents/{document_id}/ocr`（后端硬门禁：未传 `confirmed=True` 返回 HTTP 409 `ocr_confirmation_required`）；
   - 阅读器（`DocumentReader.tsx`）仅在 `extraction_status in {"empty", "partial", "error"}` 且存在可识别原件时展示「DeepSeek OCR 识别」入口，点击后先打开暖纸显式确认卡（`.hitl-card`）披露目标域名与页数，未配 DeepSeek Key 时如实引导前往「设置 → AI 与模型」。
3. **对话内贴图与扫描件附件 OCR 接口**：
   - 新增 `service/chat_attachment_service.py::ocr_chat_attachment(confirmed=True)` 与 `POST /api/chat/attachments/ocr`，同样执行显式确认硬门禁，支持为纯文本模型（如 `deepseek-chat`）按需提取拍照题图或扫描件文字。
4. **安全与隐私红线**：
   - OCR 按钮默认关闭自动触发，**绝不在导入/同步阶段静默上传文件**；
   - API Key 继续只从服务端 `~/.bobodan/provider.json`（或环境变量回退）读取，不下发前端、不落日志；
   - 失败、超时或取消时回滚本次解析状态，原文件与原索引记录不受破坏。

---

## 5. 实施批次与零费用验证计划

| 批次 | 内容 | 涉及文件 | 本地验收方式（零真实 LLM 费用） | 粗估 |
|---|---|---|---|---|
| **M1（P0 缓存立效）** | ✅ 已验证（2026-12-22）· A1（`rag_search` 去双份正文）+ A2（Append-only `<bobodan_turn_context>`，移除 `finally` 中间删 `system`） | `tools/rag_search.py`、`core/agent_loop.py`、`core/prompt_blocks.py`、`core/session.py` | ① `tests/test_kv_cache_stability.py` 验证 3 轮对话与磁盘重载后前缀 100% 字节重合且 UI `content` 零泄露；② `rag_search` 输出体积缩减 ≥ 40%；③ 全量 `pytest` 2051 passed | 0.5 天 |
| **M2（P1 缓存固化）** | ✅ 已验证（2026-12-22）· A3（冻结会话级 `tools_schema` + 规范化 JSON 序列化）+ A4（锯齿形 Sticky Compaction） | `web/backend/routers/chat.py`、`providers/openai_compat.py`、`core/session.py`、`core/session_compactor.py`、`core/agent_loop.py` | ① `tests/test_web_backend.py` + `tests/test_kv_cache_stability.py` 验证跨权限切换 `tools_schema` 字节恒定且 `allowlist_gate` 拦截生效；② 锯齿形压缩后连续多轮前缀不变且保留尾部报错采样；③ 全量 `pytest` 2051 passed | 0.5 天 |
| **M3（能力感知 OCR）** | ✅ 已验证（2026-12-22）· DeepSeek `/v1/tools/ocr` 适配器 + 按需文档与聊天附件 OCR API（硬确认门禁 + 回滚安全 + 增量同步保留）+ 阅读器暖纸显式确认卡 | `rag/ocr_deepseek.py`、`service/kb_service.py`、`service/chat_attachment_service.py`、`web/backend/routers/kb.py`、`web/backend/routers/chat.py`、`web/backend/errors.py`、`web/frontend/src/components/DocumentReader.tsx` | ① `tests/test_ocr_deepseek.py`（15 条 `httpx` mock）覆盖配置自知、零密钥泄露、未确认 409 拦截、超 100 MiB、超时/401/429、`finish_reason="length"` 告警、部分页原生回退、失败/空结果/取消回滚、扫描 PDF 识别入库可检索且增量同步保留、聊天附件 OCR；② `DocumentReader.ocr.test.tsx`（3 条）验证显式确认卡与未配置密钥引导；③ 后端全量 **2066 passed**、前端 Vitest **446 passed** | 1–2 天 |
| **M4（真机实测对照）** | ✅ 已实测（2026-12-22）· 隔离库真机浏览器全流程走查（3 轮连续对话 + 2 页扫描 PDF + 黑板题图 DeepSeek OCR） | `docs/AGENT_CACHE_AND_OCR_PLAN.md`、`rag/ocr_deepseek.py`、`base.css`、`ModelSelect.tsx` | 真实 `deepseek-chat` 9 次调用 `usage.db` 实测：总计 `57,856 / 71,586`（**80.8%**），排除首包冷启动后 8 次平均 **86.2%**（跨轮最高 **96.3%**，跨新会话首轮 **82.0%**）；实测中发现并修复了 DeepSeek OCR 全角 `<｜ref｜><｜box｜>` 标签清洗、`.notice-center` 遮挡输入框与 `ModelSelect` 回显 3 处真实缺陷 | 已完成 |

---

## 6. 明确不做与防跑偏红线

- **不做**将底层 AgentLoop 替换为 `dsh` / `pi-agent-core` / `LangGraph`；
- **不做**会话分叉树、通用代码执行沙盒或社区插件市场；
- **不做**在安装包内捆绑 RapidOCR / PaddleOCR / DeepSeek-OCR 本地大权重（保持 `W5-RC-01` 桌面安装包轻量）；
- **不做**上传文件后静默自动调用云端 OCR（必须经过用户可见的显式确认）。
