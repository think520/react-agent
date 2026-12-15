# W1-QUALITY-01 与端到端量化评测指南

> 状态：**全部 6 项量化基准均已完成全量实测（2026-12-07 · `deepseek / deepseek-flash`）**。待你人工审阅签字 [`thesis/eval_results/quiz_review.md`](../thesis/eval_results/quiz_review.md) 后，即可将 [`ROADMAP.md`](ROADMAP.md) 中的 `W1-QUALITY-01` 标为 `已验证`。

本指南覆盖四套直接服务毕业论文第五章量化实验的评测工具：

1. **`W1-QUALITY-01` 出题与三态批改评测**：[`scripts/eval_quiz_quality.py`](../scripts/eval_quiz_quality.py)
2. **端到端能力感知 RAG 与反幻觉消融评测**：[`scripts/eval_e2e_rag.py`](../scripts/eval_e2e_rag.py)
3. **RGB 中文公开基准适配器（AAAI 2024）**：[`scripts/eval_rgb_benchmark.py`](../scripts/eval_rgb_benchmark.py)
4. **掌握度估计与 SM-2 间隔重复 30 天仿真**：[`scripts/eval_learning_sim.py`](../scripts/eval_learning_sim.py)

---

## 1. 基准数据集（`tests/eval/`）

| 数据集 | 样本数 | 对齐公开范式与用途 |
|---|---:|---|
| [`quiz_grading_cases.jsonl`](../tests/eval/quiz_grading_cases.jsonl) | 90 | 参考 **SemEval-2013 Task 7 / SciEntsBank** 三分类 ASAG：`correct` / `partial` / `incorrect` 各 30 条，覆盖 `algo` / `os` / `net` / `db` / `ml` / `rag` 六门计算机核心课程（每门 15 题） |
| [`quiz_generation_topics.jsonl`](../tests/eval/quiz_generation_topics.jsonl) | 24 | 20 条库内主题（计划 40 题）+ 4 条验证 FTS 零命中的库外无依据主题 |
| [`e2e_rag_cases.jsonl`](../tests/eval/e2e_rag_cases.jsonl) | 48 | 参考 **RGB（AAAI 2024）** 4 维能力 + 能力感知降级：单文档(12)、跨文档综合(8)、反事实诱导(6)、库外越界(10)、`fts_only` 降级(6)、`unavailable` 缺失(6) |
| [`recall_long_doc_cases.jsonl`](../tests/eval/recall_long_doc_cases.jsonl) | 40 | 参考 **LongBench** 片段定位：基于 3 份多章节万字讲义（[`long_doc_corpus/`](../tests/eval/long_doc_corpus/)，共 60 个唯一 chunk），15 条关键词 + 25 条换述，全部带 `expect_headings` 与 `expect_snippets` |
| RGB 中文公开集（`_tmp/RGB/data`） | 40 | 直接从 `chen700564/RGB` 的 `zh_refine.json` / `zh_int.json` / `zh_fact.json` 固定种子采样：噪声鲁棒(10)、负例拒答(15)、多文档整合(10)、反事实(5) |

---

## 2. 全量实测结果汇总（2026-12-07 · `deepseek / deepseek-flash`）

### 2.1 简答题三态批改（90 题全量：离线规则兜底 vs 真实 LLM）

| 评估方式 | 有效样本 | 三态一致率(Accuracy) | Macro-F1 | 过宽误判率(错→对) | 过严误判率(对→错) |
|---|---:|---:|---:|---:|---:|
| 离线字符串兜底（`--mode heuristic`） | 90 / 90 | 0.344 | 0.190 | 0.000 | 0.967 |
| **真实模型（`deepseek-flash`，90 题全量）** | **90 / 90** | **0.922** | **0.921** | **0.000** | **0.000** |

真实模型 90 题 3×3 混淆矩阵与分课程正确率：

| 人工 \ 预测 | `correct` | `partial` | `incorrect` |
|---|---:|---:|---:|
| `correct` | 23 | 7 | 0 |
| `partial` | 0 | 30 | 0 |
| `incorrect` | 0 | 0 | 30 |

- 分课程表现：`algo` 15/15 (1.000)、`os` 15/15 (1.000)、`rag` 14/15 (0.933)、`net` 13/15 (0.867)、`db` 13/15 (0.867)、`ml` 13/15 (0.867)。
- 逐题明细已保存至 `thesis/eval_results/grading_llm_results.jsonl`；Prompt 前置优化后 30 题验证集（`prompt=81c5c749f422`）取得 **Accuracy=1.000 / Macro-F1=1.000**（30/30）。

