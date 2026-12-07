"""Deterministic tests for scripts/eval_learning_sim.py."""

from __future__ import annotations

import json

from scripts.eval_learning_sim import (
    format_sim_report,
    main as sim_main,
    run_multi_seed_benchmark,
    run_single_simulation,
)


def test_simulation_is_reproducible_for_fixed_seed():
    r1 = run_single_simulation(policy="bobodan_sm2", days=15, num_concepts=15, daily_budget=5, seed=42)
    r2 = run_single_simulation(policy="bobodan_sm2", days=15, num_concepts=15, daily_budget=5, seed=42)
    assert r1 == r2


def test_sm2_outperforms_random_and_confidence_cap_reduces_false_mastery():
    summary = run_multi_seed_benchmark(days=30, num_concepts=30, daily_budget=8, base_seed=42, seeds=3)
    pols = summary["policies"]

    assert pols["bobodan_sm2"]["final_mean_retention_mean"] > pols["random"]["final_mean_retention_mean"]
    assert pols["bobodan_sm2"]["auc_retention_mean"] > pols["random"]["auc_retention_mean"]
    assert (
        pols["bobodan_sm2"]["contract_false_mastery_rate_mean"]
        < pols["bobodan_sm2"]["naive_false_mastery_rate_mean"]
    )

    md = format_sim_report(summary, fmt="markdown")
    assert "虚高掌握率" in md
    assert "bobodan_sm2" in md


def test_simulation_cli_json_and_curve_export(tmp_path, capsys):
    curve_file = tmp_path / "curve.csv"
    rc = sim_main([
        "--days", "10",
        "--concepts", "12",
        "--daily-budget", "4",
        "--seeds", "2",
        "--seed", "7",
        "--curve-out", str(curve_file),
        "--format", "json",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "bobodan_sm2" in payload["policies"]
    assert curve_file.is_file()
    assert "bobodan_sm2" in curve_file.read_text(encoding="utf-8")
