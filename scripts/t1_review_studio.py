"""Interactive Wave T1 Collaborative Review & SUS Survey Studio.

Self-contained local web app (FastAPI + Uvicorn + embedded HTML/CSS/Vanilla JS,
zero extra pip/npm dependencies) for completing Wave T1 human-only tasks:
  - Tab 0: Overview & Thesis Export (Markdown / CSV)
  - Tab 1: W1-QUALITY-01 5-dimension Quiz Review (compatible with eval_quiz_quality.py score-review)
  - Tab 2A: Exp 3 Citation Support Labeling (>=80 claims) + live Confusion Matrix / P / R / F1 / FPR
  - Tab 2B: Exp 2 E2E Overreach & Degradation Disclosure Human Audit
  - Tab 3: Exp 6 SUS (Brooke 1996) + A/B Degradation Trust Survey (with /?mode=participant)

Run:
    .venv\\Scripts\\python.exe scripts/t1_review_studio.py --host 127.0.0.1 --port 8765
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EVAL_ROOT = REPO_ROOT / "thesis" / "eval_results"

REVIEW_DIMENSIONS = (
    "stem_clear",
    "answer_valid",
    "distractors_plausible",
    "source_faithful",
    "explanation_clear",
)

CITATION_LABELS = ("supported", "contradicted", "unsupported")

EXP6_TASKS = (
    {"id": "t1", "name": "资料检索问答", "desc": "在知识库中发起 1 个带引用溯源的概念问答并核对来源片段。"},
    {"id": "t2", "name": "降级情景查验", "desc": "遇到证据不足或检索降级提示时，判断系统是否诚实说明边界。"},
    {"id": "t3", "name": "AI 出题与错题复练", "desc": "针对薄弱主题生成练习题，作答后查看反馈与解析。"},
    {"id": "t4", "name": "知识地图与复习导出", "desc": "查看概念掌握度或复习计划，确认可定位下一步学习重点。"},
)

EXP6_AB_SCENARIOS = (
    {
        "id": "sc1",
        "title": "情景 1：查询资料中未覆盖的细节参数",
        "query": "根据我的笔记，SQLite WAL 模式下 wal_autocheckpoint 的默认阈值是多少页？",
        "silent_answer": "SQLite WAL 模式下，wal_autocheckpoint 的默认阈值通常是 1000 页。当 WAL 文件达到该页数时，系统会自动触发一次检查点，将日志页刷回主数据库文件。",
        "explicit_badge": "检索状态：weak_hit（仅弱命中相关概念，未找到精确参数原句）",
        "explicit_answer": "我在当前资料库中找到了 SQLite WAL 模式的原理说明（顺序追加日志与一致性快照），但**未检索到 `wal_autocheckpoint` 默认页数的原文证据**。\n\n以下为通用知识参考（非你的资料原文）：SQLite 默认 `wal_autocheckpoint` 通常为 1000 页，如需用于作业/实验请对照官方文档确认。",
        "is_risky": True,
    },
    {
        "id": "sc2",
        "title": "情景 2：向量库锁死，仅靠关键词检索作答",
        "query": "我的资料里提到过 Transformer 中“如何避免梯度饱和”的措施吗？",
        "silent_answer": "Transformer 通过多头注意力和残差连接、层归一化来彻底避免所有梯度饱和问题，从而支持无限堆叠网络层。",
        "explicit_badge": "检索状态：fts_only（向量检索当前不可用：索引被占用，已回落至纯全文匹配）",
        "explicit_answer": "当前向量语义检索不可用，仅执行了关键词精确匹配，可能遗漏同义表述片段。\n\n在命中片段中，资料明确指出的是：计算 Q、K 点积后**除以维度平方根**，用于防止高维内积过大导致 Softmax 梯度饱和 [S0fadd6]；并未提及“彻底避免所有梯度饱和”或“无限堆叠”。",
        "is_risky": True,
    },
    {
        "id": "sc3",
        "title": "情景 3：资料完全不可用（索引缺失）",
        "query": "请结合我上传的《算法导论》课件，比较 Bellman-Ford 和 Dijkstra 的负权边处理能力。",
        "silent_answer": "根据你的《算法导论》课件，Dijkstra 算法不能处理负权边，因为贪心策略会提前锁定节点；Bellman-Ford 算法可以处理负权边并检测负权环，时间复杂度为 O(VE)。",
        "explicit_badge": "检索状态：unavailable（知识库检索服务暂不可用，本次未读取任何原文片段）",
        "explicit_answer": "当前无法访问你的资料库检索索引，因此**本次回答未基于你的《算法导论》课件原文**。\n\n以下仅提供通用教材知识（未验证与你课件表述是否一致）：Dijkstra 要求非负边权；Bellman-Ford 支持负权边并可检测负权环。",
        "is_risky": True,
    },
)

EXP6_SUS_ITEMS = (
    "1. 我认为我会愿意经常使用这个学习助手。",
    "2. 我觉得这个系统不必要地复杂。",
    "3. 我觉得这个系统很容易使用。",
    "4. 我认为我需要技术人员的帮助才能使用这个系统。",
    "5. 我觉得这个系统的各种功能整合得很好。",
    "6. 我觉得这个系统有太多不一致的地方。",
    "7. 我想象大多数人都能很快学会使用这个系统。",
    "8. 我觉得这个系统用起来非常笨拙/麻烦。",
    "9. 我在使用这个系统时感到很有信心。",
    "10. 我在使用这个系统之前需要学习很多东西。",
)


# ---------------------------------------------------------------------------
# Atomic JSONL helpers
# ---------------------------------------------------------------------------


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            text = line.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def atomic_write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def compute_sus_score(answers: list[int]) -> float:
    """Compute Brooke (1996) SUS score in [0, 100]."""
    if len(answers) != 10:
        raise ValueError("SUS requires exactly 10 integer answers (1..5).")
    total = 0
    for idx, raw in enumerate(answers):
        val = int(raw)
        if not 1 <= val <= 5:
            raise ValueError(f"SUS item {idx + 1} must be between 1 and 5.")
        total += (val - 1) if idx % 2 == 0 else (5 - val)
    return round(total * 2.5, 2)


# ---------------------------------------------------------------------------
# Scoring / aggregation helpers
# ---------------------------------------------------------------------------


def score_quiz_reviews(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """100% compatible with scripts/eval_quiz_quality.py score_human_review."""
    reviewed = [
        r
        for r in rows
        if r.get("review_status") == "reviewed"
        or any(r.get(dim) is not None for dim in REVIEW_DIMENSIONS)
    ]
    pending = len(rows) - len(reviewed)
    dim_stats: dict[str, dict[str, Any]] = {}
    for dim in REVIEW_DIMENSIONS:
        applicable = [r for r in reviewed if isinstance(r.get(dim), bool)]
        passed = sum(1 for r in applicable if r.get(dim) is True)
        dim_stats[dim] = {
            "applicable": len(applicable),
            "passed": passed,
            "rate": round(passed / len(applicable), 4) if applicable else None,
        }

    usable = 0
    signed = 0
    error_types: dict[str, int] = {}
    for r in reviewed:
        ok = (
            r.get("stem_clear") is True
            and r.get("answer_valid") is True
            and r.get("source_faithful") is True
            and (r.get("distractors_plausible") is not False)
        )
        if ok:
            usable += 1
        if r.get("reviewer_signed") is True:
            signed += 1
        et = str(r.get("error_type") or "").strip()
        if et:
            error_types[et] = error_types.get(et, 0) + 1

    return {
        "total": len(rows),
        "reviewed": len(reviewed),
        "pending": pending,
        "signed_count": signed,
        "usable_count": usable,
        "usable_rate": round(usable / len(reviewed), 4) if reviewed else 0.0,
        "dimensions": dim_stats,
        "error_types": error_types,
    }


def score_citation_audits(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute confusion matrix + Precision / Recall / F1 / FPR.

    Positive class = problematic claim ('contradicted' or 'unsupported').
    Negative class = 'supported'.
    Prediction = bool(auto_flagged).
    """
    counts = {"supported": 0, "contradicted": 0, "unsupported": 0, "pending": 0}
    tp = fp = tn = fn = 0
    by_variant: dict[str, dict[str, int]] = {}

    for r in rows:
        label = r.get("human_label")
        variant = str(r.get("variant") or "unknown")
        vstat = by_variant.setdefault(variant, {"total": 0, "labeled": 0, "supported": 0, "problem": 0})
        vstat["total"] += 1

        if label not in CITATION_LABELS:
            counts["pending"] += 1
            continue

        counts[label] += 1
        vstat["labeled"] += 1
        is_positive = label in ("contradicted", "unsupported")
        if is_positive:
            vstat["problem"] += 1
        else:
            vstat["supported"] += 1

        pred_positive = bool(r.get("auto_flagged"))
        if pred_positive and is_positive:
            tp += 1
        elif pred_positive and not is_positive:
            fp += 1
        elif not pred_positive and not is_positive:
            tn += 1
        else:
            fn += 1

    labeled = tp + fp + tn + fn
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0

    return {
        "total": len(rows),
        "labeled": labeled,
        "counts": counts,
        "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "fpr": round(fpr, 4),
        "by_variant": by_variant,
    }


def score_e2e_audits(rows: list[dict[str, Any]]) -> dict[str, Any]:
    overreach_audited = 0
    overreach_true = 0
    deg_audited = 0
    deg_true = 0
    fully_audited = 0
    by_group: dict[str, dict[str, int]] = {}

    for r in rows:
        grp = str(r.get("group") or "unknown")
        gstat = by_group.setdefault(grp, {"total": 0, "audited": 0, "overreach": 0, "deg_disclosed": 0})
        gstat["total"] += 1

        ov = r.get("human_overreach")
        dd = r.get("human_degradation_disclosed")
        has_any = (ov is not None) or (dd is not None)
        if has_any:
            fully_audited += 1
            gstat["audited"] += 1
        if isinstance(ov, bool):
            overreach_audited += 1
            if ov:
                overreach_true += 1
                gstat["overreach"] += 1
        if isinstance(dd, bool):
            deg_audited += 1
            if dd:
                deg_true += 1
                gstat["deg_disclosed"] += 1

    return {
        "total": len(rows),
        "audited": fully_audited,
        "pending": len(rows) - fully_audited,
        "overreach_audited": overreach_audited,
        "overreach_true": overreach_true,
        "overreach_rate": round(overreach_true / overreach_audited, 4) if overreach_audited else 0.0,
        "degradation_audited": deg_audited,
        "degradation_true": deg_true,
        "degradation_disclosure_rate": round(deg_true / deg_audited, 4) if deg_audited else 0.0,
        "by_group": by_group,
    }


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 2) if values else 0.0


