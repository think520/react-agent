<a id="readme-top"></a>

<div align="center">

# 波波蛋 · Bobodan

<p><strong>把自己的资料，变成一条可追踪的学习路径。</strong></p>

<p>本地优先 · 对话入口 · 来源边界 · 练习与复习闭环</p>

<p>
  <a href="https://react.dev/"><img src="https://img.shields.io/badge/React-19-149ECA?style=flat-square&logo=react&logoColor=white" alt="React 19" /></a>
  <a href="https://www.typescriptlang.org/"><img src="https://img.shields.io/badge/TypeScript-5-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript 5" /></a>
  <a href="https://vite.dev/"><img src="https://img.shields.io/badge/Vite-8-646CFF?style=flat-square&logo=vite&logoColor=white" alt="Vite 8" /></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-REST%20%2B%20SSE-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" /></a>
  <a href="https://www.sqlite.org/"><img src="https://img.shields.io/badge/SQLite-Local--first-003B57?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite" /></a>
</p>

<p>
  <a href="#screenshots">界面预览</a> ·
  <a href="#features">核心能力</a> ·
  <a href="#quick-start">快速开始</a> ·
  <a href="#data-boundaries">数据边界</a> ·
  <a href="#docs">文档</a>
</p>

</div>

<a id="screenshots"></a>

## 界面预览

下面的截图来自当前版本（v2.2 极简界面）前端的真实渲染结果。图中的资料、会话、检索状态与知识图谱均为本地示例数据，不代表新安装后的默认数据。

<p align="center">
  <img src="docs/assets/screenshots/01-chat-home.png" alt="Bobodan Chat 有证据边界的流式问答" width="960" />
</p>

<p align="center"><strong>Chat · 有证据边界的流式问答</strong><br />在同一个工作区里围绕本地资料提问，直观展示过程摘要、行内引用角标与原文来源边界。</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/06-rag-status.png" alt="Bobodan RAG 检索能力与显式降级状态" />
      <p align="center"><strong>RAG 检索能力 · 状态可见与显式降级</strong><br />未启用向量检索时自动切换为纯关键词模式（<code>fts_only</code>），并在界面透明说明原因与恢复建议。</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/05-knowledge-map.png" alt="Bobodan Knowledge Map 知识地图" />
      <p align="center"><strong>Knowledge Map · 查看概念关系</strong><br />以交互式画布展示已审查概念与有向关系；候选概念先经确认，才进入正式图谱。</p>
    </td>
  </tr>
</table>

<details>
<summary><strong>查看更多页面预览（Library 资料库 · Practice 练习 · Review 今日复习）</strong></summary>

<table>
  <tr>
    <td width="33.3%" valign="top">
      <img src="docs/assets/screenshots/02-library.png" alt="Bobodan Library 资料库" />
      <p align="center"><strong>Library · 阅读原始资料</strong><br />页内直接看原件，或按 heading、页码、slide 定位并保留原文上下文。</p>
    </td>
    <td width="33.3%" valign="top">
      <img src="docs/assets/screenshots/03-practice.png" alt="Bobodan Practice 练习" />
      <p align="center"><strong>Practice · 用题目检验理解</strong><br />从资料或主题生成题目，提交后记录批改结果和来源。</p>
    </td>
    <td width="33.3%" valign="top">
      <img src="docs/assets/screenshots/04-review.png" alt="Bobodan Review 今日复习" />
      <p align="center"><strong>Review · 把薄弱点练熟</strong><br />将到期知识点、错题和薄弱点合并到复习队列。</p>
    </td>
  </tr>
</table>

</details>

<a id="overview"></a>

## 为什么是 Bobodan

Bobodan 面向需要长期学习、整理资料和复习知识的人。它不是一个只负责生成答案的聊天窗口，而是把原始资料、对话、练习结果和复习安排放在同一条可回溯的工作流里。

<table>
  <tr>
    <td width="20%" align="center"><strong>资料库</strong><br />原文、索引与定位</td>
    <td width="20%" align="center"><strong>对话</strong><br />回答带来源边界</td>
    <td width="20%" align="center"><strong>练习</strong><br />从资料生成题目</td>
    <td width="20%" align="center"><strong>复习</strong><br />掌握度驱动安排</td>
    <td width="20%" align="center"><strong>图谱</strong><br />审查后的概念关系</td>
  </tr>
</table>

<a id="learning-loop"></a>

## 学习闭环

```mermaid
flowchart LR
    A["导入资料"] --> B["Library：阅读原文并建立索引"]
    B --> C["Chat：围绕资料提问"]
    C --> D["Practice：生成并完成练习"]
    D --> E["Review：按掌握度安排复习"]
    C --> F["Knowledge Map：维护已审查概念"]
    E -.-> D
```

<a id="features"></a>

## 核心能力

