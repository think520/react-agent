"""Unit tests for core.session_compactor (AG-3.3)."""

from core.session_compactor import (
    CHECKPOINT_MARKER,
    Checkpoint,
    estimate_messages_tokens,
    estimate_tokens,
    project_context,
    should_compact,
)


def test_estimate_tokens_counts_cjk_conservatively():
    """P0-7: `len // 4` under-counted Chinese by roughly 4x.

    Measured on this project own corpus with cl100k_base: 25 Chinese
    characters are 29 tokens, 54 ASCII characters are 9. The old formula
    returned 6 for the Chinese sample, so `should_compact` fired late and a
    1500-token memory budget admitted several thousand tokens.
    """
    chinese = "大模型训练依赖的算力、GPU 集群与并行计算示意图"
    estimate = estimate_tokens(chinese)
    assert estimate >= len(chinese), (estimate, len(chinese))
    assert estimate <= len(chinese) * 2, (estimate, len(chinese))

    ascii_text = "the model training depends on compute and gpu clusters"
    ascii_estimate = estimate_tokens(ascii_text)
    assert ascii_estimate <= len(ascii_text) // 3, (ascii_estimate, len(ascii_text))

def test_estimate_tokens():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1


def test_should_compact_when_over_reserve():
    big = [{"role": "user", "content": "x" * 40000}]
    assert should_compact(big, context_window=12000, output_reserve=4000) is True


def test_should_compact_false_when_under_reserve():
    small = [{"role": "user", "content": "hello"}]
    assert should_compact(small, context_window=12000, output_reserve=4000) is False


def test_checkpoint_from_summary_parses_fields():
    summary = "目标: 复习线性代数\n进展: 已学矩阵\n阻塞: 无\n下一步: 做特征值练习"
    cp = Checkpoint.from_summary(summary)
    assert cp.goal == "复习线性代数"
    assert cp.progress == "已学矩阵"
    assert cp.blockers == "无"
    assert cp.next_steps == "做特征值练习"


def test_checkpoint_from_summary_falls_back_to_summary_field():
    cp = Checkpoint.from_summary("非结构化摘要")
    assert cp.summary == "非结构化摘要"
    assert not cp.goal


def test_checkpoint_merge_is_incremental():
    old = Checkpoint(goal="学微积分", progress="已学极限", blockers="", next_steps="学导数")
    new = Checkpoint(goal="", progress="已学导数", blockers="卡在积分", next_steps="做积分题")
    merged = old.merge(new)
    assert merged.goal == "学微积分"
    assert merged.progress == "已学极限；已学导数"
    assert merged.blockers == "卡在积分"
    assert merged.next_steps == "做积分题"


def test_checkpoint_to_message_has_marker():
    cp = Checkpoint(goal="g", progress="p")
    message = cp.to_message()
    assert message["role"] == "system"
    assert CHECKPOINT_MARKER in message["content"]
    assert "目标: g" in message["content"]


def test_project_context_preserves_system_prefix_and_tail(tmp_path):
    messages = [
        {"role": "system", "content": "identity"},
        {"role": "system", "content": "evidence contract"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2"},
        {"role": "user", "content": "u3"},
    ]
    cp = Checkpoint(goal="goal")
    projected = project_context(messages, cp, tail=2)

    roles = [m["role"] for m in projected]
    assert roles[0:2] == ["system", "system"]
    assert projected[2]["content"].startswith(CHECKPOINT_MARKER)
    # Tail keeps only the most recent 2 non-system messages.
    assert roles[-2:] == ["assistant", "user"]


def test_project_context_does_not_mutate_input():
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    project_context(messages, None)
    assert messages == [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]


def test_estimate_messages_tokens_sums_content():
    messages = [{"role": "user", "content": "abcd"}, {"role": "assistant", "content": "efgh"}]
    assert estimate_messages_tokens(messages) == 2


def test_resolve_context_window_follows_model_limits():
    from core.session_compactor import DEFAULT_CONTEXT_WINDOW, resolve_context_window

    auto_cfg = {"agent": {"context_window": "auto"}}
    # DeepSeek V4 / Flash / Pro -> 1M context window
    assert resolve_context_window(auto_cfg, model="deepseek-v4-flash", provider_name="deepseek") == 1_000_000
    assert resolve_context_window(auto_cfg, model="deepseek-flash", provider_name="deepseek") == 1_000_000
    assert resolve_context_window(auto_cfg, model="deepseek-v4-pro", provider_name="deepseek") == 1_000_000
    # DeepSeek V3 / Chat / R1 -> 128k
    assert resolve_context_window(auto_cfg, model="deepseek-chat", provider_name="deepseek") == 128_000
    # Other major 2026 families & local models
    assert resolve_context_window(auto_cfg, model="claude-sonnet-5", provider_name="anthropic") == 1_000_000
    assert resolve_context_window(auto_cfg, model="claude-sonnet-4-5", provider_name="anthropic") == 200_000
    assert resolve_context_window(auto_cfg, model="gpt-5.6", provider_name="openai") == 1_050_000
    assert resolve_context_window(auto_cfg, model="grok-4.20-reasoning", provider_name="xai") == 2_000_000
    assert resolve_context_window(auto_cfg, model="qwen3.6-plus", provider_name="dashscope") == 1_000_000
    assert resolve_context_window(auto_cfg, model="glm-5.2", provider_name="zhipu") == 1_000_000
    assert resolve_context_window(auto_cfg, model="MiniMax-M3", provider_name="minimax") == 500_000
    assert resolve_context_window(auto_cfg, model="MiniMax-M2.7", provider_name="minimax") == 204_800
    assert resolve_context_window(auto_cfg, model="k3", provider_name="kimi-coding") == 1_048_576
    assert resolve_context_window(auto_cfg, model="k3-256k", provider_name="kimi-coding") == 262_144
    assert resolve_context_window(auto_cfg, model="mimo-v2.5-pro", provider_name="mimo") == 1_048_576
    assert resolve_context_window(auto_cfg, model="doubao-seed-2-0-pro-260215", provider_name="volcengine") == 262_144
    assert resolve_context_window(auto_cfg, model="qwen-plus", provider_name="dashscope") == 131_072
    assert resolve_context_window(auto_cfg, model="my-local-model", provider_name="ollama") == 32_000
    # Unknown cloud model falls back to safe default
    assert resolve_context_window(auto_cfg, model="custom-unknown", provider_name="custom") == DEFAULT_CONTEXT_WINDOW
    # Explicit per-model catalog metadata overrides heuristic
    custom_catalog = {
        "providers": {
            "deepseek": {
                "models": [{"id": "deepseek-chat", "context_window": 1_000_000}],
            }
        }
    }
    assert (
        resolve_context_window(auto_cfg, model="deepseek-chat", provider_name="deepseek", catalog=custom_catalog)
        == 1_000_000
    )
    # Explicit integer in config.yaml still acts as a manual cap
    assert resolve_context_window({"agent": {"context_window": 48000}}, model="deepseek-v4-flash") == 48000