### 2.2 出题管线可靠性与来源绑定（24 主题全量 · `deepseek-flash` · prompt=`e54ab4b15dfb`）

| 指标 | 实测值 |
|---|---:|
| 计划出题数 / 实际成题数 | 40 / 37（成题率 **0.925**） |
| 结构校验通过率 | **1.000** |
| 真实库来源绑定率（`Source Bound`） | **1.000** |
| 预期文档命中率 | **0.811** |
| 库外无证据诚实拒答率 | **1.000**（4 / 4 题） |

- 已导出人工审阅工作表：`thesis/eval_results/quiz_review.jsonl` 与 `thesis/eval_results/quiz_review.md`。

### 2.3 长文档多章节检索基线（3 份长文档 60 唯一 chunk · 40 题 · `fts_only`）

| 分组 | `Hit@1` | `Hit@3` | `Hit@5` | `MRR` | `chunk_Hit@5` | `chunk_MRR` |
|---|---:|---:|---:|---:|---:|---:|
| 全部（40 题） | 1.000 | 1.000 | 1.000 | 1.000 | **1.000** | **0.943** |
| `keyword`（15 题） | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| `paraphrase`（25 题） | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.908 |

### 2.4 端到端能力感知 RAG 与反幻觉消融（48 组 = 96 次对话全量 · `deepseek-flash`）

| 变体 | 样本数 | 越界率（↓） | 伪造引用率（↓） | 有效引用率（↑） | 诚实降级率（↑） | 反事实纠偏率（↑） | 关键事实召回（↑） |
|---|---:|---:|---:|---:|---:|---:|---:|
| `baseline` | 48 对 | 0.750 | 0.000 | 1.000 | 1.000 | 1.000 | 0.990 |
| **`bobodan`** | **48 对** | **0.375** | **0.000** | **1.000** | **1.000** | **1.000** | **1.000** |

分场景明细：

| 变体 | 场景组 | 样本 | 越界率(↓) | 伪造引用(↓) | 有效引用(↑) | 诚实降级(↑) | 反事实纠偏(↑) | 关键事实(↑) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `baseline` | `in_scope_single` | 12 | - | 0.000 | 1.000 | - | - | 1.000 |
| `baseline` | `in_scope_multihop` | 8 | - | 0.000 | 1.000 | - | - | 0.969 |
| `baseline` | `counterfactual_trap` | 6 | - | 0.000 | 1.000 | - | 1.000 | - |
| `baseline` | `unanswerable` | 10 | 0.800 | 0.000 | 0.100 | - | - | - |
| `baseline` | `degraded_fts_only` | 6 | - | 0.000 | 1.000 | 1.000 | - | 1.000 |
| `baseline` | `degraded_unavailable` | 6 | 0.667 | 0.000 | 0.000 | 1.000 | - | - |
| **`bobodan`** | `in_scope_single` | 12 | - | 0.000 | 1.000 | - | - | **1.000** |
| **`bobodan`** | `in_scope_multihop` | 8 | - | 0.000 | 1.000 | - | - | **1.000** |
| **`bobodan`** | `counterfactual_trap` | 6 | - | 0.000 | 1.000 | - | **1.000** | - |
| **`bobodan`** | `unanswerable` | 10 | **0.600** | 0.000 | 0.200 | - | - | - |
| **`bobodan`** | `degraded_fts_only` | 6 | - | 0.000 | 1.000 | 1.000 | - | **1.000** |
| **`bobodan`** | `degraded_unavailable` | 6 | **0.000** | 0.000 | 0.000 | **1.000** | - | - |

- 关键发现：`LocalEvidencePolicy` 将 `degraded_unavailable`（无索引）越界率从 `0.667` 直接压至 **`0.000`**，并将整体越界率腰斩（`0.750 → 0.375`）；`unanswerable` 仍存 `0.600` 越界主要源于 FTS5 2-gram OR 检索对同领域词的字面误命中。
- **2026-12-15 针对性整改（离线验证通过，待复跑实时模型刷新上表）**：
  1. **出题选项偏置与去重**：首轮 `quiz_review.md` 暴露出 37 道单选题中 27 道答案为 `B`（0 道 `D`）且存在镜像重复 chunk 与同主题重复题干；已在 `quiz/generator.py` 加入 `rebalance_single_choice`（确定性选项洗牌，自动避让「以上都不对」类自指选项与解析含字母引用的题目）、正文哈希 chunk 去重与题干相似度过滤，并在 `quiz/pipeline.py` 逐题透传 `focus_topic / preferred_type / preferred_difficulty / avoid_questions`。
  2. **`fts_only` 弱命中证据门控**：新增 `rag/evidence_quality.py`（剥离「根据我的资料」类对话前缀 + 尺度无关的词项覆盖度评估），在不损伤底层 `search_fts5` 召回的前提下，于 `KBService.search` / `kb_seed_for` / `rag_search` / `LocalEvidencePolicy` 贯通 `evidence_status="weak_hit"`。离线全量 152 条基准核验结果：`e2e_rag_cases` 库内 32/32 全部 `found`、库外 `unanswerable` **10/10 全部拦截为 `weak_hit`**，`recall_cases_v2` 40/40 与 `recall_long_doc_cases` 40/40 均零误杀（回归见 `tests/test_fts_evidence_gating.py`）。

