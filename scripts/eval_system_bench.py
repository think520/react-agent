"""Exp 4: System Engineering Benchmarks & Controlled Multi-Turn KV Cache.

Three sub-benchmarks:
- 4A: Controlled Multi-Turn KV Prefix Cache (Real DeepSeek API, budget-capped)
      10 independent study conversations x 5 turns each:
        Group A (Bobodan Stable Prefix): static system prompt + deterministic sorted
          tool schemas + dynamic turn context separated into the user message.
        Group B (Naive Unstable Prefix): dynamic per-turn timestamp/request metadata
          prepended into the system prompt + unsorted tool schemas.
- 4B: True Streaming TTFT vs Buffered TTFT (Real DeepSeek API, 10 prompts)
      Measures time to first yielded content token (complete_stream) vs time to
      complete response (pre-C1 buffered behavior).
- 4C: Offline SQLite FTS5 Scale Curve (100 -> 50,000 chunks)
      Isolated temporary KBSQLiteStore DBs with realistic Chinese+English technical
      chunks, measuring ingest time, DB/WAL size, P50/P95/P99 search_fts5 latency
      (unfiltered & Wave C3 pushed-down document_ids filter), and RSS delta.
"""

from __future__ import annotations

import argparse
import csv
import gc
import json
import os
import random
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts._eval_common import load_eval_provider  # noqa: E402
from knowledge.paths import knowledge_path  # noqa: E402
from rag.sqlite_store import KBSQLiteStore  # noqa: E402

# Realistic Bobodan-style static system prompt (~900+ tokens with tools) so prefix caching triggers cleanly.
STATIC_SYSTEM_PROMPT = """你是波波蛋（Bobodan），一个本地优先、以证据为依据的个人学习助手。
请严格遵守以下教学与引用规范：
1. 事实来源优先级：所有知识性回答、练习出题与概念解析必须优先引用当前资料库的原始文档证据（标注来源文件名与章节）。历史摘要、概念卡片或模型记忆不得冒充原文证据。
2. 资料库隔离边界：每次检索都必须限定在当前 library 上下文内，严禁跨库引用资料、错题记录或学习事件。
3. 诚实拒答原则：如果当前资料库没有足够证据支持某个结论，必须明确说明「当前资料库未覆盖该内容」，不得编造来源、页码或数据。
4. 教学脚手架策略：
   - 解释新概念时先给出直觉类比，再给出严格定义，最后配合一个最小可运行示例或反例。
   - 对容易混淆的概念（如 Dijkstra 与 Bellman-Ford、RAG 与微调、SM-2 与固定间隔、SQLite WAL 与 rollback journal），主动用对比表指出适用前提与失效边界。
   - 当学习者表达模糊困惑时，先定位前置概念缺口，再分步拆解，每次只推进一个小目标。
5. 输出格式要求：
   - 使用简洁清晰的 Markdown 结构，保留关键术语的英文原名。
   - 代码块需标注语言并保证核心逻辑完整。
   - 避免冗余寒暄，直接进入核心解答。
   - 如涉及公式或复杂度，使用清晰可读的表达。
6. 测验与反馈规范：
   - 批改简答题时区分 correct / partial / incorrect 三态，指出已答对的核心要点和缺失的关键条件。
   - 错题复盘时给出可执行的复习建议与回溯检查点。
7. 安全与隐私规范：
   - 不得擅自修改、移动或删除用户的原始资料文件。
   - 所有移动或重命名操作必须等待用户明确确认并提供一键撤销能力。
   - 不得在回答或日志中回显 API 密钥、环境变量值或敏感配置信息。
8. 工具使用策略：
   - 需要查证资料库原文时调用 rag_search；需要定位某篇文档全文时调用 document_read；
   - 需要记录复习结果或查询薄弱概念时调用 learning_status 或 record_quiz_result；
   - 调用工具前先判断信息是否已经足够，避免不必要的重复检索。
""".strip()

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "rag_search",
            "description": "Search the current learning library using hybrid BM25 FTS5 and vector retrieval with optional document_ids pushdown filter.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Natural language or keyword query."},
                    "top_k": {"type": "integer", "description": "Number of chunks to return (1-20)."},
                    "mode": {"type": "string", "enum": ["hybrid", "fts_only", "directory", "directory_grep"]},
                    "document_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "document_read",
            "description": "Read a specific document or chunk window from the current library by document_id or relative source path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {"type": "string"},
                    "source": {"type": "string"},
                    "offset": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["source"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "learning_status",
            "description": "Query due review concepts, weighted mastery scores, and derived mastery status for the active library.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer"},
                    "status_filter": {"type": "string", "enum": ["all", "due", "needs_review", "learning", "mastered"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_quiz_result",
            "description": "Record a graded quiz attempt (correct/partial/incorrect) and update SM-2 schedule with same-day cooldown protection.",
            "parameters": {
                "type": "object",
                "properties": {
                    "concept": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["correct", "partial", "incorrect"]},
                    "evidence_key": {"type": "string"},
                },
                "required": ["concept", "verdict"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_library_docs",
            "description": "List indexed documents in the current library with file types, titles, and chunk counts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "course": {"type": "string"},
                    "file_ext": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_practice_quiz",
            "description": "Generate source-bound practice questions for a specified topic from verified library chunks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "count": {"type": "integer"},
                    "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                },
                "required": ["topic"],
            },
        },
    },
]