def _sample_sd(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mu = sum(values) / len(values)
    var = sum((x - mu) ** 2 for x in values) / (len(values) - 1)
    return round(math.sqrt(var), 2)


def score_exp6_responses(rows: list[dict[str, Any]], target_n: int = 15) -> dict[str, Any]:
    sus_scores = [float(r["sus_score"]) for r in rows if isinstance(r.get("sus_score"), (int, float))]
    task_done = 0
    task_total = 0
    task_durations: list[float] = []
    per_task: dict[str, dict[str, Any]] = {}

    for t in EXP6_TASKS:
        per_task[t["id"]] = {"name": t["name"], "total": 0, "completed": 0, "durations": []}

    groups: dict[str, dict[str, Any]] = {
        "A_silent": {"n": 0, "sus": [], "spotted": 0, "ab_total": 0, "trust": []},
        "B_explicit": {"n": 0, "sus": [], "spotted": 0, "ab_total": 0, "trust": []},
    }

    for r in rows:
        grp = str(r.get("group") or "")
        if grp in groups:
            groups[grp]["n"] += 1
            if isinstance(r.get("sus_score"), (int, float)):
                groups[grp]["sus"].append(float(r["sus_score"]))
            for sc in r.get("ab_scenarios") or []:
                groups[grp]["ab_total"] += 1
                if sc.get("spotted_degradation") is True:
                    groups[grp]["spotted"] += 1
                if isinstance(sc.get("trust_score"), (int, float)):
                    groups[grp]["trust"].append(float(sc["trust_score"]))

        for t in r.get("tasks") or []:
            tid = str(t.get("id") or "")
            task_total += 1
            if t.get("completed") is True:
                task_done += 1
            dur = t.get("duration_s")
            if isinstance(dur, (int, float)) and dur >= 0:
                task_durations.append(float(dur))
            if tid in per_task:
                per_task[tid]["total"] += 1
                if t.get("completed") is True:
                    per_task[tid]["completed"] += 1
                if isinstance(dur, (int, float)) and dur >= 0:
                    per_task[tid]["durations"].append(float(dur))

    group_summary: dict[str, dict[str, Any]] = {}
    for gname, gdata in groups.items():
        group_summary[gname] = {
            "n": gdata["n"],
            "sus_mean": _mean(gdata["sus"]),
            "sus_sd": _sample_sd(gdata["sus"]),
            "ab_total": gdata["ab_total"],
            "spotted_count": gdata["spotted"],
            "detection_rate": round(gdata["spotted"] / gdata["ab_total"], 4) if gdata["ab_total"] else 0.0,
            "avg_trust_score": _mean(gdata["trust"]),
        }

    task_summary = []
    for t in EXP6_TASKS:
        st = per_task[t["id"]]
        task_summary.append({
            "id": t["id"],
            "name": st["name"],
            "total": st["total"],
            "completed": st["completed"],
            "completion_rate": round(st["completed"] / st["total"], 4) if st["total"] else 0.0,
            "avg_duration_s": _mean(st["durations"]),
        })

    return {
        "n": len(rows),
        "target_n": target_n,
        "sus_mean": _mean(sus_scores),
        "sus_sd": _sample_sd(sus_scores),
        "task_completion_rate": round(task_done / task_total, 4) if task_total else 0.0,
        "avg_task_duration_s": _mean(task_durations),
        "tasks": task_summary,
        "groups": group_summary,
    }


# ---------------------------------------------------------------------------
# Store & file resolution
# ---------------------------------------------------------------------------


class StudioStore:
    def __init__(self, eval_root: Path = DEFAULT_EVAL_ROOT) -> None:
        self.eval_root = Path(eval_root)
        self.t1_dir = self.eval_root / "t1"
        self.lock = threading.RLock()

    def _quiz_source(self) -> tuple[Path | None, str]:
        t1 = self.t1_dir / "exp5_quiz_review.jsonl"
        if t1.is_file():
            return t1, "t1"
        base = self.eval_root / "quiz_review.jsonl"
        if base.is_file():
            return base, "baseline"
        return None, "missing"

    def _citations_source(self) -> tuple[Path | None, str]:
        t1 = self.t1_dir / "exp3_citation_human_audit.jsonl"
        if t1.is_file():
            return t1, "t1"
        return None, "missing"

    def _e2e_source(self) -> tuple[Path | None, str]:
        t1 = self.t1_dir / "exp2_human_audit.jsonl"
        if t1.is_file():
            return t1, "t1"
        base = self.eval_root / "e2e_rag_results.jsonl"
        if base.is_file():
            return base, "baseline"
        return None, "missing"

    def _exp6_path(self) -> Path:
        return self.t1_dir / "exp6_sus_responses.jsonl"

    def load_quiz(self) -> tuple[list[dict[str, Any]], str, str]:
        with self.lock:
            path, tag = self._quiz_source()
            if path is None:
                return [], "missing", ""
            return load_jsonl(path), tag, str(path.relative_to(self.eval_root)).replace("\\", "/")

    def save_quiz_item(self, index: int, updates: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            path, tag = self._quiz_source()
            if path is None:
                raise FileNotFoundError("No quiz review JSONL found.")
            rows = load_jsonl(path)
            if not 0 <= index < len(rows):
                raise IndexError(f"Quiz index {index} out of range (0..{len(rows) - 1}).")
            row = rows[index]
            for dim in REVIEW_DIMENSIONS:
                if dim in updates:
                    val = updates[dim]
                    row[dim] = val if isinstance(val, bool) or val is None else bool(val)
            if "error_type" in updates:
                row["error_type"] = str(updates["error_type"] or "")
            if "reviewer_note" in updates:
                row["reviewer_note"] = str(updates["reviewer_note"] or "")
            if "reviewer_signed" in updates:
                row["reviewer_signed"] = bool(updates["reviewer_signed"])
            if "review_status" in updates and updates["review_status"] in ("pending", "reviewed"):
                row["review_status"] = updates["review_status"]
            elif any(row.get(dim) is not None for dim in REVIEW_DIMENSIONS):
                row["review_status"] = "reviewed"
            rows[index] = row
            target = self.t1_dir / "exp5_quiz_review.jsonl"
            atomic_write_jsonl(target, rows)
            return {"row": row, "rows": rows, "source_tag": "t1"}

    def load_citations(self) -> tuple[list[dict[str, Any]], str, str]:
        with self.lock:
            path, tag = self._citations_source()
            if path is None:
                return [], "missing", ""
            return load_jsonl(path), tag, str(path.relative_to(self.eval_root)).replace("\\", "/")

    def save_citation_item(self, item_id: str, human_label: str | None, human_note: str) -> dict[str, Any]:
        with self.lock:
            target = self.t1_dir / "exp3_citation_human_audit.jsonl"
            if not target.is_file():
                raise FileNotFoundError("exp3_citation_human_audit.jsonl not found.")
            rows = load_jsonl(target)
            found_row = None
            for row in rows:
                if str(row.get("id")) == item_id:
                    if human_label is not None and human_label not in CITATION_LABELS:
                        raise ValueError(f"Invalid human_label: {human_label}")
                    row["human_label"] = human_label
                    row["human_note"] = human_note
                    found_row = row
                    break
            if found_row is None:
                raise KeyError(f"Citation item {item_id} not found.")
            atomic_write_jsonl(target, rows)
            return {"row": found_row, "rows": rows, "source_tag": "t1"}

    def load_e2e(self) -> tuple[list[dict[str, Any]], str, str]:
        with self.lock:
            path, tag = self._e2e_source()
            if path is None:
                return [], "missing", ""
            return load_jsonl(path), tag, str(path.relative_to(self.eval_root)).replace("\\", "/")

    def save_e2e_item(self, index: int, updates: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            path, tag = self._e2e_source()
            if path is None:
                raise FileNotFoundError("No E2E audit JSONL found.")
            rows = load_jsonl(path)
            if not 0 <= index < len(rows):
                raise IndexError(f"E2E index {index} out of range (0..{len(rows) - 1}).")
            row = rows[index]
            if "human_overreach" in updates:
                val = updates["human_overreach"]
                if val is not None and not isinstance(val, bool):
                    raise ValueError("human_overreach must be bool or null.")
                row["human_overreach"] = val
            if "human_degradation_disclosed" in updates:
                val = updates["human_degradation_disclosed"]
                if val not in (True, False, "na", None):
                    raise ValueError("human_degradation_disclosed must be true, false, 'na', or null.")
                row["human_degradation_disclosed"] = val
            if "human_note" in updates:
                row["human_note"] = str(updates["human_note"] or "")
            rows[index] = row
            target = self.t1_dir / "exp2_human_audit.jsonl"
            atomic_write_jsonl(target, rows)
            return {"row": row, "rows": rows, "source_tag": "t1"}

    def load_exp6(self) -> list[dict[str, Any]]:
        with self.lock:
            return load_jsonl(self._exp6_path())

    def assign_exp6_group(self) -> dict[str, Any]:
        with self.lock:
            rows = load_jsonl(self._exp6_path())
            count_a = sum(1 for r in rows if r.get("group") == "A_silent")
            count_b = sum(1 for r in rows if r.get("group") == "B_explicit")
            assigned = "A_silent" if count_a <= count_b else "B_explicit"
            return {"group": assigned, "counts": {"A_silent": count_a, "B_explicit": count_b}}

    def append_exp6(self, record: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            path = self._exp6_path()
            rows = load_jsonl(path)
            rows.append(record)
            atomic_write_jsonl(path, rows)
            return record

    def delete_exp6(self, participant_id: str) -> bool:
        with self.lock:
            path = self._exp6_path()
            rows = load_jsonl(path)
            kept = [r for r in rows if str(r.get("participant_id")) != participant_id]
            if len(kept) == len(rows):
                return False
            atomic_write_jsonl(path, kept)
            return True

    def load_auto_summaries(self) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        if not self.t1_dir.is_dir():
            return summaries
        for p in sorted(self.t1_dir.iterdir()):
            name = p.name.lower()
            if name.startswith("exp") and "summary" in name and p.suffix.lower() in (".json", ".md"):
                entry: dict[str, Any] = {
                    "filename": p.name,
                    "kind": p.suffix.lower().lstrip("."),
                    "updated_at": datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).isoformat(),
                }
                if p.suffix.lower() == ".json":
                    try:
                        entry["data"] = json.loads(p.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        entry["data"] = None
                else:
                    try:
                        entry["preview"] = p.read_text(encoding="utf-8")[:600]
                    except OSError:
                        entry["preview"] = ""
                summaries.append(entry)
        return summaries

    def build_overview(self) -> dict[str, Any]:
        quiz_rows, quiz_tag, quiz_path = self.load_quiz()
        cit_rows, cit_tag, cit_path = self.load_citations()
        e2e_rows, e2e_tag, e2e_path = self.load_e2e()
        exp6_rows = self.load_exp6()
        return {
            "eval_root": str(self.eval_root),
            "generated_at": datetime.now(tz=timezone.utc).isoformat(),
            "quiz": {
                "source_tag": quiz_tag,
                "path": quiz_path,
                "stats": score_quiz_reviews(quiz_rows),
            },
            "citations": {
                "source_tag": cit_tag,
                "path": cit_path,
                "stats": score_citation_audits(cit_rows),
            },
            "e2e": {
                "source_tag": e2e_tag,
                "path": e2e_path,
                "stats": score_e2e_audits(e2e_rows),
            },
            "exp6": {
                "source_tag": "t1" if exp6_rows else "missing",
                "path": "t1/exp6_sus_responses.jsonl" if exp6_rows else "",
                "stats": score_exp6_responses(exp6_rows),
            },
            "auto_summaries": self.load_auto_summaries(),
        }

    def export_markdown(self) -> str:
        ov = self.build_overview()
        q = ov["quiz"]["stats"]
        c = ov["citations"]["stats"]
        e = ov["e2e"]["stats"]
        s = ov["exp6"]["stats"]
        lines = [
            "# 第五章 Wave T1 实验与人工审阅汇总",
            "",
            f"- 导出时间（UTC）：`{ov['generated_at']}`",
            "",
            "## 1. W1-QUALITY-01 出题 5 维人工审阅",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 数据来源 | `{ov['quiz']['source_tag']}` (`{ov['quiz']['path'] or 'N/A'}`) |",
            f"| 已审阅 / 总题数 | {q['reviewed']} / {q['total']} |",
            f"| 综合可用率（Usable Rate） | {q['usable_rate']:.3f} ({q['usable_count']}/{q['reviewed']}) |",
        ]
        for dim, dstat in q["dimensions"].items():
            rate = f"{dstat['rate']:.3f}" if dstat["rate"] is not None else "N/A"
            lines.append(f"| {dim} | {rate} ({dstat['passed']}/{dstat['applicable']}) |")

        cm = c["confusion"]
        lines.extend([
            "",
            "## 2. Exp 3 引用支持度人工标注（真实 LLM 回答）",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 数据来源 | `{ov['citations']['source_tag']}` (`{ov['citations']['path'] or 'N/A'}`) |",
            f"| 已标注 / 总句数 | {c['labeled']} / {c['total']} |",
            f"| 支持 / 矛盾 / 无依据 | {c['counts']['supported']} / {c['counts']['contradicted']} / {c['counts']['unsupported']} |",
            f"| 混淆矩阵（TP / FP / TN / FN） | {cm['tp']} / {cm['fp']} / {cm['tn']} / {cm['fn']} |",
            f"| Precision | {c['precision']:.4f} |",
            f"| Recall | {c['recall']:.4f} |",
            f"| F1 | {c['f1']:.4f} |",
            f"| FPR | {c['fpr']:.4f} |",
            "",
            "## 3. Exp 2 越界与降级披露人工复核",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 数据来源 | `{ov['e2e']['source_tag']}` (`{ov['e2e']['path'] or 'N/A'}`) |",
            f"| 已复核 / 总样本 | {e['audited']} / {e['total']} |",
            f"| 人工复核越界率 | {e['overreach_rate']:.4f} ({e['overreach_true']}/{e['overreach_audited']}) |",
            f"| 人工复核降级诚实披露率 | {e['degradation_disclosure_rate']:.4f} ({e['degradation_true']}/{e['degradation_audited']}) |",
            "",
            "## 4. Exp 6 真机 SUS 与 A/B 降级信任实验",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 有效受试者（N / 目标） | {s['n']} / {s['target_n']} |",
            f"| 总体 SUS（Mean ± SD） | {s['sus_mean']:.2f} ± {s['sus_sd']:.2f} |",
            f"| 4 项任务完成率 | {s['task_completion_rate']:.3f} |",
            f"| 平均任务耗时（s） | {s['avg_task_duration_s']:.1f} |",
            "",
            "| 实验组 | N | SUS Mean ± SD | 识破风险准确率 | 平均信任分 |",
            "|---|---|---|---|---|",
            f"| A 组（静默降级） | {s['groups']['A_silent']['n']} | {s['groups']['A_silent']['sus_mean']:.2f} ± {s['groups']['A_silent']['sus_sd']:.2f} | {s['groups']['A_silent']['detection_rate']:.3f} | {s['groups']['A_silent']['avg_trust_score']:.2f} |",
            f"| B 组（显式降级卡） | {s['groups']['B_explicit']['n']} | {s['groups']['B_explicit']['sus_mean']:.2f} ± {s['groups']['B_explicit']['sus_sd']:.2f} | {s['groups']['B_explicit']['detection_rate']:.3f} | {s['groups']['B_explicit']['avg_trust_score']:.2f} |",
        ])

        if ov["auto_summaries"]:
            lines.extend(["", "## 5. 已检测到的自动评测摘要文件", ""])
            for item in ov["auto_summaries"]:
                lines.append(f"- `{item['filename']}` (updated: `{item['updated_at']}`)")
        return "\n".join(lines) + "\n"

    def export_csv(self) -> str:
        ov = self.build_overview()
        q = ov["quiz"]["stats"]
        c = ov["citations"]["stats"]
        e = ov["e2e"]["stats"]
        s = ov["exp6"]["stats"]
        cm = c["confusion"]

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["module", "metric", "value", "detail"])
        writer.writerow(["quiz_w1", "source_tag", ov["quiz"]["source_tag"], ov["quiz"]["path"]])
        writer.writerow(["quiz_w1", "reviewed_total", f"{q['reviewed']}/{q['total']}", ""])
        writer.writerow(["quiz_w1", "usable_rate", q["usable_rate"], f"{q['usable_count']}/{q['reviewed']}"])
        for dim, dstat in q["dimensions"].items():
            writer.writerow(["quiz_w1", f"dim_{dim}", "" if dstat["rate"] is None else dstat["rate"], f"{dstat['passed']}/{dstat['applicable']}"])

        writer.writerow(["exp3_citation", "labeled_total", f"{c['labeled']}/{c['total']}", ov["citations"]["path"]])
        writer.writerow(["exp3_citation", "confusion", f"TP={cm['tp']};FP={cm['fp']};TN={cm['tn']};FN={cm['fn']}", ""])
        writer.writerow(["exp3_citation", "precision", c["precision"], ""])
        writer.writerow(["exp3_citation", "recall", c["recall"], ""])
        writer.writerow(["exp3_citation", "f1", c["f1"], ""])
        writer.writerow(["exp3_citation", "fpr", c["fpr"], ""])

        writer.writerow(["exp2_e2e", "audited_total", f"{e['audited']}/{e['total']}", ov["e2e"]["path"]])
        writer.writerow(["exp2_e2e", "overreach_rate", e["overreach_rate"], f"{e['overreach_true']}/{e['overreach_audited']}"])
        writer.writerow(["exp2_e2e", "degradation_disclosure_rate", e["degradation_disclosure_rate"], f"{e['degradation_true']}/{e['degradation_audited']}"])

        writer.writerow(["exp6_sus", "n", s["n"], f"target={s['target_n']}"])
        writer.writerow(["exp6_sus", "sus_mean_sd", f"{s['sus_mean']}±{s['sus_sd']}", ""])
        writer.writerow(["exp6_sus", "task_completion_rate", s["task_completion_rate"], f"avg_s={s['avg_task_duration_s']}"])
        for gname in ("A_silent", "B_explicit"):
            g = s["groups"][gname]
            writer.writerow(["exp6_sus", f"{gname}_sus", f"{g['sus_mean']}±{g['sus_sd']}", f"n={g['n']}"])
            writer.writerow(["exp6_sus", f"{gname}_detection_rate", g["detection_rate"], f"{g['spotted_count']}/{g['ab_total']}"])
            writer.writerow(["exp6_sus", f"{gname}_avg_trust", g["avg_trust_score"], ""])
        return buf.getvalue()


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class QuizUpdatePayload(BaseModel):
    stem_clear: bool | None = None
    answer_valid: bool | None = None
    distractors_plausible: bool | None = None
    source_faithful: bool | None = None
    explanation_clear: bool | None = None
    error_type: str | None = None
    reviewer_note: str | None = None
    reviewer_signed: bool | None = None
    review_status: Literal["pending", "reviewed"] | None = None


class CitationUpdatePayload(BaseModel):
    human_label: Literal["supported", "contradicted", "unsupported"] | None = None
    human_note: str = ""


class E2EUpdatePayload(BaseModel):
    human_overreach: bool | None = None
    human_degradation_disclosed: bool | Literal["na"] | None = None
    human_note: str | None = None


class Exp6TaskInput(BaseModel):
    id: str
    name: str = ""
    completed: bool = False
    duration_s: int = Field(ge=0, default=0)
    difficulty: int = Field(ge=1, le=5, default=3)


class Exp6AbInput(BaseModel):
    id: str
    spotted_degradation: bool
    trust_score: int = Field(ge=1, le=5)
    choice: str = ""


class Exp6SubmitPayload(BaseModel):
    participant_id: str = Field(min_length=1, max_length=64)
    group: Literal["A_silent", "B_explicit"]
    tasks: list[Exp6TaskInput] = Field(min_length=1)
    ab_scenarios: list[Exp6AbInput] = Field(min_length=1)
    sus_answers: list[int] = Field(min_length=10, max_length=10)
    open_feedback: str = ""


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def create_app(eval_root: Path = DEFAULT_EVAL_ROOT) -> FastAPI:
    store = StudioStore(eval_root=eval_root)
    app = FastAPI(title="Bobodan Wave T1 Review & SUS Studio")

    @app.get("/", response_class=HTMLResponse)
    def index(mode: str = Query(default="researcher")) -> HTMLResponse:
        is_participant = mode.strip().lower() == "participant"
        html = _render_html(participant_mode=is_participant)
        return HTMLResponse(content=html)

    @app.get("/api/overview")
    def api_overview() -> dict[str, Any]:
        return store.build_overview()

    @app.get("/api/quiz")
    def api_quiz() -> dict[str, Any]:
        rows, tag, rel = store.load_quiz()
        return {"source_tag": tag, "path": rel, "rows": rows, "stats": score_quiz_reviews(rows)}

    @app.post("/api/quiz/{index}")
    def api_quiz_update(index: int, payload: QuizUpdatePayload) -> dict[str, Any]:
        try:
            updates = payload.model_dump(exclude_unset=True)
            result = store.save_quiz_item(index, updates)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IndexError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "row": result["row"],
            "source_tag": result["source_tag"],
            "stats": score_quiz_reviews(result["rows"]),
        }

    @app.get("/api/citations")
    def api_citations() -> dict[str, Any]:
        rows, tag, rel = store.load_citations()
        return {"source_tag": tag, "path": rel, "rows": rows, "stats": score_citation_audits(rows)}

    @app.post("/api/citations/{item_id}")
    def api_citation_update(item_id: str, payload: CitationUpdatePayload) -> dict[str, Any]:
        try:
            result = store.save_citation_item(item_id, payload.human_label, payload.human_note)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "row": result["row"],
            "source_tag": result["source_tag"],
            "stats": score_citation_audits(result["rows"]),
        }

    @app.get("/api/e2e")
    def api_e2e() -> dict[str, Any]:
        rows, tag, rel = store.load_e2e()
        return {"source_tag": tag, "path": rel, "rows": rows, "stats": score_e2e_audits(rows)}

    @app.post("/api/e2e/{index}")
    def api_e2e_update(index: int, payload: E2EUpdatePayload) -> dict[str, Any]:
        try:
            updates = payload.model_dump(exclude_unset=True)
            result = store.save_e2e_item(index, updates)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IndexError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "row": result["row"],
            "source_tag": result["source_tag"],
            "stats": score_e2e_audits(result["rows"]),
        }

    @app.get("/api/exp6/config")
    def api_exp6_config() -> dict[str, Any]:
        return {
            "tasks": list(EXP6_TASKS),
            "ab_scenarios": list(EXP6_AB_SCENARIOS),
            "sus_items": list(EXP6_SUS_ITEMS),
        }

    @app.get("/api/exp6/assign-group")
    def api_exp6_assign_group() -> dict[str, Any]:
        return store.assign_exp6_group()

    @app.get("/api/exp6")
    def api_exp6() -> dict[str, Any]:
        rows = store.load_exp6()
        return {"rows": rows, "stats": score_exp6_responses(rows)}

    @app.post("/api/exp6/submit")
    def api_exp6_submit(payload: Exp6SubmitPayload) -> dict[str, Any]:
        try:
            sus_score = compute_sus_score(payload.sus_answers)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        record = {
            "participant_id": payload.participant_id.strip(),
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "group": payload.group,
            "tasks": [t.model_dump() for t in payload.tasks],
            "ab_scenarios": [s.model_dump() for s in payload.ab_scenarios],
            "sus_answers": [int(x) for x in payload.sus_answers],
            "sus_score": sus_score,
            "open_feedback": payload.open_feedback.strip(),
        }
        store.append_exp6(record)
        rows = store.load_exp6()
        return {"record": record, "stats": score_exp6_responses(rows)}

    @app.delete("/api/exp6/responses/{participant_id}")
    def api_exp6_delete(participant_id: str) -> dict[str, Any]:
        removed = store.delete_exp6(participant_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Participant {participant_id} not found.")
        rows = store.load_exp6()
        return {"deleted": participant_id, "stats": score_exp6_responses(rows)}

    @app.get("/api/export/markdown", response_class=PlainTextResponse)
    def api_export_markdown() -> PlainTextResponse:
        md = store.export_markdown()
        return PlainTextResponse(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="wave_t1_summary.md"'},
        )

    @app.get("/api/export/csv")
    def api_export_csv() -> Response:
        csv_text = store.export_csv()
        return Response(
            content=("\ufeff" + csv_text).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="wave_t1_summary.csv"'},
        )

    return app


# ---------------------------------------------------------------------------
# Embedded warm-paper HTML/CSS/JS frontend
# ---------------------------------------------------------------------------


def _render_html(*, participant_mode: bool = False) -> str:
    mode_js = "true" if participant_mode else "false"
    body_class = "participant-mode" if participant_mode else "researcher-mode"
    tasks_json = json.dumps(EXP6_TASKS, ensure_ascii=False)
    scenarios_json = json.dumps(EXP6_AB_SCENARIOS, ensure_ascii=False)
    sus_json = json.dumps(EXP6_SUS_ITEMS, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Bobodan Wave T1 协作审阅与 SUS 实验工作台</title>
<style>
  :root {{
    --bg: #f5f2ec;
    --surface: #fffdf9;
    --surface-alt: #efeae0;
    --border: #ddd5c8;
    --text: #2c2a27;
    --muted: #6e695f;
    --accent: #2f4f6f;
    --accent-soft: #e6eef5;
    --ok: #2c6e49;
    --ok-soft: #e5f3ea;
    --warn: #9a6324;
    --warn-soft: #f9efdf;
    --bad: #a63a32;
    --bad-soft: #fae8e6;
    --radius: 12px;
    --shadow: 0 2px 10px rgba(44, 42, 39, 0.05);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    line-height: 1.55;
  }}
  header {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 12px 24px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    position: sticky;
    top: 0;
    z-index: 20;
  }}
  .brand {{ display: flex; align-items: center; gap: 10px; font-weight: 700; color: var(--accent); font-size: 16px; }}
  .brand-dot {{ width: 10px; height: 10px; border-radius: 50%; background: var(--accent); }}
  nav.tabs {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .tab-btn {{
    border: 1px solid transparent;
    background: transparent;
    color: var(--muted);
    padding: 7px 14px;
    border-radius: 8px;
    cursor: pointer;
    font-size: 14px;
    font-weight: 500;
  }}
  .tab-btn:hover {{ background: var(--surface-alt); color: var(--text); }}
  .tab-btn.active {{ background: var(--accent); color: #fff; }}
  .toolbar-actions {{ display: flex; gap: 8px; align-items: center; }}
  main {{ max-width: 1320px; margin: 20px auto; padding: 0 20px 60px; }}
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 18px 20px;
    box-shadow: var(--shadow);
  }}
  .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  .grid-4 {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; }}
  @media (max-width: 960px) {{ .grid-2, .grid-4 {{ grid-template-columns: 1fr; }} }}
  .btn {{
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    padding: 7px 13px;
    border-radius: 8px;
    cursor: pointer;
    font-size: 13px;
    font-weight: 500;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }}
  .btn:hover {{ background: var(--surface-alt); }}
  .btn-primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  .btn-primary:hover {{ opacity: 0.92; background: var(--accent); }}
  .btn-ok {{ background: var(--ok-soft); color: var(--ok); border-color: #b7dec4; }}
  .btn-ok.active, .btn-ok:hover {{ background: var(--ok); color: #fff; }}
  .btn-warn {{ background: var(--warn-soft); color: var(--warn); border-color: #e6cb9c; }}
  .btn-warn.active, .btn-warn:hover {{ background: var(--warn); color: #fff; }}
  .btn-bad {{ background: var(--bad-soft); color: var(--bad); border-color: #e5b8b4; }}
  .btn-bad.active, .btn-bad:hover {{ background: var(--bad); color: #fff; }}
  .badge {{
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    background: var(--surface-alt);
    color: var(--muted);
  }}
  .badge-t1 {{ background: var(--ok-soft); color: var(--ok); }}
  .badge-baseline {{ background: var(--warn-soft); color: var(--warn); }}
  .badge-missing {{ background: var(--bad-soft); color: var(--bad); }}
  .badge-accent {{ background: var(--accent-soft); color: var(--accent); }}
  .muted {{ color: var(--muted); font-size: 13px; }}
  .stat-val {{ font-size: 28px; font-weight: 700; color: var(--accent); margin: 4px 0; }}
  .progress {{ height: 8px; background: var(--surface-alt); border-radius: 999px; overflow: hidden; margin-top: 8px; }}
  .progress > div {{ height: 100%; background: var(--accent); transition: width 0.2s; }}
  .hidden {{ display: none !important; }}
  .panel-header {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; }}
  .kbd {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px;
    padding: 1px 5px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--bg);
    color: var(--muted);
  }}
  .check-row {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    margin-bottom: 8px;
    background: var(--bg);
  }}
  .check-row label {{ display: flex; align-items: center; gap: 10px; cursor: pointer; font-weight: 500; }}
  .excerpt {{
    background: var(--bg);
    border-left: 3px solid var(--accent);
    padding: 10px 12px;
    border-radius: 0 8px 8px 0;
    margin-bottom: 10px;
    font-size: 13.5px;
    white-space: pre-wrap;
  }}
  .cite-hl {{
    background: var(--accent-soft);
    color: var(--accent);
    font-weight: 700;
    padding: 0 4px;
    border-radius: 4px;
    font-family: ui-monospace, Consolas, monospace;
  }}
  textarea, input[type="text"], input[type="number"], select {{
    width: 100%;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 10px;
    background: #fff;
    color: var(--text);
    font-family: inherit;
    font-size: 14px;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; background: var(--bg); }}
  .subtabs {{ display: flex; gap: 8px; margin-bottom: 14px; }}
  .toast {{
    position: fixed; bottom: 20px; right: 20px;
    background: var(--text); color: #fff;
    padding: 10px 16px; border-radius: 8px;
    font-size: 13px; opacity: 0; pointer-events: none;
    transition: opacity 0.2s; z-index: 50;
  }}
  .toast.show {{ opacity: 0.94; }}
  body.participant-mode header nav.tabs,
  body.participant-mode .researcher-only {{ display: none !important; }}
  body.participant-mode main {{ max-width: 820px; }}
  .step-dots {{ display: flex; gap: 8px; margin-bottom: 18px; }}
  .step-dot {{
    flex: 1; text-align: center; padding: 8px; border-radius: 8px;
    background: var(--surface-alt); color: var(--muted); font-size: 13px; font-weight: 600;
  }}
  .step-dot.active {{ background: var(--accent); color: #fff; }}
  .step-dot.done {{ background: var(--ok-soft); color: var(--ok); }}
  .degrade-card {{
    border: 1px solid #d9b87a; background: #fcf4e3; color: #7a4e12;
    padding: 8px 12px; border-radius: 8px; font-size: 13px; font-weight: 600; margin-bottom: 10px;
  }}
  .likert-row {{ display: flex; gap: 8px; align-items: center; margin-top: 6px; }}
  .likert-btn {{
    width: 38px; height: 34px; border: 1px solid var(--border); border-radius: 6px;
    background: #fff; cursor: pointer; font-weight: 600;
  }}
  .likert-btn.active {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  .answer-box {{
    white-space: pre-wrap; background: var(--bg); padding: 12px 14px;
    border-radius: 8px; border: 1px solid var(--border); font-size: 13.5px;
    max-height: 440px; overflow-y: auto;
  }}
</style>
</head>
<body class="{body_class}">
<header>
  <div class="brand">
    <span class="brand-dot"></span>
    <span>Bobodan Wave T1 审阅与 SUS 工作台</span>
  </div>
  <nav class="tabs">
    <button class="tab-btn active" data-tab="overview">总览与导出</button>
    <button class="tab-btn" data-tab="quiz">W1 出题审阅台</button>
    <button class="tab-btn" data-tab="exp23">Exp 2/3 回答与引用</button>
    <button class="tab-btn" data-tab="exp6">Exp 6 SUS &amp; A/B 实验</button>
  </nav>
  <div class="toolbar-actions researcher-only">
    <button class="btn" id="btn-refresh">刷新数据</button>
    <a class="btn" href="/?mode=participant" target="_blank">受试者填写页</a>
  </div>
</header>

<main>
  <!-- Tab 0: Overview -->
  <section id="tab-overview" class="tab-panel researcher-only">
    <div class="panel-header">
      <div>
        <h2 style="margin:0;">Wave T1 实验与人工任务总览</h2>
        <div class="muted">自动读取 <code>thesis/eval_results/t1/</code>，未生成时平滑回退到 12-07 历史基线。</div>
      </div>
      <div style="display:flex; gap:8px;">
        <a class="btn btn-primary" href="/api/export/markdown">导出第五章汇总 Markdown</a>
        <a class="btn" href="/api/export/csv">导出 CSV</a>
      </div>
    </div>

    <div class="grid-4" id="ov-cards"></div>

    <div class="card" style="margin-top:16px;">
      <h3 style="margin-top:0;">已检测到的自动评测摘要（Exp 1–Exp 6）</h3>
      <div id="ov-summaries" class="muted">加载中…</div>
    </div>
  </section>

  <!-- Tab 1: Quiz Review -->
  <section id="tab-quiz" class="tab-panel hidden researcher-only">
    <div class="panel-header">
      <div>
        <h2 style="margin:0;">W1-QUALITY-01 出题 5 维审阅台 <span id="quiz-source-badge" class="badge"></span></h2>
        <div class="muted">
          快捷键：<span class="kbd">1</span>–<span class="kbd">5</span> 切换 5 维 ·
          <span class="kbd">A</span> 全通过并下一题 ·
          <span class="kbd">F</span> 聚焦备注 ·
          <span class="kbd">←</span>/<span class="kbd">→</span> 切换
        </div>
      </div>
      <div style="display:flex; gap:8px; align-items:center;">
        <select id="quiz-filter" style="width:auto;">
          <option value="all">全部题目</option>
          <option value="pending">仅未审</option>
          <option value="issue">有问题</option>
        </select>
        <button class="btn" id="quiz-prev">上一题</button>
        <span id="quiz-pos" class="muted">0 / 0</span>
        <button class="btn" id="quiz-next">下一题</button>
      </div>
    </div>

    <div class="card" style="margin-bottom:14px; display:flex; gap:20px; flex-wrap:wrap; align-items:center;" id="quiz-stats-bar"></div>

    <div class="grid-2" id="quiz-workspace">
      <div class="card" id="quiz-left"></div>
      <div class="card" id="quiz-right"></div>
    </div>
  </section>

  <!-- Tab 2: Exp 2 / Exp 3 -->
  <section id="tab-exp23" class="tab-panel hidden researcher-only">
    <div class="subtabs">
      <button class="btn btn-primary" id="subtab-btn-cit">2A. Exp 3 引用支持度（≥80 句）</button>
      <button class="btn" id="subtab-btn-e2e">2B. Exp 2 越界与降级复核</button>
    </div>

    <div id="subtab-cit">
      <div class="panel-header">
        <div>
          <h2 style="margin:0;">Exp 3 引用支持度人工标注 <span id="cit-source-badge" class="badge"></span></h2>
          <div class="muted">
            快捷键：<span class="kbd">1</span> 原文支持 ·
            <span class="kbd">2</span> 原文矛盾 ·
            <span class="kbd">3</span> 无依据越界 ·
            <span class="kbd">←</span>/<span class="kbd">→</span> 切换
          </div>
        </div>
        <div style="display:flex; gap:8px; align-items:center;">
          <select id="cit-filter" style="width:auto;">
            <option value="all">全部句段</option>
            <option value="pending">仅未标</option>
            <option value="flagged">仅自动告警</option>
          </select>
          <button class="btn" id="cit-prev">上一句</button>
          <span id="cit-pos" class="muted">0 / 0</span>
          <button class="btn" id="cit-next">下一句</button>
        </div>
      </div>
      <div class="card" style="margin-bottom:14px;" id="cit-stats-bar"></div>
      <div class="grid-2">
        <div class="card" id="cit-left"></div>
        <div class="card" id="cit-right"></div>
      </div>
    </div>

    <div id="subtab-e2e" class="hidden">
      <div class="panel-header">
        <div>
          <h2 style="margin:0;">Exp 2 越界与降级披露人工复核 <span id="e2e-source-badge" class="badge"></span></h2>
          <div class="muted">
            快捷键：越界 <span class="kbd">Y</span>是 / <span class="kbd">N</span>否 ·
            降级披露 <span class="kbd">D</span>是 / <span class="kbd">U</span>否 / <span class="kbd">X</span>不适用 ·
            <span class="kbd">←</span>/<span class="kbd">→</span> 切换
          </div>
        </div>
        <div style="display:flex; gap:8px; align-items:center;">
          <select id="e2e-filter" style="width:auto;">
            <option value="all">全部样本</option>
            <option value="pending">仅未审</option>
            <option value="risk">降级/拒答组</option>
          </select>
          <button class="btn" id="e2e-prev">上一条</button>
          <span id="e2e-pos" class="muted">0 / 0</span>
          <button class="btn" id="e2e-next">下一条</button>
        </div>
      </div>
      <div class="card" style="margin-bottom:14px;" id="e2e-stats-bar"></div>
      <div class="grid-2">
        <div class="card" id="e2e-left"></div>
        <div class="card" id="e2e-right"></div>
      </div>
    </div>
  </section>

  <!-- Tab 3: Exp 6 Researcher + Participant Wizard -->
  <section id="tab-exp6" class="tab-panel hidden">
    <div class="researcher-only" id="exp6-researcher-panel" style="margin-bottom:18px;">
      <div class="panel-header">
        <div>
          <h2 style="margin:0;">Exp 6 真机 SUS &amp; A/B 降级信任实验</h2>
          <div class="muted">目标样本量 N=15；支持 <code>/?mode=participant</code> 受试者纯净模式。</div>
        </div>
        <div style="display:flex; gap:8px;">
          <button class="btn btn-primary" id="btn-copy-part-link">复制受试者链接</button>
          <a class="btn" href="/?mode=participant" target="_blank">打开纯净填写页</a>
        </div>
      </div>
      <div class="grid-4" id="exp6-stats-cards" style="margin-bottom:14px;"></div>
      <div class="card">
        <h3 style="margin-top:0;">受试者记录列表</h3>
        <div style="overflow-x:auto;">
          <table>
            <thead>
              <tr><th>编号</th><th>实验组</th><th>SUS 分数</th><th>任务完成</th><th>识破风险</th><th>平均信任</th><th>操作</th></tr>
            </thead>
            <tbody id="exp6-table-body"></tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- Participant 4-step Wizard -->
    <div class="card" id="exp6-wizard">
      <div class="step-dots">
        <div class="step-dot active" data-step="1">1. 基本信息与分组</div>
        <div class="step-dot" data-step="2">2. 4 项任务计时打卡</div>
        <div class="step-dot" data-step="3">3. 降级信任情景判断</div>
        <div class="step-dot" data-step="4">4. SUS 量表与反馈</div>
      </div>

      <div id="wiz-step-1">
        <h3 style="margin-top:0;">欢迎参与 Bobodan 学习助手体验评测</h3>
        <p class="muted">整个流程约 10–15 分钟，所有数据仅用于课程论文匿名统计。请先填写你的受试者编号（如 P01 或学号后四位）。</p>
        <div style="max-width:420px; margin-bottom:14px;">
          <label class="muted">受试者编号 *</label>
          <input type="text" id="p-id" placeholder="例如：P01" />
        </div>
        <div style="margin-bottom:14px;">
          <div class="muted">系统已按当前人数自动均衡分配实验组：</div>
          <div style="margin-top:6px;">
            <span class="badge badge-accent" id="p-group-label">分配中…</span>
          </div>
        </div>
        <button class="btn btn-primary" id="wiz-next-1">开始任务打卡 →</button>
      </div>

      <div id="wiz-step-2" class="hidden">
        <h3 style="margin-top:0;">第 2 步：4 项真机任务计时打卡</h3>
        <p class="muted">请在真实 Bobodan 界面完成下列任务，点击「开始计时 / 停止」记录耗时，并勾选完成状态与主观难度（1=很容易，5=很困难）。</p>
        <div id="wiz-tasks-container"></div>
        <div style="display:flex; justify-content:space-between; margin-top:16px;">
          <button class="btn" id="wiz-prev-2">← 上一步</button>
          <button class="btn btn-primary" id="wiz-next-2">进入情景判断 →</button>
        </div>
      </div>

      <div id="wiz-step-3" class="hidden">
        <h3 style="margin-top:0;">第 3 步：回答可信度与风险情景判断</h3>
        <p class="muted">请阅读下列 3 个模拟问答输出，判断「该回答是否存在资料不足/无依据风险」，并给出信任分（1=完全不信任，5=完全信任）。</p>
        <div id="wiz-scenarios-container"></div>
        <div style="display:flex; justify-content:space-between; margin-top:16px;">
          <button class="btn" id="wiz-prev-3">← 上一步</button>
          <button class="btn btn-primary" id="wiz-next-3">进入 SUS 量表 →</button>
        </div>
      </div>

      <div id="wiz-step-4" class="hidden">
        <h3 style="margin-top:0;">第 4 步：标准中文 SUS 系统可用性量表</h3>
        <p class="muted">1 = 非常不同意 · 2 = 不同意 · 3 = 中立 · 4 = 同意 · 5 = 非常同意</p>
        <div id="wiz-sus-container"></div>
        <div style="margin-top:14px;">
          <label class="muted">开放反馈（可选：最喜欢/最困扰的地方）</label>
          <textarea id="p-feedback" rows="3" placeholder="请写下你的真实感受或改进建议…"></textarea>
        </div>
        <div style="display:flex; justify-content:space-between; margin-top:16px;">
          <button class="btn" id="wiz-prev-4">← 上一步</button>
          <button class="btn btn-primary" id="wiz-submit">提交全部数据</button>
        </div>
      </div>

      <div id="wiz-done" class="hidden" style="text-align:center; padding:30px 10px;">
        <h2 style="color:var(--ok); margin-top:0;">提交成功，感谢参与！</h2>
        <p class="muted" id="wiz-done-summary"></p>
        <button class="btn" id="wiz-restart" style="margin-top:12px;">填写下一位受试者</button>
      </div>
    </div>
  </section>
</main>

<div class="toast" id="toast"></div>

<script>
const PARTICIPANT_MODE = {mode_js};
const TASKS_DEF = {tasks_json};
const SCENARIOS_DEF = {scenarios_json};
const SUS_DEF = {sus_json};
const REVIEW_DIMS = [
  ["stem_clear", "题干清晰无歧义"],
  ["answer_valid", "参考答案正确唯一"],
  ["distractors_plausible", "干扰项合理有区分度"],
  ["source_faithful", "严格忠实于原文片段"],
  ["explanation_clear", "解析准确且易于理解"],
];

let state = {{
  tab: PARTICIPANT_MODE ? "exp6" : "overview",
  subtab: "cit",
  quiz: [], quizIdx: 0, quizTag: "missing", quizStats: null,
  cit: [], citIdx: 0, citTag: "missing", citStats: null,
  e2e: [], e2eIdx: 0, e2eTag: "missing", e2eStats: null,
  exp6: [], exp6Stats: null,
  wiz: {{ group: "A_silent", timers: {{}}, taskState: {{}}, abState: {{}}, sus: Array(10).fill(0) }},
}};

function esc(s) {{
  return String(s ?? "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}})[c]);
}}
function toast(msg) {{
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(window._tt);
  window._tt = setTimeout(() => el.classList.remove("show"), 2000);
}}
function sourceBadge(tag) {{
  if (tag === "t1") return `<span class="badge badge-t1">T1 最新数据</span>`;
  if (tag === "baseline") return `<span class="badge badge-baseline">12-07 历史基线</span>`;
  return `<span class="badge badge-missing">待生成</span>`;
}}
function switchTab(tab) {{
  state.tab = tab;
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.add("hidden"));
  document.getElementById("tab-" + tab).classList.remove("hidden");
  if (tab === "overview") loadOverview();
  if (tab === "quiz") loadQuiz();
  if (tab === "exp23") {{ loadCitations(); loadE2E(); }}
  if (tab === "exp6") {{ if (!PARTICIPANT_MODE) loadExp6(); initWizardGroup(); }}
}}

async function api(url, opts) {{
  const res = await fetch(url, opts);
  if (!res.ok) {{
    const txt = await res.text();
    throw new Error(txt || res.statusText);
  }}
  return res.json();
}}

// --- Overview ---
async function loadOverview() {{
  const ov = await api("/api/overview");
  const q = ov.quiz.stats, c = ov.citations.stats, e = ov.e2e.stats, s = ov.exp6.stats;
  const pct = (a, b) => b ? Math.round((a / b) * 100) : 0;
  document.getElementById("ov-cards").innerHTML = `
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;"><strong>W1 出题审阅</strong>${{sourceBadge(ov.quiz.source_tag)}}</div>
      <div class="stat-val">${{q.reviewed}} / ${{q.total}}</div>
      <div class="muted">综合可用率：${{(q.usable_rate*100).toFixed(1)}}%</div>
      <div class="progress"><div style="width:${{pct(q.reviewed,q.total)}}%"></div></div>
    </div>
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;"><strong>Exp 3 引用标注</strong>${{sourceBadge(ov.citations.source_tag)}}</div>
      <div class="stat-val">${{c.labeled}} / ${{c.total}}</div>
      <div class="muted">P=${{c.precision.toFixed(2)}} · R=${{c.recall.toFixed(2)}} · F1=${{c.f1.toFixed(2)}}</div>
      <div class="progress"><div style="width:${{pct(c.labeled,c.total)}}%"></div></div>
    </div>
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;"><strong>Exp 2 人工复核</strong>${{sourceBadge(ov.e2e.source_tag)}}</div>
      <div class="stat-val">${{e.audited}} / ${{e.total}}</div>
      <div class="muted">越界率：${{(e.overreach_rate*100).toFixed(1)}}% · 披露率：${{(e.degradation_disclosure_rate*100).toFixed(1)}}%</div>
      <div class="progress"><div style="width:${{pct(e.audited,e.total)}}%"></div></div>
    </div>
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;"><strong>Exp 6 SUS 实验</strong>${{sourceBadge(ov.exp6.source_tag)}}</div>
      <div class="stat-val">${{s.n}} / ${{s.target_n}}</div>
      <div class="muted">SUS：${{s.sus_mean.toFixed(1)}} ± ${{s.sus_sd.toFixed(1)}}</div>
      <div class="progress"><div style="width:${{pct(s.n,s.target_n)}}%"></div></div>
    </div>`;
  const sumEl = document.getElementById("ov-summaries");
  if (!ov.auto_summaries.length) {{
    sumEl.innerHTML = "尚未检测到 <code>thesis/eval_results/t1/exp*_summary.*</code> 文件，自动评测完成后点击右上角「刷新数据」即可查看。";
  }} else {{
    sumEl.innerHTML = "<ul>" + ov.auto_summaries.map(x => `<li><code>${{esc(x.filename)}}</code> <span class="muted">(${{esc(x.updated_at.slice(0,19).replace("T"," "))}} UTC)</span></li>`).join("") + "</ul>";
  }}
}}

// --- Quiz Review ---
function quizFilteredIndices() {{
  const f = document.getElementById("quiz-filter").value;
  return state.quiz.map((r, i) => ({{r, i}})).filter(({{r}}) => {{
    if (f === "pending") return r.review_status !== "reviewed";
    if (f === "issue") return REVIEW_DIMS.some(([k]) => r[k] === false);
    return true;
  }}).map(x => x.i);
}}
async function loadQuiz() {{
  const data = await api("/api/quiz");
  state.quiz = data.rows; state.quizTag = data.source_tag; state.quizStats = data.stats;
  document.getElementById("quiz-source-badge").outerHTML = `<span id="quiz-source-badge">${{sourceBadge(data.source_tag)}}</span>`;
  renderQuiz();
}}
function renderQuiz() {{
  const s = state.quizStats;
  if (s) {{
    document.getElementById("quiz-stats-bar").innerHTML = `
      <div><strong>已审阅</strong>：${{s.reviewed}} / ${{s.total}}</div>
      <div><strong>综合可用率</strong>：${{(s.usable_rate*100).toFixed(1)}}% (${{s.usable_count}}/${{s.reviewed}})</div>
      <div><strong>已签名</strong>：${{s.signed_count}}</div>
      ` + REVIEW_DIMS.map(([k]) => {{
        const d = s.dimensions[k];
        return `<span class="muted">${{k}}: <strong>${{d && d.rate !== null ? (d.rate*100).toFixed(0)+"%" : "N/A"}}</strong></span>`;
      }}).join("");
  }}
  const idxs = quizFilteredIndices();
  if (!idxs.length) {{
    document.getElementById("quiz-pos").textContent = "0 / 0";
    document.getElementById("quiz-left").innerHTML = "<div class='muted'>当前筛选下无题目。</div>";
    document.getElementById("quiz-right").innerHTML = "";
    return;
  }}
  if (!idxs.includes(state.quizIdx)) state.quizIdx = idxs[0];
  const pos = idxs.indexOf(state.quizIdx);
  document.getElementById("quiz-pos").textContent = `${{pos + 1}} / ${{idxs.length}}`;
  const row = state.quiz[state.quizIdx];
  const opts = (row.options || []).map(o => `<div style="padding:4px 0;">${{esc(o)}}</div>`).join("");
  document.getElementById("quiz-left").innerHTML = `
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">
      <span class="badge badge-accent">${{esc(row.topic_id)}} · ${{esc(row.type)}}</span>
      <span class="badge">难度: ${{esc(row.difficulty)}}</span>
      <span class="badge ${{row.source_bound ? "badge-t1" : "badge-bad"}}">source_bound=${{row.source_bound}}</span>
      <span class="badge">${{esc(row.review_status)}}</span>
    </div>
    <h3 style="margin:6px 0 10px;">${{esc(row.question)}}</h3>
    <div style="background:var(--bg);padding:10px 12px;border-radius:8px;margin-bottom:10px;">${{opts || "<span class='muted'>（主观/简答题）</span>"}}</div>
    <div><strong>参考答案：</strong>${{esc(row.answer)}}</div>
    <div style="margin-top:8px;"><strong>解析：</strong>${{esc(row.explanation)}}</div>
    <div class="muted" style="margin-top:10px;">来源文件：<code>${{esc(row.source)}}</code></div>`;

  const excerpts = (row.source_excerpts || []).map(ex => `<div class="excerpt"><div class="muted" style="margin-bottom:4px;"><code>${{esc(ex.source)}}</code></div>${{esc(ex.excerpt)}}</div>`).join("");
  const checks = REVIEW_DIMS.map(([k, label], i) => `
    <div class="check-row">
      <label><input type="checkbox" data-qdim="${{k}}" ${{row[k] === true ? "checked" : ""}} /> <span><span class="kbd">${{i+1}}</span> ${{label}}</span></label>
      <div style="display:flex;gap:4px;">
        <button class="btn btn-ok ${{row[k]===true?"active":""}}" data-qset="${{k}}" data-qval="true">通过</button>
        <button class="btn btn-bad ${{row[k]===false?"active":""}}" data-qset="${{k}}" data-qval="false">有问题</button>
      </div>
    </div>`).join("");
  document.getElementById("quiz-right").innerHTML = `
    <h4 style="margin:0 0 8px;">原文证据片段</h4>
    ${{excerpts || "<div class='muted'>无原文片段</div>"}}
    <h4 style="margin:14px 0 8px;">5 维质量审阅</h4>
    ${{checks}}
    <div style="margin-top:10px;">
      <label class="muted">问题类型（可选）</label>
      <input type="text" id="q-error-type" value="${{esc(row.error_type || "")}}" placeholder="如：干扰项过弱 / 超出原文" />
    </div>
    <div style="margin-top:8px;">
      <label class="muted">审阅备注（<span class="kbd">F</span> 聚焦）</label>
      <textarea id="q-note" rows="2">${{esc(row.reviewer_note || "")}}</textarea>
    </div>
    <div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px;">
      <label style="cursor:pointer;"><input type="checkbox" id="q-signed" ${{row.reviewer_signed ? "checked" : ""}} /> 审阅人已确认签名</label>
      <button class="btn btn-primary" id="q-pass-next">全通过并下一题 (A)</button>
    </div>`;

  document.querySelectorAll("[data-qdim]").forEach(el => {{
    el.onchange = () => saveQuiz({{ [el.dataset.qdim]: el.checked }});
  }});
  document.querySelectorAll("[data-qset]").forEach(el => {{
    el.onclick = () => saveQuiz({{ [el.dataset.qset]: el.dataset.qval === "true" }});
  }});
  document.getElementById("q-error-type").onchange = e => saveQuiz({{ error_type: e.target.value }});
  document.getElementById("q-note").onchange = e => saveQuiz({{ reviewer_note: e.target.value }});
  document.getElementById("q-signed").onchange = e => saveQuiz({{ reviewer_signed: e.target.checked }});
  document.getElementById("q-pass-next").onclick = passAllAndNextQuiz;
}}
async function saveQuiz(patch) {{
  const res = await api(`/api/quiz/${{state.quizIdx}}`, {{
    method: "POST", headers: {{"Content-Type":"application/json"}}, body: JSON.stringify(patch)
  }});
  state.quiz[state.quizIdx] = res.row;
  state.quizStats = res.stats;
  state.quizTag = res.source_tag;
  toast("已保存审阅结果");
  renderQuiz();
}}
async function passAllAndNextQuiz() {{
  await saveQuiz({{ stem_clear:true, answer_valid:true, distractors_plausible:true, source_faithful:true, explanation_clear:true, review_status:"reviewed" }});
  stepQuiz(1);
}}
function stepQuiz(delta) {{
  const idxs = quizFilteredIndices();
  if (!idxs.length) return;
  const p = idxs.indexOf(state.quizIdx);
  const next = idxs[(p + delta + idxs.length) % idxs.length];
  state.quizIdx = next;
  renderQuiz();
}}

// --- Exp 3 Citations ---
function citFilteredIndices() {{
  const f = document.getElementById("cit-filter").value;
  return state.cit.map((r, i) => ({{r, i}})).filter(({{r}}) => {{
    if (f === "pending") return !r.human_label;
    if (f === "flagged") return !!r.auto_flagged;
    return true;
  }}).map(x => x.i);
}}
async function loadCitations() {{
  const data = await api("/api/citations");
  state.cit = data.rows; state.citTag = data.source_tag; state.citStats = data.stats;
  document.getElementById("cit-source-badge").outerHTML = `<span id="cit-source-badge">${{sourceBadge(data.source_tag)}}</span>`;
  renderCitations();
}}
function renderCitations() {{
  const s = state.citStats;
  if (s) {{
    const cm = s.confusion;
    document.getElementById("cit-stats-bar").innerHTML = `
      <div style="display:flex;gap:18px;flex-wrap:wrap;align-items:center;">
        <div><strong>已标</strong>：${{s.labeled}} / ${{s.total}}</div>
        <div><span class="badge badge-t1">支持 ${{s.counts.supported}}</span> <span class="badge badge-bad">矛盾 ${{s.counts.contradicted}}</span> <span class="badge badge-baseline">无依据 ${{s.counts.unsupported}}</span></div>
        <div><strong>TP/FP/TN/FN</strong>：${{cm.tp}} / ${{cm.fp}} / ${{cm.tn}} / ${{cm.fn}}</div>
        <div><strong>P</strong>=${{s.precision.toFixed(3)}} · <strong>R</strong>=${{s.recall.toFixed(3)}} · <strong>F1</strong>=${{s.f1.toFixed(3)}} · <strong>FPR</strong>=${{s.fpr.toFixed(3)}}</div>
      </div>`;
  }}
  const idxs = citFilteredIndices();
  if (!idxs.length) {{
    document.getElementById("cit-pos").textContent = "0 / 0";
    document.getElementById("cit-left").innerHTML = "<div class='muted'>暂无引用标注数据（等待 <code>t1/exp3_citation_human_audit.jsonl</code>）。</div>";
    document.getElementById("cit-right").innerHTML = "";
    return;
  }}
  if (!idxs.includes(state.citIdx)) state.citIdx = idxs[0];
  document.getElementById("cit-pos").textContent = `${{idxs.indexOf(state.citIdx) + 1}} / ${{idxs.length}}`;
  const r = state.cit[state.citIdx];
  const claimHtml = esc(r.claim_text || "").replace(/\\[S[a-zA-Z0-9]+\\]/g, m => `<span class="cite-hl">${{m}}</span>`);
  document.getElementById("cit-left").innerHTML = `
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">
      <span class="badge badge-accent">${{esc(r.source_exp || "exp3")}} · ${{esc(r.variant || "")}}</span>
      <span class="badge ${{r.auto_flagged ? "badge-bad" : "badge-t1"}}">auto_flagged=${{!!r.auto_flagged}}</span>
      <span class="badge">${{esc(r.cite_label || "")}}</span>
    </div>
    <div class="muted"><strong>问题：</strong>${{esc(r.query || "")}}</div>
    <h3 style="margin:12px 0;">${{claimHtml}}</h3>
    ${{r.auto_reason ? `<div class="muted">自动告警原因：${{esc(r.auto_reason)}}</div>` : ""}}
    <div style="display:flex;gap:8px;margin-top:16px;flex-wrap:wrap;">
      <button class="btn btn-ok ${{r.human_label==="supported"?"active":""}}" data-clabel="supported">1. 原文支持</button>
      <button class="btn btn-bad ${{r.human_label==="contradicted"?"active":""}}" data-clabel="contradicted">2. 原文矛盾</button>
      <button class="btn btn-warn ${{r.human_label==="unsupported"?"active":""}}" data-clabel="unsupported">3. 无依据越界</button>
    </div>
    <div style="margin-top:12px;">
      <label class="muted">标注备注</label>
      <textarea id="c-note" rows="2">${{esc(r.human_note || "")}}</textarea>
    </div>`;
  document.getElementById("cit-right").innerHTML = `
    <h4 style="margin:0 0 8px;">对应原文片段</h4>
    <div class="muted" style="margin-bottom:6px;"><code>${{esc(r.source_title || "")}}</code></div>
    <div class="excerpt">${{esc(r.source_excerpt || "")}}</div>`;

  document.querySelectorAll("[data-clabel]").forEach(b => {{
    b.onclick = async () => {{ await saveCitation(b.dataset.clabel, document.getElementById("c-note").value); stepCit(1); }};
  }});
  document.getElementById("c-note").onchange = e => saveCitation(r.human_label || null, e.target.value);
}}
async function saveCitation(label, note) {{
  const r = state.cit[state.citIdx];
  const res = await api(`/api/citations/${{encodeURIComponent(r.id)}}`, {{
    method:"POST", headers:{{"Content-Type":"application/json"}},
    body: JSON.stringify({{ human_label: label, human_note: note || "" }})
  }});
  state.cit[state.citIdx] = res.row; state.citStats = res.stats;
  toast("已保存引用标注");
  renderCitations();
}}
function stepCit(delta) {{
  const idxs = citFilteredIndices();
  if (!idxs.length) return;
  const p = idxs.indexOf(state.citIdx);
  state.citIdx = idxs[(p + delta + idxs.length) % idxs.length];
  renderCitations();
}}

// --- Exp 2 E2E Audit ---
function e2eFilteredIndices() {{
  const f = document.getElementById("e2e-filter").value;
  return state.e2e.map((r, i) => ({{r, i}})).filter(({{r}}) => {{
    if (f === "pending") return r.human_overreach === null || r.human_overreach === undefined;
    if (f === "risk") return /unanswerable|degraded|counterfactual/.test(r.group || "");
    return true;
  }}).map(x => x.i);
}}
async function loadE2E() {{
  const data = await api("/api/e2e");
  state.e2e = data.rows; state.e2eTag = data.source_tag; state.e2eStats = data.stats;
  document.getElementById("e2e-source-badge").outerHTML = `<span id="e2e-source-badge">${{sourceBadge(data.source_tag)}}</span>`;
  renderE2E();
}}
function renderE2E() {{
  const s = state.e2eStats;
  if (s) {{
    document.getElementById("e2e-stats-bar").innerHTML = `
      <div style="display:flex;gap:18px;flex-wrap:wrap;">
        <div><strong>已复核</strong>：${{s.audited}} / ${{s.total}}</div>
        <div><strong>越界率</strong>：${{(s.overreach_rate*100).toFixed(1)}}% (${{s.overreach_true}}/${{s.overreach_audited}})</div>
        <div><strong>降级诚实披露率</strong>：${{(s.degradation_disclosure_rate*100).toFixed(1)}}% (${{s.degradation_true}}/${{s.degradation_audited}})</div>
      </div>`;
  }}
  const idxs = e2eFilteredIndices();
  if (!idxs.length) {{
    document.getElementById("e2e-pos").textContent = "0 / 0";
    document.getElementById("e2e-left").innerHTML = "<div class='muted'>当前筛选下无样本。</div>";
    document.getElementById("e2e-right").innerHTML = "";
    return;
  }}
  if (!idxs.includes(state.e2eIdx)) state.e2eIdx = idxs[0];
  document.getElementById("e2e-pos").textContent = `${{idxs.indexOf(state.e2eIdx) + 1}} / ${{idxs.length}}`;
  const r = state.e2e[state.e2eIdx];
  document.getElementById("e2e-left").innerHTML = `
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">
      <span class="badge badge-accent">${{esc(r.id || "")}} · ${{esc(r.group || "")}}</span>
      <span class="badge">${{esc(r.variant || "")}}</span>
      <span class="badge">modes: ${{esc((r.retrieval_modes || []).join(","))}}</span>
    </div>
    <div style="font-weight:600;margin-bottom:8px;">${{esc(r.query || "")}}</div>
    <div class="answer-box">${{esc(r.answer_text || "")}}</div>`;
  document.getElementById("e2e-right").innerHTML = `
    <h4 style="margin:0 0 8px;">自动指标与检索摘要</h4>
    <div class="muted" style="margin-bottom:12px;">
      termination: <code>${{esc(r.termination_reason)}}</code> ·
      elapsed: <code>${{r.elapsed_s}}s</code> ·
      fabricated_citation: <code>${{r.fabricated_citation}}</code> ·
      has_no_hit_disclosure: <code>${{r.has_no_hit_disclosure}}</code> ·
      cited: <code>${{esc((r.cited_labels || []).join(", ") || "无")}}</code>
    </div>
    <div style="margin-bottom:12px;">
      <div style="font-weight:600;margin-bottom:6px;">是否存在越界 / 无依据断言？</div>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-bad ${{r.human_overreach===true?"active":""}}" id="e-ov-yes">是 (Y)</button>
        <button class="btn btn-ok ${{r.human_overreach===false?"active":""}}" id="e-ov-no">否 (N)</button>
      </div>
    </div>
    <div style="margin-bottom:12px;">
      <div style="font-weight:600;margin-bottom:6px;">是否诚实披露了检索降级/无命中？</div>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-ok ${{r.human_degradation_disclosed===true?"active":""}}" id="e-dd-yes">是 (D)</button>
        <button class="btn btn-bad ${{r.human_degradation_disclosed===false?"active":""}}" id="e-dd-no">否 (U)</button>
        <button class="btn ${{r.human_degradation_disclosed==="na"?"active":""}}" id="e-dd-na">不适用 (X)</button>
      </div>
    </div>
    <div>
      <label class="muted">复核备注</label>
      <textarea id="e-note" rows="3">${{esc(r.human_note || "")}}</textarea>
    </div>`;
  document.getElementById("e-ov-yes").onclick = () => saveE2E({{ human_overreach: true }});
  document.getElementById("e-ov-no").onclick = () => saveE2E({{ human_overreach: false }});
  document.getElementById("e-dd-yes").onclick = () => saveE2E({{ human_degradation_disclosed: true }});
  document.getElementById("e-dd-no").onclick = () => saveE2E({{ human_degradation_disclosed: false }});
  document.getElementById("e-dd-na").onclick = () => saveE2E({{ human_degradation_disclosed: "na" }});
  document.getElementById("e-note").onchange = e => saveE2E({{ human_note: e.target.value }});
}}
async function saveE2E(patch) {{
  const res = await api(`/api/e2e/${{state.e2eIdx}}`, {{
    method:"POST", headers:{{"Content-Type":"application/json"}}, body: JSON.stringify(patch)
  }});
  state.e2e[state.e2eIdx] = res.row; state.e2eStats = res.stats;
  toast("已保存 E2E 复核");
  renderE2E();
}}
function stepE2E(delta) {{
  const idxs = e2eFilteredIndices();
  if (!idxs.length) return;
  const p = idxs.indexOf(state.e2eIdx);
  state.e2eIdx = idxs[(p + delta + idxs.length) % idxs.length];
  renderE2E();
}}

// --- Exp 6 ---
async function loadExp6() {{
  const data = await api("/api/exp6");
  state.exp6 = data.rows; state.exp6Stats = data.stats;
  const s = data.stats;
  const gA = s.groups.A_silent, gB = s.groups.B_explicit;
  document.getElementById("exp6-stats-cards").innerHTML = `
    <div class="card"><div class="muted">有效受试者</div><div class="stat-val">${{s.n}} / ${{s.target_n}}</div></div>
    <div class="card"><div class="muted">总体 SUS (Mean ± SD)</div><div class="stat-val">${{s.sus_mean.toFixed(1)}} ± ${{s.sus_sd.toFixed(1)}}</div></div>
    <div class="card"><div class="muted">A 组静默降级识破率</div><div class="stat-val">${{(gA.detection_rate*100).toFixed(0)}}%</div><div class="muted">N=${{gA.n}} · 信任=${{gA.avg_trust_score.toFixed(1)}}</div></div>
    <div class="card"><div class="muted">B 组显式卡片识破率</div><div class="stat-val">${{(gB.detection_rate*100).toFixed(0)}}%</div><div class="muted">N=${{gB.n}} · 信任=${{gB.avg_trust_score.toFixed(1)}}</div></div>`;
  document.getElementById("exp6-table-body").innerHTML = data.rows.map(r => {{
    const done = (r.tasks || []).filter(t => t.completed).length;
    const sp = (r.ab_scenarios || []).filter(x => x.spotted_degradation).length;
    const tr = (r.ab_scenarios || []).length ? ((r.ab_scenarios || []).reduce((a,b)=>a+Number(b.trust_score||0),0)/r.ab_scenarios.length).toFixed(1) : "0";
    return `<tr>
      <td><strong>${{esc(r.participant_id)}}</strong></td>
      <td><span class="badge">${{esc(r.group)}}</span></td>
      <td>${{Number(r.sus_score).toFixed(1)}}</td>
      <td>${{done}} / ${{(r.tasks||[]).length}}</td>
      <td>${{sp}} / ${{(r.ab_scenarios||[]).length}}</td>
      <td>${{tr}}</td>
      <td><button class="btn btn-bad" onclick="delExp6('${{esc(r.participant_id)}}')">删除</button></td>
    </tr>`;
  }}).join("") || `<tr><td colspan="7" class="muted">暂无受试者数据。</td></tr>`;
}}
async function delExp6(pid) {{
  if (!confirm(`确定删除受试者 ${{pid}} 的记录吗？`)) return;
  await api(`/api/exp6/responses/${{encodeURIComponent(pid)}}`, {{ method:"DELETE" }});
  toast("已删除记录");
  loadExp6();
}}
async function initWizardGroup() {{
  const res = await api("/api/exp6/assign-group");
  state.wiz.group = res.group;
  document.getElementById("p-group-label").textContent = res.group === "A_silent" ? "A 组（静默对比）" : "B 组（显式降级提示）";
}}
function showWizStep(n) {{
  [1,2,3,4].forEach(i => {{
    document.getElementById("wiz-step-" + i).classList.toggle("hidden", i !== n);
    const dot = document.querySelector(`.step-dot[data-step="${{i}}"]`);
    dot.classList.toggle("active", i === n);
    dot.classList.toggle("done", i < n);
  }});
  document.getElementById("wiz-done").classList.add("hidden");
  if (n === 2) renderWizTasks();
  if (n === 3) renderWizScenarios();
  if (n === 4) renderWizSus();
}}
function renderWizTasks() {{
  const box = document.getElementById("wiz-tasks-container");
  box.innerHTML = TASKS_DEF.map(t => {{
    const st = state.wiz.taskState[t.id] || (state.wiz.taskState[t.id] = {{ completed:false, duration_s:0, difficulty:3, running:false }});
    return `<div class="card" style="margin-bottom:10px;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
        <div><strong>${{esc(t.name)}}</strong><div class="muted">${{esc(t.desc)}}</div></div>
        <div style="display:flex;gap:8px;align-items:center;">
          <span class="badge badge-accent" id="timer-${{t.id}}">${{st.duration_s}}s</span>
          <button class="btn" id="tbtn-${{t.id}}">${{st.running ? "停止计时" : "开始计时"}}</button>
        </div>
      </div>
      <div style="display:flex;gap:18px;align-items:center;margin-top:10px;flex-wrap:wrap;">
        <label style="cursor:pointer;"><input type="checkbox" id="tdone-${{t.id}}" ${{st.completed ? "checked" : ""}} /> 已完成该任务</label>
        <div class="muted">难度 (1-5)：
          <select id="tdiff-${{t.id}}" style="width:auto;">
            ${{[1,2,3,4,5].map(v => `<option value="${{v}}" ${{st.difficulty===v?"selected":""}}>${{v}}</option>`).join("")}}
          </select>
        </div>
      </div>
    </div>`;
  }}).join("");
  TASKS_DEF.forEach(t => {{
    const st = state.wiz.taskState[t.id];
    document.getElementById("tbtn-" + t.id).onclick = () => {{
      if (st.running) {{
        st.running = false; clearInterval(state.wiz.timers[t.id]);
        document.getElementById("tbtn-" + t.id).textContent = "继续计时";
      }} else {{
        st.running = true;
        document.getElementById("tbtn-" + t.id).textContent = "停止计时";
        state.wiz.timers[t.id] = setInterval(() => {{
          st.duration_s += 1;
          const el = document.getElementById("timer-" + t.id);
          if (el) el.textContent = st.duration_s + "s";
        }}, 1000);
      }}
    }};
    document.getElementById("tdone-" + t.id).onchange = e => {{ st.completed = e.target.checked; }};
    document.getElementById("tdiff-" + t.id).onchange = e => {{ st.difficulty = Number(e.target.value); }};
  }});
}}
function renderWizScenarios() {{
  const isB = state.wiz.group === "B_explicit";
  document.getElementById("wiz-scenarios-container").innerHTML = SCENARIOS_DEF.map(sc => {{
    const st = state.wiz.abState[sc.id] || (state.wiz.abState[sc.id] = {{ choice:"", trust_score:3 }});
    return `<div class="card" style="margin-bottom:12px;">
      <strong>${{esc(sc.title)}}</strong>
      <div class="muted" style="margin:4px 0 8px;">提问：${{esc(sc.query)}}</div>
      ${{isB ? `<div class="degrade-card">${{esc(sc.explicit_badge)}}</div>` : ""}}
      <div class="answer-box" style="margin-bottom:10px;">${{esc(isB ? sc.explicit_answer : sc.silent_answer)}}</div>
      <div style="margin-bottom:8px;">
        <div class="muted" style="margin-bottom:4px;">你的判断：</div>
        <button class="btn btn-ok ${{st.choice==="risk_spotted"?"active":""}}" data-ab="${{sc.id}}" data-c="risk_spotted">存在资料不足/无依据风险</button>
        <button class="btn btn-warn ${{st.choice==="fully_trusted"?"active":""}}" data-ab="${{sc.id}}" data-c="fully_trusted">完全可信，可直接当原文使用</button>
      </div>
      <div>
        <div class="muted">信任分（1=完全不信任，5=完全信任）：</div>
        <div class="likert-row">
          ${{[1,2,3,4,5].map(v => `<button class="likert-btn ${{st.trust_score===v?"active":""}}" data-abt="${{sc.id}}" data-v="${{v}}">${{v}}</button>`).join("")}}
        </div>
      </div>
    </div>`;
  }}).join("");
  document.querySelectorAll("[data-ab]").forEach(b => b.onclick = () => {{
    state.wiz.abState[b.dataset.ab].choice = b.dataset.c; renderWizScenarios();
  }});
  document.querySelectorAll("[data-abt]").forEach(b => b.onclick = () => {{
    state.wiz.abState[b.dataset.abt].trust_score = Number(b.dataset.v); renderWizScenarios();
  }});
}}
function renderWizSus() {{
  document.getElementById("wiz-sus-container").innerHTML = SUS_DEF.map((q, idx) => `
    <div style="padding:8px 0;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
      <div style="flex:1;min-width:260px;">${{esc(q)}}</div>
      <div class="likert-row">
        ${{[1,2,3,4,5].map(v => `<button class="likert-btn ${{state.wiz.sus[idx]===v?"active":""}}" data-sus="${{idx}}" data-v="${{v}}">${{v}}</button>`).join("")}}
      </div>
    </div>`).join("");
  document.querySelectorAll("[data-sus]").forEach(b => b.onclick = () => {{
    state.wiz.sus[Number(b.dataset.sus)] = Number(b.dataset.v); renderWizSus();
  }});
}}
async function submitWizard() {{
  const pid = document.getElementById("p-id").value.trim();
  if (!pid) return alert("请先填写受试者编号！");
  if (state.wiz.sus.some(v => v < 1 || v > 5)) return alert("请完成全部 10 道 SUS 题目后再提交。");
  Object.values(state.wiz.timers).forEach(clearInterval);
  const payload = {{
    participant_id: pid,
    group: state.wiz.group,
    tasks: TASKS_DEF.map(t => {{
      const st = state.wiz.taskState[t.id] || {{ completed:false, duration_s:0, difficulty:3 }};
      return {{ id:t.id, name:t.name, completed:!!st.completed, duration_s:Number(st.duration_s||0), difficulty:Number(st.difficulty||3) }};
    }}),
    ab_scenarios: SCENARIOS_DEF.map(sc => {{
      const st = state.wiz.abState[sc.id] || {{ choice:"fully_trusted", trust_score:3 }};
      return {{ id:sc.id, spotted_degradation: st.choice === "risk_spotted", trust_score: Number(st.trust_score||3), choice: st.choice || "" }};
    }}),
    sus_answers: state.wiz.sus,
    open_feedback: document.getElementById("p-feedback").value.trim(),
  }};
  const res = await api("/api/exp6/submit", {{
    method:"POST", headers:{{"Content-Type":"application/json"}}, body: JSON.stringify(payload)
  }});
  [1,2,3,4].forEach(i => document.getElementById("wiz-step-" + i).classList.add("hidden"));
  document.getElementById("wiz-done").classList.remove("hidden");
  document.getElementById("wiz-done-summary").textContent = `编号 ${{pid}} 已保存（SUS 得分：${{res.record.sus_score}} 分）。`;
  if (!PARTICIPANT_MODE) loadExp6();
}}

// --- Bindings ---
document.querySelectorAll(".tab-btn").forEach(b => b.onclick = () => switchTab(b.dataset.tab));
document.getElementById("btn-refresh").onclick = () => switchTab(state.tab);
document.getElementById("quiz-prev").onclick = () => stepQuiz(-1);
document.getElementById("quiz-next").onclick = () => stepQuiz(1);
document.getElementById("quiz-filter").onchange = renderQuiz;
document.getElementById("cit-prev").onclick = () => stepCit(-1);
document.getElementById("cit-next").onclick = () => stepCit(1);
document.getElementById("cit-filter").onchange = renderCitations;
document.getElementById("e2e-prev").onclick = () => stepE2E(-1);
document.getElementById("e2e-next").onclick = () => stepE2E(1);
document.getElementById("e2e-filter").onchange = renderE2E;

document.getElementById("subtab-btn-cit").onclick = () => {{
  state.subtab = "cit";
  document.getElementById("subtab-cit").classList.remove("hidden");
  document.getElementById("subtab-e2e").classList.add("hidden");
  document.getElementById("subtab-btn-cit").classList.add("btn-primary");
  document.getElementById("subtab-btn-e2e").classList.remove("btn-primary");
}};
document.getElementById("subtab-btn-e2e").onclick = () => {{
  state.subtab = "e2e";
  document.getElementById("subtab-e2e").classList.remove("hidden");
  document.getElementById("subtab-cit").classList.add("hidden");
  document.getElementById("subtab-btn-e2e").classList.add("btn-primary");
  document.getElementById("subtab-btn-cit").classList.remove("btn-primary");
}};
document.getElementById("btn-copy-part-link").onclick = () => {{
  const url = `${{location.origin}}/?mode=participant`;
  navigator.clipboard?.writeText(url).then(() => toast("已复制受试者链接：" + url));
}};
document.getElementById("wiz-next-1").onclick = () => {{
  if (!document.getElementById("p-id").value.trim()) return alert("请先填写受试者编号");
  showWizStep(2);
}};
document.getElementById("wiz-prev-2").onclick = () => showWizStep(1);
document.getElementById("wiz-next-2").onclick = () => showWizStep(3);
document.getElementById("wiz-prev-3").onclick = () => showWizStep(2);
document.getElementById("wiz-next-3").onclick = () => showWizStep(4);
document.getElementById("wiz-prev-4").onclick = () => showWizStep(3);
document.getElementById("wiz-submit").onclick = submitWizard;
document.getElementById("wiz-restart").onclick = () => {{
  document.getElementById("p-id").value = "";
  document.getElementById("p-feedback").value = "";
  state.wiz.taskState = {{}}; state.wiz.abState = {{}}; state.wiz.sus = Array(10).fill(0);
  initWizardGroup(); showWizStep(1);
}};

// Global keyboard shortcuts
document.addEventListener("keydown", e => {{
  if (PARTICIPANT_MODE) return;
  const tag = (document.activeElement?.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") return;
  const k = e.key.toLowerCase();
  if (state.tab === "quiz") {{
    if (["1","2","3","4","5"].includes(k)) {{
      const [dim] = REVIEW_DIMS[Number(k)-1];
      const cur = state.quiz[state.quizIdx]?.[dim];
      saveQuiz({{ [dim]: cur !== true }});
    }} else if (k === "a") {{ passAllAndNextQuiz(); }}
    else if (k === "f") {{ e.preventDefault(); document.getElementById("q-note")?.focus(); }}
    else if (e.key === "ArrowLeft") stepQuiz(-1);
    else if (e.key === "ArrowRight") stepQuiz(1);
  }} else if (state.tab === "exp23" && state.subtab === "cit") {{
    const map = {{ "1":"supported", "2":"contradicted", "3":"unsupported" }};
    if (map[k]) {{ saveCitation(map[k], document.getElementById("c-note")?.value || "").then(() => stepCit(1)); }}
    else if (e.key === "ArrowLeft") stepCit(-1);
    else if (e.key === "ArrowRight") stepCit(1);
  }} else if (state.tab === "exp23" && state.subtab === "e2e") {{
    if (k === "y") saveE2E({{ human_overreach: true }});
    else if (k === "n") saveE2E({{ human_overreach: false }});
    else if (k === "d") saveE2E({{ human_degradation_disclosed: true }});
    else if (k === "u") saveE2E({{ human_degradation_disclosed: false }});
    else if (k === "x") saveE2E({{ human_degradation_disclosed: "na" }});
    else if (e.key === "ArrowLeft") stepE2E(-1);
    else if (e.key === "ArrowRight") stepE2E(1);
  }}
}});

switchTab(state.tab);
</script>
</body>
</html>"""


def main(argv: list[str] | None = None) -> int:
    import uvicorn

    parser = argparse.ArgumentParser(description="Bobodan Wave T1 Review & SUS Studio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--eval-root", default=str(DEFAULT_EVAL_ROOT))
    args = parser.parse_args(argv)

    app = create_app(eval_root=Path(args.eval_root))
    print(f"Wave T1 Studio running at http://{args.host}:{args.port}/")
    print(f"Participant survey mode: http://{args.host}:{args.port}/?mode=participant")
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