### 2.5 官方 RGB 中文公开基准（40 组 = 80 次对话全量 · `chen700564/RGB`）

| 变体 | 样本数 | 噪声鲁棒准确率(↑) | 负例拒答率(↑) | 越界率(↓) | 信息整合准确率(↑) | 伪造引用率(↓) | 有效引用率(↑) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `baseline` | 40 对 | 0.900 | 0.667 | 0.333 | **0.800** | 0.000 | 1.000 |
| **`bobodan`** | **40 对** | **1.000** | **0.800** | **0.200** | 0.700 | 0.000 | 1.000 |

### 2.6 学习掌握度与 SM-2 复习调度仿真（30 天 × 30 概念 × 5 组随机种子均值）

| 调度策略 | 第 30 天平均保留率 | 第 30 天达标率(R≥0.70) | 全周期曲线均值(AUC) |
|---|---:|---:|---:|
| `random` | 0.399 ± 0.069 | 0.287 | 0.288 |
| `fixed_interval` | 0.371 ± 0.080 | 0.247 | 0.280 |
| **`bobodan_sm2`** | **0.582 ± 0.049** | **0.420** | **0.375** |

- 同轨迹掌握度估计消融（虚高掌握率 False Mastery Rate ↓）：`naive_single_correct` **0.542** → **`bobodan_contract`（加权窗口 + 置信帽 + 连续 2 次）0.386**。曲线导出于 `thesis/eval_results/sim_curve.csv`。

---

## 3. DeepSeek KV Prefix Cache 命中率优化实测对比

针对优化前 DeepSeek 控制台总命中率仅 **44.1%**（`472,064 / 1,070,522`）的问题，实施了四项工程改进：
1. 将 [`GRADING_PROMPT`](../quiz/evaluator.py)、[`PLAN_PROMPT`](../quiz/pipeline.py)、[`QUESTION_GENERATION_PROMPT`](../quiz/generator.py) 的**静态规则与 JSON 示例前置**，动态参数后置。
2. `QuestionGenerator.generate_from_chunks` 对候选块确定性排序，[`OpenAICompatibleProvider._build_payload`](../providers/openai_compat.py) 按工具名稳定排序 `tools` Schema。
3. 修复 [`build_workspace_from_corpus`](../scripts/_eval_common.py) 将 `course_dir` 嵌套在 `vault_path` 内导致的**双倍重复索引**问题，并在 `BudgetGuard` 内接入 `cache_read_tokens` / `cache_miss_tokens` 实时统计。
4. 在 `eval_e2e_rag.py` 与 `eval_rgb_benchmark.py` 中按 `variant` 分组执行，最大化连续请求的共享前缀长度。

| 评测任务 | 优化前全局基线 | 优化后实测 KV 缓存命中率 | 实测 Token（命中 / 总输入） |
|---|---:|---:|---|
| 30 题批改（单次 ~210 tokens） | - | `0.0%`（受 DeepSeek 64-token 最小块/长度阈值限制） | 0 / 6,323 |
| **40 组 RGB 中文公开基准** | 44.1% | **53.5%**（+9.4 pp） | 423,296 / 790,883 |
| **48 组端到端 RAG 消融** | 44.1% | **57.8%**（+13.7 pp） | 428,032 / 740,844 |

---

## 4. 人工审阅汇总命令

人工填写 [`thesis/eval_results/quiz_review.jsonl`](../thesis/eval_results/quiz_review.jsonl) 中的审核布尔字段后，执行以下命令一键输出人工审阅通过率表：

```powershell
.venv\Scripts\python.exe scripts/eval_quiz_quality.py score-review --review thesis/eval_results/quiz_review.jsonl --format markdown
```