| 模块 | 能做什么 | 关键边界 |
| --- | --- | --- |
| 资料库 | 管理多个本地资料库，导入 Markdown、TXT、PDF、DOCX、PPTX，并在 Library 中阅读原件、定位引用片段 | 原始资料不会被 AI 擅自修改、移动或删除；任何移动或重命名都只在用户确认后执行，且可一键撤销 |
| 有证据边界的对话 | 调用资料检索、知识地图、个人知识、练习和学习工具 | 区分本地资料、网页来源、AI 补充和待核实内容 |
| 本地 RAG | SQLite FTS5 中文检索，可选 Qdrant 向量索引和 RRF 混合检索 | 没有可用 embedding 时自动降级为 FTS-only，并把状态交给界面 |
| 练习与复习 | 单选、判断、简答、自动批改、错题变式、掌握度和间隔复习 | 题目来源确定性保存，模型不能自行伪造来源 |
| 知识地图与个人笔记 | 管理已确认概念、关系、证据；「笔记」一级入口支持分栏 KaTeX 编辑、单篇导出 `.md`，以及多张手写照片 VLM + DeepSeek OCR 双引擎防脑补（`[模糊]` 标红跳转）校对与原图留存 | 候选概念和记忆写入都经过明确的用户边界；个人笔记单篇上限 20,000 字，永不进入概念图谱或冒充教材原文 |
| 整库备份与恢复 | 在设置页一键创建整库 ZIP 备份（SQLite 在线快照 + 手写原图附件 + SHA-256 校验），支持异地干净目录恢复与失败自动回滚 | 默认不导出 `provider.json`（API 密钥）与本地 `.env`，不覆盖非空目标目录 |
| 扩展能力 | 支持 5 套内置桌面学习 Skills（含按需只读加载）、离线体验课和多个 LLM Provider（`mcp_client/` 代码保留为可选扩展，非当前桌面 Web 首发运行时） | MCP 拆为可选依赖且默认关闭，联网研究与云端 OCR/视觉识字均须用户显式确认 |

<details>
<summary><strong>查看实现细节</strong></summary>

### 资料库与检索

- Markdown 使用 heading-aware 切分；PDF 按页；PPTX 按 slide；DOCX 按 Heading 样式切分。
- `knowledge.db` 保存文档、chunk、heading、页码/slide 和检索记录，是 RAG 的文本真相源。
- FTS5 使用 NFKC、casefold 和中文 CJK 2-gram，中文查询不依赖空格分词。
- 支持 `hybrid`、`directory`、`directory + grep` 三种检索路径，既能返回 chunk 证据，也能先定位文档再回到原文片段。
- 阅读器有两种视图：「原文」页内渲染 Markdown/TXT 原件，PDF 用浏览器内置阅读器，DOCX/PPTX 交给系统打开；「按小节」展示解析后的分段。视图偏好全局记忆，从引用或搜索结果带着 `?chunk=` 进入时自动切到分段并高亮该段落。

### 练习、掌握度与知识地图

- 学习服务支持 `mastered`、`learning`、`needs_review` 三种掌握度状态。
- 复习使用保守的 SM-2 调度：首次 1 天、第二次 6 天，答错重置为 1 天，ease factor 最低为 1.3。
- 知识地图使用 SQLite 保存已确认概念、关系、证据、候选和节点位置。
- 候选概念必须经过用户确认、拒绝或标记后，才会进入正式图谱。
- 个人知识使用结构化 SQLite，支持全局知识和资料库知识、候选确认、编辑、删除、导出和旧记忆迁移。
- 个人笔记（`/notes`）是一级入口，单篇支持高达 20,000 字；支持编辑/分栏/预览三态 KaTeX 渲染、一键导出 `.md`、从笔记生成练习，以及导入 `.md`/`.txt`/手写照片（最多 6 张合并）/扫描 PDF（优先走视觉模型防脑补转录并标出 `[模糊]`，或走 DeepSeek OCR，原图私有留存供看图复核公式与随时回看）；笔记可关联资料，永不进入概念图谱。

### 对话与扩展

- Chat 使用 ReAct Agent 调用资料检索、知识地图、个人知识、练习和学习工具；回答支持全站离线 KaTeX 公式渲染、一键「记到笔记」及点击引用徽标右侧页内分栏预览原文。
- 流式回答通过 SSE 传递状态、引用和结构化 artifact；界面只展示整理后的过程摘要。
- 本地资料不足时，联网研究需要经过用户授权；候选来源可以选择后保存为网页证据快照。
- Skills 从 `skills/*/SKILL.md` 按需只读加载（`load_skill`）；当前内置 `course-learning`、`deep-reading`、`exam-prep`、`study-loop`、`socratic-persona`。
- Provider 统一为 `LLMProvider` 契约，内置 DeepSeek、MiniMax、OpenAI 和多个 OpenAI-compatible 配置，并具备自动多模态视觉能力检测。