SORTED_TOOLS = sorted(TOOL_SCHEMAS, key=lambda t: t["function"]["name"])

STUDY_CONVERSATIONS: list[list[str]] = [
    [
        "请一句话解释 RAG 和微调最核心的区别。",
        "如果公司政策每周更新，我应该优先选哪一个？原因是什么？",
        "那 RAG 回答时怎么降低模型胡编的概率？",
        "请给出一个 3 步检查清单来排查 RAG 召回漏掉答案的问题。",
        "用一句话总结本轮讨论的核心选型原则。",
    ],
    [
        "Dijkstra 算法为什么要求边权非负？",
        "如果图里有负权边，举一个最小反例说明它会出错。",
        "遇到负权边应该换什么算法？时间复杂度是多少？",
        "使用优先队列优化的 Dijkstra 时间复杂度怎么表达？",
        "用两句话帮我复习 Dijkstra 的适用边界。",
    ],
    [
        "SQLite 为什么要开启 WAL 模式？",
        "WAL 模式下读写并发会有什么改善？",
        "为什么多进程共享同一份本地向量库文件会锁冲突？",
        "什么是 FTS5 倒排索引的 BM25 评分？",
        "用一句话总结本地知识库用 SQLite + FTS5 的优势。",
    ],
    [
        "什么是 RRF（Reciprocal Rank Fusion）融合？",
        "公式里的平滑常数 k=60 起什么作用？",
        "向量检索和关键词检索各自擅长哪类查询？",
        "如果把向量权重从 1.0 调到 0.6，对召回行为有什么影响？",
        "给我一个判断混合检索是否值得保留的量化指标。",
    ],
    [
        "SM-2 间隔重复算法核心维护哪几个状态变量？",
        "为什么同日重复答对要加冷却锁？",
        "答对一次就标记已掌握，为什么会导致虚高掌握率？",
        "考前冲刺封顶对 next_review 做了什么约束？",
        "用一句话总结 partial 判定对调度间隔的处理方式。",
    ],
    [
        "LangGraph 里的 State、Node、Edge 各自承担什么职责？",
        "普通边和条件边有什么区别？",
        "长任务中途失败，Checkpoint 机制怎么帮助恢复？",
        "多智能体协作和单一更强模型相比有哪些工程权衡？",
        "用一句话概括什么时候该从简单链升级到状态图。",
    ],
    [
        "MCP 协议主要解决什么问题？",
        "它和普通的 Function Calling / Tools 有什么层次区别？",
        "把工具协议标准化对不同 AI 客户端有什么好处？",
        "接入外部工具时最需要注意哪两类安全边界？",
        "用一句话解释 MCP 对生态复用的意义。",
    ],
    [
        "大模型应用里 KV Prefix Cache 为什么能省钱又降延迟？",
        "为什么把时间戳写进 system prompt 会破坏缓存命中？",
        "工具定义列表不排序会带来什么缓存问题？",
        "动态上下文应该放在哪条消息里更合适？",
        "总结两条工程上提升缓存命中率的实践建议。",
    ],
    [
        "流式输出（SSE）为什么能大幅降低首字延迟 TTFT？",
        "流式输出中途失败时，为什么不能从头静默重试？",
        "前端展示时怎么处理尚未闭合的 Markdown 代码块？",
        "为什么流式渲染依然要保留服务端完整消息持久化？",
        "用一句话说明真流式和缓冲后一次性吐字的用户体感差异。",
    ],
    [
        "提示词工程里 Few-Shot 和结构化输出解析器怎么配合？",
        "JSON 字段解析失败时，系统应该怎么兜底？",
        "简答题三态批改为什么比二元对错更适合学习系统？",
        "如何衡量批改器是否过宽或过严？",
        "用一句话总结评测集里关键词型与换述型查询的区别。",
    ],
]

