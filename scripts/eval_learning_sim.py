"""30-day Mastery Estimation & SM-2 Spaced-Repetition Simulation.

Directly exercises the real production learning modules:
- learning/store.py (LearningStore + mastery_attempts)
- learning/scheduler.py (ReviewScheduler SM-2)
- learning/engine.py (weighted_mastery, derived_status, next_objective)
- learning/contract.py (mastery_states)

Compares three scheduling policies (random, fixed_interval, bobodan_sm2) and
runs a mastery-estimation ablation (naive_single_correct vs bobodan_contract)
for false-mastery rate under realistic guess/slip noise.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import learning.scheduler as scheduler_mod  # noqa: E402
import learning.store as store_mod  # noqa: E402
from learning.contract import MasteryState, mastery_states, unseen_state  # noqa: E402
from learning.engine import next_objective  # noqa: E402
from learning.scheduler import ReviewScheduler  # noqa: E402
from learning.store import LearningStore  # noqa: E402

SIM_START = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
POLICIES = ("random", "fixed_3d", "fixed_5d", "fixed_interval", "fsrs5", "bobodan_sm2")
REPORT_POLICIES = ("random", "fixed_3d", "fixed_5d", "fsrs5", "bobodan_sm2")

# Default 19-parameter FSRS-5 weights (open-spaced-repetition/fsrs4anki v5 defaults).
FSRS5_W: tuple[float, ...] = (
    0.40255, 1.18385, 3.173, 15.69105,
    7.1949, 0.5345, 1.4604, 0.0046,
    1.54575, 0.1192, 1.01925, 1.9395,
    0.11, 0.29605, 2.2698, 0.2315,
    2.9898, 0.51655, 0.6621,
)
FSRS5_FACTOR = 19.0 / 81.0
FSRS5_DECAY = -0.5
FSRS5_REQUEST_RETENTION = 0.90


@dataclass
class _FSRS5State:
    stability: float = 0.0
    difficulty: float = 0.0
    last_day: int | None = None
    due_day: int = 0


def _fsrs5_retrievability(elapsed_days: float, stability: float) -> float:
    return (1.0 + FSRS5_FACTOR * max(0.0, elapsed_days) / max(0.1, stability)) ** FSRS5_DECAY


def _fsrs5_next_interval(stability: float, desired_retention: float = FSRS5_REQUEST_RETENTION) -> int:
    raw = (stability / FSRS5_FACTOR) * (desired_retention ** (1.0 / FSRS5_DECAY) - 1.0)
    return max(1, min(365, round(raw)))


def _fsrs5_init_difficulty(grade: int) -> float:
    d0 = FSRS5_W[4] - math.exp(FSRS5_W[5] * (grade - 1)) + 1.0
    return min(10.0, max(1.0, d0))


def _fsrs5_update(state: _FSRS5State, day: int, grade: int) -> None:
    """Update FSRS-5 memory state using standard 19-parameter formulas.

    grade: 1=Again (incorrect), 2=Hard (partial), 3=Good (correct).
    """
    w = FSRS5_W
    if state.last_day is None:
        state.stability = max(0.1, w[grade - 1])
        state.difficulty = _fsrs5_init_difficulty(grade)
    else:
        elapsed = max(0.0, float(day - state.last_day))
        r = _fsrs5_retrievability(elapsed, state.stability)
        # Difficulty update with mean reversion toward D0(4)
        d0_4 = _fsrs5_init_difficulty(4)
        delta_d = -w[6] * (grade - 3)
        d_next = state.difficulty + delta_d * ((10.0 - state.difficulty) / 9.0)
        state.difficulty = min(10.0, max(1.0, w[7] * d0_4 + (1.0 - w[7]) * d_next))
        if elapsed < 1.0:
            # Same-day review formula (FSRS-5 w[17], w[18])
            state.stability = max(
                0.1,
                state.stability * math.exp(w[17] * (grade - 3 + w[18])),
            )
        elif grade == 1:
            # Post-lapse stability
            s_f = (
                w[11]
                * (state.difficulty ** (-w[12]))
                * ((state.stability + 1.0) ** w[13] - 1.0)
                * math.exp(w[14] * (1.0 - r))
            )
            state.stability = max(0.1, min(state.stability, s_f))
        else:
            hard_penalty = w[15] if grade == 2 else 1.0
            easy_bonus = w[16] if grade == 4 else 1.0
            growth = (
                math.exp(w[8])
                * (11.0 - state.difficulty)
                * (state.stability ** (-w[9]))
                * (math.exp(w[10] * (1.0 - r)) - 1.0)
                * hard_penalty
                * easy_bonus
            )
            state.stability = min(365.0, max(0.1, state.stability * (1.0 + growth)))

    state.last_day = day
    if grade == 1:
        state.due_day = day + 1
    else:
        state.due_day = day + _fsrs5_next_interval(state.stability)


@dataclass
class ConceptState:
    name: str
    difficulty: str
    stability: float
    initial_stability: float
    last_day: float | None = None
    exposures: int = 0


def _build_concepts(n: int, rng: random.Random) -> list[ConceptState]:
    tiers = ("easy", "medium", "hard")
    base_stability = {"easy": 2.4, "medium": 1.6, "hard": 1.05}
    concepts: list[ConceptState] = []
    for idx in range(n):
        diff = tiers[idx % len(tiers)]
        s0 = base_stability[diff] * rng.uniform(0.9, 1.15)
        concepts.append(ConceptState(
            name=f"concept_{idx + 1:02d}_{diff}",
            difficulty=diff,
            stability=s0,
            initial_stability=s0,
        ))
    return concepts


def _retention(c: ConceptState, day: float) -> float:
    if c.last_day is None:
        return 0.0
    delta = max(0.0, day - c.last_day)
    return math.exp(-delta / max(0.2, c.stability))


def _simulate_attempt(
    c: ConceptState,
    day: int,
    rng: random.Random,
    *,
    guess_prob: float = 0.18,
    slip_prob: float = 0.05,
) -> tuple[bool, str, float]:
    """Simulate answering a concept on `day`, update latent stability, return (is_correct, verdict, pre_retention)."""
    pre_r = _retention(c, float(day))
    if c.last_day is None:
        base_recall = {"easy": 0.62, "medium": 0.45, "hard": 0.30}[c.difficulty]
        recalled = rng.random() < base_recall
    else:
        recalled = rng.random() < pre_r

    if recalled:
        if rng.random() < slip_prob:
            verdict = "partial"
            is_correct = False
        else:
            verdict = "correct"
            is_correct = True
    else:
        g = rng.random()
        if g < guess_prob * 0.45:
            verdict = "correct"
            is_correct = True
        elif g < guess_prob:
            verdict = "partial"
            is_correct = False
        else:
            verdict = "incorrect"
            is_correct = False

    delta = (day - c.last_day) if c.last_day is not None else 0.0
    if verdict == "correct":
        if c.last_day is None:
            c.stability = max(c.stability, c.initial_stability * 1.15)
        elif delta >= 1.0:
            spacing_bonus = 1.65 + 0.45 * min(1.5, delta / max(1.0, c.stability))
            c.stability = min(90.0, c.stability * spacing_bonus)
        else:
            c.stability = min(90.0, c.stability * 1.1)
    elif verdict == "partial":
        c.stability = min(90.0, max(1.0, c.stability * 1.15))
    else:
        c.stability = max(0.85, c.stability * 0.65)

    c.last_day = float(day)
    c.exposures += 1
    return is_correct, verdict, pre_r


class _SimDatetime:
    """Drop-in replacement for datetime in learning.scheduler during simulation."""

    current: datetime = SIM_START

    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        if tz is not None:
            return cls.current.astimezone(tz)
        return cls.current

    @staticmethod
    def fromisoformat(date_string: str) -> datetime:
        return datetime.fromisoformat(date_string)


@contextmanager
def _simulated_clock(current_dt: datetime) -> Iterator[None]:
    orig_store_now = store_mod._now_iso
    orig_sched_dt = scheduler_mod.datetime
    _SimDatetime.current = current_dt
    store_mod._now_iso = lambda: _SimDatetime.current.isoformat()
    scheduler_mod.datetime = _SimDatetime  # type: ignore[assignment]
    try:
        yield
    finally:
        store_mod._now_iso = orig_store_now
        scheduler_mod.datetime = orig_sched_dt


def _states_map(store: LearningStore, concepts: Sequence[ConceptState]) -> dict[str, MasteryState]:
    by_concept = {s.concept: s for s in mastery_states(store)}
    return {c.name: by_concept.get(c.name) or unseen_state(c.name) for c in concepts}


def run_single_simulation(
    *,
    policy: str,
    days: int = 30,
    num_concepts: int = 30,
    daily_budget: int = 8,
    seed: int = 42,
) -> dict[str, Any]:
    if policy not in POLICIES:
        raise ValueError(f"Unknown policy: {policy}")

    rng = random.Random(seed)
    concepts = _build_concepts(num_concepts, rng)
    by_name = {c.name: c for c in concepts}

    # State for fixed_3d / fixed_5d / fixed_interval policy
    fixed_due_day: dict[str, int] = {}
    # State for fsrs5 policy
    fsrs_states: dict[str, _FSRS5State] = {c.name: _FSRS5State() for c in concepts}
    # Naive tracker for false-mastery ablation
    naive_last_correct: dict[str, bool] = {}

    daily_curve: list[dict[str, Any]] = []
    false_mastery_samples_contract: list[bool] = []
    false_mastery_samples_naive: list[bool] = []

    with tempfile.TemporaryDirectory(prefix="bobodan_sim_", ignore_cleanup_errors=True) as tmp:
        db_path = str(Path(tmp) / "sim_bobodan.db")
        store = LearningStore(db_path)
        scheduler = ReviewScheduler(store)

        for day in range(days):
            sim_dt = SIM_START + timedelta(days=day, minutes=1)
            with _simulated_clock(sim_dt):
                if policy == "random":
                    chosen = rng.sample(concepts, min(daily_budget, len(concepts)))
                elif policy in ("fixed_3d", "fixed_5d", "fixed_interval"):
                    due = [c for c in concepts if c.last_day is not None and fixed_due_day.get(c.name, day + 1) <= day]
                    due.sort(key=lambda c: fixed_due_day.get(c.name, day))
                    unseen = [c for c in concepts if c.last_day is None]
                    rest = [c for c in concepts if c not in due and c not in unseen]
                    chosen = (due + unseen + rest)[:daily_budget]
                elif policy == "fsrs5":
                    due = [c for c in concepts if fsrs_states[c.name].last_day is not None and fsrs_states[c.name].due_day <= day]
                    due.sort(
                        key=lambda c: _fsrs5_retrievability(
                            day - (fsrs_states[c.name].last_day or day),
                            fsrs_states[c.name].stability,
                        )
                    )
                    unseen = [c for c in concepts if fsrs_states[c.name].last_day is None]
                    rest = [c for c in concepts if c not in due and c not in unseen]
                    rest.sort(
                        key=lambda c: _fsrs5_retrievability(
                            day - (fsrs_states[c.name].last_day or day),
                            fsrs_states[c.name].stability,
                        )
                    )
                    chosen = (due + unseen + rest)[:daily_budget]
                else:
                    chosen_names: list[str] = []
                    used: set[str] = set()
                    while len(chosen_names) < daily_budget:
                        states = _states_map(store, concepts)
                        due_rows = scheduler.get_due_concepts(limit=num_concepts)
                        due_sorted = sorted(
                            (
                                {"concept": m.concept, "mastery": states[m.concept].mastery}
                                for m in due_rows
                                if m.concept not in used
                            ),
                            key=lambda item: item["mastery"],
                        )
                        unseen_list = [
                            c.name for c in concepts if c.last_day is None and c.name not in used
                        ]
                        obj = next_objective(
                            due_reviews=due_sorted,
                            unseen_concepts=unseen_list,
                        )
                        if obj is not None:
                            pick = str(obj["concept"])
                        else:
                            # Fallback to weakest non-mastered or lowest mastery remaining today
                            remaining = [
                                c.name for c in concepts if c.name not in used
                            ]
                            if not remaining:
                                break
                            remaining.sort(key=lambda n: states[n].mastery)
                            pick = remaining[0]
                        chosen_names.append(pick)
                        used.add(pick)
                    chosen = [by_name[n] for n in chosen_names]

                for step_idx, concept in enumerate(chosen):
                    is_correct, verdict, pre_r = _simulate_attempt(concept, day, rng)
                    naive_last_correct[concept.name] = bool(is_correct)
                    if policy == "fixed_3d":
                        fixed_due_day[concept.name] = day + (3 if is_correct else 1)
                    elif policy in ("fixed_5d", "fixed_interval"):
                        fixed_due_day[concept.name] = day + (5 if is_correct else 1)
                    elif policy == "fsrs5":
                        grade = 3 if verdict == "correct" else (2 if verdict == "partial" else 1)
                        _fsrs5_update(fsrs_states[concept.name], day, grade)
                    elif policy == "bobodan_sm2":
                        scheduler.record_review(
                            concept.name,
                            is_correct,
                            verdict=verdict,
                            evidence_key=f"sim-d{day}-s{step_idx}-{concept.name}",
                        )
                        cur_state = _states_map(store, [concept])[concept.name]
                        if is_correct:
                            # Premature mastery check right at the moment a correct answer is recorded:
                            # pre_r < 0.65 means true prior retention was still weak/unconsolidated.
                            false_mastery_samples_naive.append(pre_r < 0.65)
                            if cur_state.status == "mastered":
                                false_mastery_samples_contract.append(pre_r < 0.65)

                # End-of-day measurement at day + 0.99 (before next day's reviews)
                retentions = [_retention(c, float(day) + 0.99) for c in concepts]
                mean_ret = sum(retentions) / len(retentions)
                ge_70 = sum(1 for r in retentions if r >= 0.70) / len(retentions)

                row_curve: dict[str, Any] = {
                    "day": day + 1,
                    "mean_retention": round(mean_ret, 4),
                    "retention_ge_70_ratio": round(ge_70, 4),
                }

                if policy == "bobodan_sm2":
                    end_states = _states_map(store, concepts)
                    row_curve["mean_mastery_score"] = round(
                        sum(end_states[c.name].mastery for c in concepts) / len(concepts), 4
                    )

                daily_curve.append(row_curve)

    final_day = daily_curve[-1]
    out: dict[str, Any] = {
        "policy": policy,
        "seed": seed,
        "days": days,
        "concepts": num_concepts,
        "daily_budget": daily_budget,
        "final_mean_retention": final_day["mean_retention"],
        "final_retention_ge_70_ratio": final_day["retention_ge_70_ratio"],
        "auc_mean_retention": round(
            sum(d["mean_retention"] for d in daily_curve) / len(daily_curve), 4
        ),
        "daily_curve": daily_curve,
    }
    if policy == "bobodan_sm2":
        out["final_mean_mastery_score"] = final_day.get("mean_mastery_score", 0.0)
        out["contract_false_mastery_rate"] = (
            round(sum(false_mastery_samples_contract) / len(false_mastery_samples_contract), 4)
            if false_mastery_samples_contract
            else 0.0
        )
        out["naive_false_mastery_rate"] = (
            round(sum(false_mastery_samples_naive) / len(false_mastery_samples_naive), 4)
            if false_mastery_samples_naive
            else 0.0
        )
    return out


def run_multi_seed_benchmark(
    *,
    days: int = 30,
    num_concepts: int = 30,
    daily_budget: int = 8,
    base_seed: int = 42,
    seeds: int = 5,
) -> dict[str, Any]:
    results: dict[str, dict[str, Any]] = {}
    all_runs: dict[str, list[dict[str, Any]]] = {}

    for policy in POLICIES:
        runs = [
            run_single_simulation(
                policy=policy,
                days=days,
                num_concepts=num_concepts,
                daily_budget=daily_budget,
                seed=base_seed + offset,
            )
            for offset in range(seeds)
        ]
        all_runs[policy] = runs
        rets = [r["final_mean_retention"] for r in runs]
        ge70 = [r["final_retention_ge_70_ratio"] for r in runs]
        aucs = [r["auc_mean_retention"] for r in runs]
        entry: dict[str, Any] = {
            "final_mean_retention_mean": round(statistics.mean(rets), 4),
            "final_mean_retention_std": round(statistics.pstdev(rets), 4),
            "final_ge70_ratio_mean": round(statistics.mean(ge70), 4),
            "auc_retention_mean": round(statistics.mean(aucs), 4),
        }
        if policy == "bobodan_sm2":
            c_fm = [r["contract_false_mastery_rate"] for r in runs]
            n_fm = [r["naive_false_mastery_rate"] for r in runs]
            m_sc = [r["final_mean_mastery_score"] for r in runs]
            entry["final_mean_mastery_score_mean"] = round(statistics.mean(m_sc), 4)
            entry["contract_false_mastery_rate_mean"] = round(statistics.mean(c_fm), 4)
            entry["naive_false_mastery_rate_mean"] = round(statistics.mean(n_fm), 4)
        results[policy] = entry

    mean_curves: dict[str, list[dict[str, Any]]] = {}
    for pname in POLICIES:
        runs = all_runs[pname]
        curve_len = min(len(r["daily_curve"]) for r in runs) if runs else 0
        avg_curve: list[dict[str, Any]] = []
        for idx in range(curve_len):
            day_rows = [r["daily_curve"][idx] for r in runs]
            avg_row: dict[str, Any] = {
                "day": day_rows[0]["day"],
                "mean_retention": round(statistics.mean(d["mean_retention"] for d in day_rows), 4),
                "retention_ge_70_ratio": round(statistics.mean(d["retention_ge_70_ratio"] for d in day_rows), 4),
            }
            if all("mean_mastery_score" in d for d in day_rows):
                avg_row["mean_mastery_score"] = round(
                    statistics.mean(d["mean_mastery_score"] for d in day_rows), 4
                )
            avg_curve.append(avg_row)
        mean_curves[pname] = avg_curve

    return {
        "config": {
            "days": days,
            "concepts": num_concepts,
            "daily_budget": daily_budget,
            "base_seed": base_seed,
            "seeds": seeds,
        },
        "policies": results,
        "mean_curves": mean_curves,
        "sample_curves": mean_curves,
    }


def format_sim_report(summary: dict[str, Any], *, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(summary, ensure_ascii=False, indent=2)

    cfg = summary["config"]
    pols = summary["policies"]
    if fmt == "markdown":
        lines = [
            (
                f"### 学习掌握度与间隔重复调度仿真（{cfg['days']} 天 × {cfg['concepts']} 概念，"
                f"每日预算 {cfg['daily_budget']} 题，{cfg['seeds']} 组随机种子均值）"
            ),
            "",
            "| 调度策略 | 第30天平均保留率 | 第30天达标率(R≥0.70) | 全周期曲线均值(AUC) |",
            "|---|---:|---:|---:|",
        ]
        for pname in REPORT_POLICIES:
            m = pols[pname]
            lines.append(
                f"| {pname} | {m['final_mean_retention_mean']:.3f} ± {m['final_mean_retention_std']:.3f} | "
                f"{m['final_ge70_ratio_mean']:.3f} | {m['auc_retention_mean']:.3f} |"
            )
        sm2 = pols["bobodan_sm2"]
        lines.extend([
            "",
            "#### 掌握度估计消融（同轨迹下对比置信帽 + 连续答对2次门禁）",
            "",
            "| 口径 | 虚高掌握率（False Mastery Rate，↓） |",
            "|---|---:|",
            f"| naive_single_correct（单次答对即判掌握，无置信帽） | {sm2['naive_false_mastery_rate_mean']:.3f} |",
            f"| bobodan_contract（加权窗口 + 置信帽 + 连续2次） | {sm2['contract_false_mastery_rate_mean']:.3f} |",
        ])
        return "\n".join(lines)

    parts = [
        f"Learning Sim ({cfg['days']}d x {cfg['concepts']} concepts, budget={cfg['daily_budget']}, seeds={cfg['seeds']}):"
    ]
    for pname in REPORT_POLICIES:
        m = pols[pname]
        parts.append(
            f"  [{pname}] day30_ret={m['final_mean_retention_mean']:.3f}±{m['final_mean_retention_std']:.3f} "
            f"ge70={m['final_ge70_ratio_mean']:.3f} auc={m['auc_retention_mean']:.3f}"
        )
    sm2 = pols["bobodan_sm2"]
    parts.append(
        f"  [ablation] naive_false_mastery={sm2['naive_false_mastery_rate_mean']:.3f} "
        f"vs contract_false_mastery={sm2['contract_false_mastery_rate_mean']:.3f}"
    )
    return "\n".join(parts)


def _write_curve(summary: dict[str, Any], out_path: str | Path) -> None:
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    curves = summary.get("mean_curves") or summary["sample_curves"]
    if target.suffix.lower() == ".json":
        target.write_text(json.dumps(curves, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["policy", "day", "mean_retention", "retention_ge_70_ratio", "mean_mastery_score"])
        for pname, curve in curves.items():
            for row in curve:
                writer.writerow([
                    pname,
                    row["day"],
                    row["mean_retention"],
                    row["retention_ge_70_ratio"],
                    row.get("mean_mastery_score", ""),
                ])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mastery & SM-2 Spaced-Repetition Simulation")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--concepts", type=int, default=30)
    parser.add_argument("--daily-budget", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--curve-out", default=None)
    parser.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    args = parser.parse_args(argv)

    summary = run_multi_seed_benchmark(
        days=args.days,
        num_concepts=args.concepts,
        daily_budget=args.daily_budget,
        base_seed=args.seed,
        seeds=args.seeds,
    )
    if args.curve_out:
        _write_curve(summary, args.curve_out)
    print(format_sim_report(summary, fmt=args.format))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