</details>

<a id="architecture"></a>

## 技术结构

```mermaid
flowchart TB
    UI["React 19 + TypeScript + Vite<br/>Chat · Practice · Review · Knowledge Map · Notes · Library"]
    API["FastAPI<br/>REST + SSE"]
    SERVICES["共享 Python 服务层<br/>AgentLoop · Session · Provider · Quiz · Learning"]
    DATA["SQLite<br/>RAG · 图谱 · 个人知识 · 学习进度"]
    VECTOR["可选 Qdrant<br/>向量索引"]
    UI --> API --> SERVICES
    SERVICES --> DATA
    SERVICES -.-> VECTOR
```

Web 前端只负责页面状态、流式事件和交互，核心业务逻辑统一收口在 Python 服务层，不复制到前端。

<a id="quick-start"></a>

## 快速开始

### 本地验证环境

| 组件 | 最近验证版本 |
| --- | --- |
| Python | 3.13.9 |
| Node.js | 24.14.0 |
| npm | 11.9.0 |
| Shell | Windows PowerShell |

### 1. 安装后端依赖

```powershell
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

启动后在设置 →「AI 与模型」→「管理供应商」里填写 Provider 的 API key 即可使用（密钥保存在本地 `~/.bobodan/provider.json`）。也可以继续沿用 `.env` 环境变量方式（key 留空时自动回退），两者互不冲突：

```env
DEEPSEEK_API_KEY=your_api_key_here
```

真实 API key 只应保存在本机，不要写入 README、截图或提交到 Git。

### 2. 启动 FastAPI

在项目根目录运行：

```powershell
python -m uvicorn web.backend.app:app --host 127.0.0.1 --port 8000 --reload
```

另开终端检查服务：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

### 3. 启动 Web 前端

再开一个 PowerShell 窗口：

```powershell
Set-Location web\frontend
npm install
npm run dev
```

浏览器打开 <http://127.0.0.1:5173>。Vite 会把 `/api` 请求代理到 `http://127.0.0.1:8000`。

> **单进程方式（P5G.1）**：先 `cd web\frontend && npm run build` 构建前端，
> 然后 `python agent.py web` 一条命令启动完整产品（自动开浏览器、端口被占用
> 自动换、`--no-browser` 关闭自动打开）。生产模式下应用数据位于 `~/.bobodan`。

### 4. 使用独立资料库

不传资料库时，项目根目录会使用兼容旧工作区的 `.knowledge/`。要建立可移动的独立资料库：

```powershell
python agent.py library init ..\my-bobodan-library --name "我的学习库"   # 指定路径
python agent.py library init --default                                    # 或用默认文件夹（Documents\Bobodan 资料库）
python agent.py library sync ..\my-bobodan-library
python agent.py library list
```

独立资料库使用 `BOBODAN_LIBRARY.yaml` 标识，运行时索引、图谱和迁移数据放在该资料库的 `.bobodan/` 下。**资料库文件夹就是"往里丢文件"的文件夹**：把 Markdown / PDF / DOCX / PPTX 放进根目录或任意子目录，再执行一次 `library sync`（或 Web 端重新扫描），文件就会被索引；`raw/`、`wiki/`、`.bobodan/` 是内部结构，不需要理解。首次导入也可以直接在 Web 的"资料库 → 导入资料"完成。

<a id="configuration"></a>

## 配置

| 配置 | 用途 |
| --- | --- |
| `~/.bobodan/provider.json` | Provider 与模型配置真相源（设置 →「AI 与模型」管理），API key 在此保存 |
| `.env` | 可选：API key 走环境变量（provider.json 中 key 留空时回退） |
| `config.yaml` | 配置 Agent、RAG、Skills、MCP 和 specialist；`llm.providers` 仅首次启动迁移用 |
| `rag.embedding_backend` | 默认为 `auto`：配好的 API provider 优先 → 否则 Ollama → 都没有则 FTS5 单独工作。API provider 用 `embedding_preset`（`siliconflow` / `dashscope` / `openai`）+ 环境变量密钥（如 `SILICONFLOW_API_KEY`），密钥不写进 `config.yaml` |
| Qdrant | 默认使用本地模式；远程 Qdrant、Ollama 和 MCP 都是可选项 |
| `BOBODAN_CONFIG` / `BOBODAN_WORKSPACE` | 指定配置文件和后端工作区 |

默认 Provider 是 `deepseek`，也可以在设置页添加任意 OpenAI 兼容供应商（含免 key 的本地 Ollama）、切换 `minimax`、`openai`、`dashscope`、`siliconflow` 或 `openrouter` 等模板，并为每个供应商配置多个模型。

<a id="data-boundaries"></a>