TTFT_PROMPTS = [
    "请用 4 点简洁说明 RAG 系统中文档切块（chunking）大小与重叠（overlap）对召回率和上下文噪声的权衡。",
    "请对比 SQLite WAL 模式和传统 rollback journal 在读写并发、崩溃恢复与文件数量上的差异。",
    "请解释 RRF 融合算法的核心公式、参数 k=60 的作用，以及为什么它不需要对 BM25 和余弦相似度做归一化。",
    "请用清晰步骤说明 Dijkstra 算法为什么不能处理负权边，并给出一个 3 节点的最小反例。",
    "请说明 LLM 多轮对话中 KV Prefix Cache 的命中条件，以及为什么动态元数据会造成缓存失效。",
    "请解释间隔重复中 SM-2 与 FSRS 的核心建模差异，各给出 2 个优缺点。",
    "请说明大模型应用开发里 MCP 协议与传统 Tools / Function Calling 的边界和协同方式。",
    "请概括 LangGraph 中 State、Reducer、Node、Conditional Edge 与 Checkpoint 的协作关系。",
    "请说明简答题三态批改（correct / partial / incorrect）如何计算 Macro-F1、过宽误判率与过严误判率。",
    "请给出 5 条面向本地知识库助手（Local-first AI Tutor）的工程防回归测试设计原则。",
]


# DeepSeek-V3/Flash approximate reference pricing (USD per 1M tokens) for cost illustration
PRICE_CACHE_HIT_PER_M = 0.07
PRICE_CACHE_MISS_PER_M = 0.27
PRICE_OUTPUT_PER_M = 1.10


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return s[idx]


def _rss_mb() -> float:
    """Best-effort current process RSS in MB on Windows/POSIX."""
    try:
        import psutil  # type: ignore
        return psutil.Process(os.getpid()).memory_info().rss / (1024.0 * 1024.0)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize / (1024.0 * 1024.0)
        except Exception:
            pass
    return 0.0


def _expand_conversation_turns(base_turns: list[str], turns: int) -> list[str]:
    target = max(1, int(turns))
    if target <= len(base_turns):
        return list(base_turns[:target])
    extra_followups = [
        "请进一步给出一个容易出错的边界条件反例。",
        "用一句话把刚才的核心结论和常见误区对比总结。",
        "如果把它用在工程生产环境里，最先要监控哪个指标？",
        "请出一道简短的自测追问来检验我是否真的理解了。",
        "把本节知识点压缩成 3 条考前速记清单。",
    ]
    out = list(base_turns)
    idx = 0
    while len(out) < target:
        out.append(extra_followups[idx % len(extra_followups)])
        idx += 1
    return out


def run_4a_kv_cache(provider_name: str = "deepseek", max_calls: int = 120, turns_per_conv: int = 5) -> dict[str, Any]:
    provider, meta = load_eval_provider(provider_name=provider_name, max_calls=max_calls)
    rng = random.Random(2026)

    records: list[dict[str, Any]] = []
    for group in ("stable_bobodan", "unstable_naive"):
        for conv_idx, base_turns in enumerate(STUDY_CONVERSATIONS):
            turns = _expand_conversation_turns(base_turns, turns_per_conv)
            history: list[dict[str, str]] = []
            for turn_idx, user_q in enumerate(turns, 1):
                turn_ctx = (
                    f"[turn_context conv={conv_idx + 1} turn={turn_idx} "
                    f"ts={datetime.now(timezone.utc).isoformat()} library=note_vault]"
                )
                if group == "stable_bobodan":
                    sys_msg = STATIC_SYSTEM_PROMPT
                    user_msg = f"{turn_ctx}\n\n{user_q}"
                    tools = SORTED_TOOLS
                else:
                    # Naive: dynamic metadata prepended to system prompt + shuffled tool order every turn
                    sys_msg = f"{turn_ctx}\n\n{STATIC_SYSTEM_PROMPT}"
                    user_msg = user_q
                    tools = list(TOOL_SCHEMAS)
                    rng.shuffle(tools)

                messages: list[dict[str, str]] = [{"role": "system", "content": sys_msg}]
                messages.extend(history)
                messages.append({"role": "user", "content": user_msg})

                t0 = time.monotonic()
                resp = provider.complete(
                    messages,
                    tools=tools,
                )
                latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
                usage = getattr(resp, "usage", None) or {}
                in_tok = int(usage.get("input_tokens") or 0)
                out_tok = int(usage.get("output_tokens") or 0)
                c_read = int(usage.get("cache_read_tokens") or 0)
                c_miss = int(usage.get("cache_miss_tokens") or max(0, in_tok - c_read))
                denom = c_read + c_miss
                hit_rate = (c_read / denom) if denom > 0 else 0.0
                est_cost = (
                    c_read * PRICE_CACHE_HIT_PER_M
                    + c_miss * PRICE_CACHE_MISS_PER_M
                    + out_tok * PRICE_OUTPUT_PER_M
                ) / 1_000_000.0

                records.append({
                    "group": group,
                    "conv": conv_idx + 1,
                    "turn": turn_idx,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "cache_read_tokens": c_read,
                    "cache_miss_tokens": c_miss,
                    "cache_hit_rate": round(hit_rate, 4),
                    "latency_ms": latency_ms,
                    "est_cost_usd": round(est_cost, 6),
                })

                reply = str(getattr(resp, "content", "") or "").strip()[:300]
                history.append({"role": "user", "content": user_msg})
                history.append({"role": "assistant", "content": reply or "已收到。"})

    summary_groups: dict[str, Any] = {}
    for group in ("stable_bobodan", "unstable_naive"):
        rows = [r for r in records if r["group"] == group]
        tot_read = sum(r["cache_read_tokens"] for r in rows)
        tot_miss = sum(r["cache_miss_tokens"] for r in rows)
        tot_in = sum(r["input_tokens"] for r in rows)
        tot_out = sum(r["output_tokens"] for r in rows)
        tot_cost = sum(r["est_cost_usd"] for r in rows)
        by_turn: dict[str, Any] = {}
        for t in range(1, max(1, int(turns_per_conv)) + 1):
            trows = [r for r in rows if r["turn"] == t]
            tr = sum(r["cache_read_tokens"] for r in trows)
            tm = sum(r["cache_miss_tokens"] for r in trows)
            by_turn[f"turn_{t}"] = {
                "calls": len(trows),
                "cache_read_tokens": tr,
                "cache_miss_tokens": tm,
                "cache_hit_rate": round(tr / (tr + tm), 4) if (tr + tm) > 0 else 0.0,
                "avg_latency_ms": round(statistics.mean(r["latency_ms"] for r in trows), 1),
            }
        summary_groups[group] = {
            "calls": len(rows),
            "input_tokens": tot_in,
            "output_tokens": tot_out,
            "cache_read_tokens": tot_read,
            "cache_miss_tokens": tot_miss,
            "cache_hit_rate": round(tot_read / (tot_read + tot_miss), 4) if (tot_read + tot_miss) > 0 else 0.0,
            "total_est_cost_usd": round(tot_cost, 6),
            "avg_latency_ms": round(statistics.mean(r["latency_ms"] for r in rows), 1),
            "p95_latency_ms": round(_pct([r["latency_ms"] for r in rows], 95), 1),
            "by_turn": by_turn,
        }

    return {
        "meta": meta,
        "usage": provider.usage_summary(),
        "groups": summary_groups,
        "per_call": records,
    }