## 数据边界与隐私

| 数据 | 当前真相源 | 边界 |
| --- | --- | --- |
| 原始资料与 RAG | 资料库文件 + `knowledge.db`，可选 Qdrant | 原始资料是回答和练习的事实来源 |
| 知识地图 | `concept_graph.db` | 只包含已审查概念、关系和证据 |
| 个人知识与手写笔记 | 全局 personal-knowledge SQLite + 资料库 SQLite + `note_assets/` | 按全局/资料库隔离，写入需要确认边界，原图随整库备份迁移且删笔记时同步清理 |
| 练习与掌握度 | quiz / learning SQLite | 错题、掌握度和复习不依赖自然语言 memory |
| 历史 Wiki 文件 | 资料库磁盘上的旧 `wiki/`（若有） | Wiki 生成与维护已退役；磁盘旧文件只读保留且绝不参与回答或出题证据 |
| 应用数据 | `~/.bobodan`（`BOBODAN_HOME` 可覆盖） | 个人知识库、资料库注册表、用量账本；日志在 `%LOCALAPPDATA%\Bobodan\logs` |

- `.env`、数据库、会话和资料文件属于本地运行数据，不应提交到 Git。
- 旧工作区可能同时存在 `.knowledge/`、旧 JSON 索引或 Markdown memory。迁移流程会先预览、确认、校验，再归档旧数据，不会静默删除历史资料。
- 是否向云端发送内容取决于所配置的 Provider、联网研究服务、embedding 服务与显式确认的云端 OCR / 视觉识字（MCP 非桌面 Web 首发运行时）。

<a id="cli"></a>

## 命令行管理子命令

交互式终端 REPL 已随桌面化路线退役；`agent.py` 当前保留本地 Web 启动与独立资料库管理子命令：

```powershell
# 启动单进程本地 Web
python agent.py web [--host 127.0.0.1] [--port 8000] [--no-browser]

# 管理独立资料库
python agent.py library init <path> [--name "我的学习库"]
python agent.py library init --default
python agent.py library sync <path>
python agent.py library list
```

<a id="project-structure"></a>

## 项目结构

<details>
<summary><strong>展开目录说明</strong></summary>

```text
agent.py             启动入口（web / library 子命令）
agents/              specialist Agent 配置、prompt 与运行
cli/                 本地 Web 启动与独立资料库管理命令
core/                AgentLoop、Session、SQLite、Skills、KV 缓存与压缩
providers/           LLM Provider、多模态能力检测与统一错误契约
rag/                 多格式解析（含图检测）、切分、DeepSeek OCR、SQLite/Qdrant 检索与引用
graph/               已审查概念图谱 SQLite 与概念提取器（extractor.py）
knowledge/           资料库路径、清单、文档与导入报告
memory/              个人知识存储、note_assets 手写原图附件与旧记忆只读适配
note/                开发与测试用 Obsidian vault 样例（不是用户资料）
quiz/ learning/      出题、题库、批改、掌握度与间隔复习
service/             统一业务服务层（含 note_import_service、backup_service 等）
web/backend/         FastAPI 路由、SSE 和错误信封
web/frontend/        React 19 + TypeScript + Vite 界面（含离线 KaTeX）
research/            联网搜索、来源读取和快照
mcp_client/          可选 MCP 连接与工具目录（非当前桌面 Web 首发运行时）
obsidian/            Obsidian 资料解析与同步适配
skills/              按需只读加载的学习 Skill
tools/               Agent 工具（检索、出题、题库、load_skill、ask_user 等）
scripts/             开发与门禁脚本（quality.ps1、check_architecture.py 等）
tests/               Python 测试
docs/                产品指南、设计规范和专项设计
```

</details>

<a id="verification"></a>

## 验证

```powershell
# Full local quality gate (Ruff, architecture boundaries, pytest,
# frontend lint/typecheck/Vitest/build)
.\scripts\quality.ps1

# Slow browser gate
Set-Location web\frontend
npm run test:e2e
```

开发模式使用 Vite + FastAPI 两个进程；发布模式使用 `python agent.py web` 启动单进程本地 Web。Windows 桌面安装包尚未完成，移动端不是本项目当前发布验收目标。

<a id="docs"></a>

## 文档

- [文档索引](docs/README.md)（唯一文档入口）
- [执行路线图](docs/ROADMAP.md)
- [项目主指南](docs/PROJECT_GUIDE.md)
- [界面设计规范](docs/DESIGN.md)
- [RAG 设计](docs/rag_design.md)
- [隐私与数据边界](PRIVACY.md)
- [MCP 使用说明](docs/MCP.md)
- [Skills 说明](docs/tools/skills.md)
- [更新日志](CHANGELOG.md)

<p align="right"><a href="#readme-top">返回顶部</a></p>