def run_4b_streaming_ttft(provider_name: str = "deepseek", max_calls: int = 20) -> dict[str, Any]:
    provider, meta = load_eval_provider(provider_name=provider_name, max_calls=max_calls)
    rows: list[dict[str, Any]] = []
    for idx, prompt in enumerate(TTFT_PROMPTS, 1):
        messages = [
            {"role": "system", "content": STATIC_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        t0 = time.monotonic()
        ttft_s: float | None = None
        chars = 0
        for chunk in provider.complete_stream(messages):
            text = str(getattr(chunk, "content_delta", "") or getattr(chunk, "content", "") or "")
            if text:
                if ttft_s is None:
                    ttft_s = time.monotonic() - t0
                chars += len(text)
        total_s = time.monotonic() - t0
        if ttft_s is None:
            ttft_s = total_s
        red = (total_s - ttft_s) / total_s if total_s > 0 else 0.0
        rows.append({
            "prompt_idx": idx,
            "ttft_ms": round(ttft_s * 1000.0, 1),
            "buffered_total_ms": round(total_s * 1000.0, 1),
            "ttft_reduction_pct": round(red * 100.0, 2),
            "output_chars": chars,
        })

    ttfts = [r["ttft_ms"] for r in rows]
    totals = [r["buffered_total_ms"] for r in rows]
    reds = [r["ttft_reduction_pct"] for r in rows]
    return {
        "meta": meta,
        "usage": provider.usage_summary(),
        "summary": {
            "prompts": len(rows),
            "ttft_median_ms": round(statistics.median(ttfts), 1),
            "ttft_p95_ms": round(_pct(ttfts, 95), 1),
            "buffered_median_ms": round(statistics.median(totals), 1),
            "buffered_p95_ms": round(_pct(totals, 95), 1),
            "median_ttft_reduction_pct": round(statistics.median(reds), 2),
            "mean_ttft_reduction_pct": round(statistics.mean(reds), 2),
        },
        "per_prompt": rows,
    }


def _generate_chunk_text(idx: int, rng: random.Random) -> tuple[str, str, str]:
    topics = [
        ("RAG检索增强生成", "RAG", "将用户查询转化为稠密向量与 FTS5 BM25 关键词查询，通过 RRF (k=60) 融合召回证据片段。"),
        ("Dijkstra最短路径", "Graph", "在非负权有向图中维护最小优先队列，每次弹出距离源点最近的未确定节点并执行边松弛操作。"),
        ("SQLite WAL并发控制", "Storage", "Write-Ahead Logging 将修改追加到独立 WAL 日志文件中，实现读写互不阻塞并支持原子提交与崩溃恢复。"),
        ("SM-2间隔重复调度", "Learning", "根据连续答对次数、易度因子 ease_factor 和同日冷却锁动态调整下一次复习间隔 next_review。"),
        ("LangGraph状态图", "Agent", "通过 StateGraph 定义共享状态 Schema、Node 执行单元与 Conditional Edge 条件跳转实现循环工作流。"),
        ("KV Prefix Cache优化", "Systems", "保持静态系统提示词与字典序排列的工具 Schema，将动态时间戳移入 user 消息以提升前缀缓存命中率。"),
        ("MCP模型上下文协议", "Protocol", "统一外部工具、资源与提示词模板的发现和调用契约，降低跨客户端集成复杂度。"),
        ("简答题三态批改", "Evaluation", "区分 correct、partial、incorrect 三种判定结果，利用 Macro-F1、过宽误判率与过严误判率评估批改质量。"),
    ]
    title, course, base = topics[idx % len(topics)]
    noise_terms = ["VectorStore", "Qdrant", "Embedding", "Tokenizer", "Checkpoint", "Reducer", "Latency", "P95", "Index", "Schema"]
    picked = " ".join(rng.sample(noise_terms, 3))
    text = (
        f"## {title}（模块 {idx % 100}）\n"
        f"{base} 第 {idx} 号技术笔记补充了关于 {picked} 的工程实现细节、边界条件与常见排障步骤。"
        f"当语料规模扩展到数万分块时，索引下推（filter pushdown）能显著减少无效候选扫描并保持低延迟。\n"
        f"相关代码标签：chunk_ref_{idx}, course_{course}, metric_bm25_{idx % 50}."
    )
    return title, course, text


def run_4c_scale_curve(
    scales: tuple[int, ...] = (100, 1000, 5000, 10000, 25000, 50000),
    queries_per_scale: int = 40,
) -> list[dict[str, Any]]:
    rng = random.Random(42)
    sample_queries = [
        "RAG FTS5 RRF 融合",
        "Dijkstra 优先队列 松弛",
        "SQLite WAL 读写并发",
        "SM-2 冷却锁 next_review",
        "LangGraph StateGraph 条件边",
        "KV Prefix Cache 缓存命中率",
        "MCP 协议 工具契约",
        "三态批改 Macro-F1 过宽误判",
    ]
    rows: list[dict[str, Any]] = []

    for n_chunks in scales:
        gc.collect()
        rss_before = _rss_mb()
        with tempfile.TemporaryDirectory(prefix=f"bobodan_scale_{n_chunks}_", ignore_cleanup_errors=True) as tmp:
            store = KBSQLiteStore(tmp, check_same_thread=False)
            store.init_db()
            n_docs = max(10, n_chunks // 25)
            all_doc_ids = [f"doc_{d:05d}" for d in range(n_docs)]
            filter_doc_ids = all_doc_ids[: max(1, n_docs // 10)]  # 10% subset for pushdown test

            t_ingest_0 = time.monotonic()
            # Insert docs
            for d_idx, doc_id in enumerate(all_doc_ids):
                title, course, _ = _generate_chunk_text(d_idx, rng)
                store.upsert_document(
                    document_id=doc_id,
                    source=f"course/{course}/doc_{d_idx:05d}.md",
                    content_hash=f"hash_{d_idx}",
                    title=f"{title}_{d_idx}",
                    course=course,
                )
            # Insert chunks in batches of 1000
            batch: list[dict[str, Any]] = []
            for i in range(n_chunks):
                doc_id = all_doc_ids[i % n_docs]
                title, course, text = _generate_chunk_text(i, rng)
                batch.append({
                    "id": f"chk_{i:06d}",
                    "document_id": doc_id,
                    "source": f"course/{course}/doc_{i % n_docs:05d}.md",
                    "chunk_index": i // n_docs,
                    "text": text,
                    "title": f"{title}_{i % n_docs}",
                    "course": course,
                    "heading_text": f"{title}（模块 {i % 100}）",
                })
                if len(batch) >= 1000:
                    store.insert_chunks(batch)
                    batch.clear()
            if batch:
                store.insert_chunks(batch)
            ingest_s = time.monotonic() - t_ingest_0

            # Measure file sizes
            db_path = Path(knowledge_path(tmp, "knowledge.db"))
            wal_path = Path(str(db_path) + "-wal")
            db_mb = db_path.stat().st_size / (1024.0 * 1024.0) if db_path.exists() else 0.0
            wal_mb = wal_path.stat().st_size / (1024.0 * 1024.0) if wal_path.exists() else 0.0

            # Warmup
            _ = store.search_fts5(sample_queries[0], top_k=30)

            unfiltered_ms: list[float] = []
            filtered_ms: list[float] = []
            for q_idx in range(queries_per_scale):
                q = sample_queries[q_idx % len(sample_queries)]
                t0 = time.monotonic()
                _ = store.search_fts5(q, top_k=30)
                unfiltered_ms.append((time.monotonic() - t0) * 1000.0)

                t1 = time.monotonic()
                _ = store.search_fts5(q, top_k=30, document_ids=filter_doc_ids)
                filtered_ms.append((time.monotonic() - t1) * 1000.0)

            rss_after = _rss_mb()
            store.close()

        row = {
            "chunks": n_chunks,
            "docs": n_docs,
            "ingest_s": round(ingest_s, 3),
            "db_mb": round(db_mb, 3),
            "wal_mb": round(wal_mb, 3),
            "rss_delta_mb": round(max(0.0, rss_after - rss_before), 2),
            "fts_p50_ms": round(_pct(unfiltered_ms, 50), 2),
            "fts_p95_ms": round(_pct(unfiltered_ms, 95), 2),
            "fts_p99_ms": round(_pct(unfiltered_ms, 99), 2),
            "fts_filtered_p50_ms": round(_pct(filtered_ms, 50), 2),
            "fts_filtered_p95_ms": round(_pct(filtered_ms, 95), 2),
            "fts_filtered_p99_ms": round(_pct(filtered_ms, 99), 2),
        }
        rows.append(row)
        print(
            f"[4C] chunks={n_chunks:>6} ingest={row['ingest_s']:>6.2f}s "
            f"db={row['db_mb']:>6.2f}MB p50={row['fts_p50_ms']:>5.2f}ms "
            f"p95={row['fts_p95_ms']:>5.2f}ms filtered_p95={row['fts_filtered_p95_ms']:>5.2f}ms"
        )
    return rows


def _write_markdown(payload: dict[str, Any], path: Path) -> None:
    lines = ["# Exp 4: 系统工程基准与受控多轮 KV Cache 评测", ""]

    kv = payload.get("exp4a_kv_cache")
    if kv:
        ga = kv["groups"]["stable_bobodan"]
        gb = kv["groups"]["unstable_naive"]
        delta_cost = ((gb["total_est_cost_usd"] - ga["total_est_cost_usd"]) / gb["total_est_cost_usd"]) * 100 if gb["total_est_cost_usd"] else 0.0
        lines.extend([
            "## 4A. 受控多轮 KV Prefix Cache（DeepSeek API，10 对话 × 5 轮 × 2 组）",
            "",
            "| 组别 | 调用数 | Input Tokens | Cache Read | Cache Miss | 缓存命中率 | 预估成本(USD) | 平均延迟(ms) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
            f"| Bobodan 稳定前缀 (Group A) | {ga['calls']} | {ga['input_tokens']} | {ga['cache_read_tokens']} | {ga['cache_miss_tokens']} | **{ga['cache_hit_rate']:.1%}** | ${ga['total_est_cost_usd']:.5f} | {ga['avg_latency_ms']} |",
            f"| 朴素不稳定前缀 (Group B) | {gb['calls']} | {gb['input_tokens']} | {gb['cache_read_tokens']} | {gb['cache_miss_tokens']} | {gb['cache_hit_rate']:.1%} | ${gb['total_est_cost_usd']:.5f} | {gb['avg_latency_ms']} |",
            "",
            f"> 预估成本下降：**{delta_cost:.1f}%**（按参考单价 hit=${PRICE_CACHE_HIT_PER_M}/M, miss=${PRICE_CACHE_MISS_PER_M}/M, out=${PRICE_OUTPUT_PER_M}/M 计算）",
            "",
            "### 分轮次缓存命中率",
            "",
            "| 轮次 | Group A 命中率 | Group B 命中率 |",
            "|---|---:|---:|",
        ])
        for t in range(1, 6):
            k = f"turn_{t}"
            lines.append(
                f"| Turn {t} | {ga['by_turn'][k]['cache_hit_rate']:.1%} | {gb['by_turn'][k]['cache_hit_rate']:.1%} |"
            )
        lines.append("")

    ttft = payload.get("exp4b_streaming_ttft")
    if ttft:
        s = ttft["summary"]
        lines.extend([
            "## 4B. 真流式 TTFT vs 缓冲后一次性输出（DeepSeek API，10 提示词）",
            "",
            "| 指标 | 数值 |",
            "|---|---:|",
            f"| 流式 TTFT 中位数 / P95 | {s['ttft_median_ms']} ms / {s['ttft_p95_ms']} ms |",
            f"| 缓冲完整输出耗时中位数 / P95 | {s['buffered_median_ms']} ms / {s['buffered_p95_ms']} ms |",
            f"| **TTFT 下降幅度（中位数 / 均值）** | **{s['median_ttft_reduction_pct']:.1f}% / {s['mean_ttft_reduction_pct']:.1f}%** |",
            "",
        ])

    scale = payload.get("exp4c_scale_curve")
    if scale:
        lines.extend([
            "## 4C. SQLite FTS5 扩展曲线（100 → 50,000 分块，纯本地离线）",
            "",
            "| 分块数 | 文档数 | 入库耗时(s) | DB 大小(MB) | WAL(MB) | RSS 增量(MB) | 无过滤 P50/P95/P99(ms) | 过滤下推 P50/P95/P99(ms) |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for r in scale:
            lines.append(
                f"| {r['chunks']} | {r['docs']} | {r['ingest_s']} | {r['db_mb']} | {r['wal_mb']} | {r['rss_delta_mb']} | "
                f"{r['fts_p50_ms']} / {r['fts_p95_ms']} / {r['fts_p99_ms']} | "
                f"{r['fts_filtered_p50_ms']} / {r['fts_filtered_p95_ms']} / {r['fts_filtered_p99_ms']} |"
            )
        lines.append("")

    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Exp 4 System Benchmarks")
    parser.add_argument("--out-dir", default="thesis/eval_results/t1")
    parser.add_argument("--provider", default="deepseek")
    parser.add_argument("--max-calls", type=int, default=120)
    parser.add_argument("--turns", type=int, default=5, help="Turns per conversation for 4A KV cache benchmark.")
    parser.add_argument("--skip-llm", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {}
    if not args.skip_llm:
        print(f"[4A] Running controlled multi-turn KV prefix cache benchmark (turns={args.turns})...")
        payload["exp4a_kv_cache"] = run_4a_kv_cache(
            provider_name=args.provider, max_calls=args.max_calls, turns_per_conv=args.turns,
        )
        print("[4B] Running streaming TTFT vs buffered benchmark...")
        payload["exp4b_streaming_ttft"] = run_4b_streaming_ttft(provider_name=args.provider, max_calls=20)

    print("[4C] Running SQLite FTS5 scale curve (100 -> 50,000 chunks)...")
    scale_rows = run_4c_scale_curve()
    payload["exp4c_scale_curve"] = scale_rows

    json_path = out_dir / "exp4_system_bench.json"
    csv_path = out_dir / "exp4_scale_curve.csv"
    md_path = out_dir / "exp4_system_bench.md"

    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(scale_rows[0].keys()))
        writer.writeheader()
        writer.writerows(scale_rows)
    _write_markdown(payload, md_path)

    print(f"Saved {json_path}, {csv_path}, and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
