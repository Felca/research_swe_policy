#!/usr/bin/env python3
"""Compute metrics from run results + hidden-test outcomes.

Per policy: resolve rate, mean cost, cost per resolved task, tokens, rounds, steps,
stop-reason mix. Paired comparison (controller - fixed) uses task-level means over
repeats and a seeded bootstrap over tasks. Also reports run-to-run variability.

    python scripts/analyze.py --stage pilot
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import yaml


def bootstrap_ci(x: np.ndarray, seed: int, n: int = 10_000) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    means = rng.choice(x, size=(n, len(x)), replace=True).mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/experiment.yaml")
    ap.add_argument("--stage", choices=["pilot", "main"], required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text())
    out = Path(args.out or f"results/{cfg['experiment']}")
    resolved = json.loads((out / "eval" / "resolved.json").read_text())

    runs = []
    for f in sorted((out / args.stage).glob("*/*/rep*/result.json")):
        r = json.loads(f.read_text())
        r["resolved"] = r["instance_id"] in set(resolved.get(f"{args.stage}:{r['policy']}_rep{r['rep']}", []))
        runs.append(r)
    if not runs:
        raise SystemExit("no results found")

    by_policy = defaultdict(list)
    for r in runs:
        by_policy[r["policy"]].append(r)

    summary = {"stage": args.stage, "policies": {}}
    for pol, rs in by_policy.items():
        cost = np.array([r["cost_usd"] for r in rs])
        res = np.array([r["resolved"] for r in rs], dtype=float)
        summary["policies"][pol] = {
            "n_runs": len(rs),
            "resolve_rate": res.mean(),
            "mean_cost_usd": cost.mean(),
            "total_cost_usd": cost.sum(),
            "cost_per_resolved_usd": cost.sum() / res.sum() if res.sum() else None,
            "mean_input_tokens": float(np.mean([r["input_tokens"] for r in rs])),
            "mean_output_tokens": float(np.mean([r["output_tokens"] for r in rs])),
            "mean_rounds": float(np.mean([r["rounds"] for r in rs])),
            "mean_steps": float(np.mean([r["total_steps"] for r in rs])),
            "empty_patch_rate": float(np.mean([not r["patch"].strip() for r in rs])),
            "stop_reasons": dict(Counter(r["stop_reason"] for r in rs)),
        }

    # Paired comparison at task level (average repeats first so tasks are the unit).
    per_task = defaultdict(lambda: defaultdict(lambda: {"res": [], "cost": []}))
    for r in runs:
        d = per_task[r["instance_id"]][r["policy"]]
        d["res"].append(float(r["resolved"]))
        d["cost"].append(r["cost_usd"])
    tasks = [t for t, d in per_task.items() if "fixed" in d and "controller" in d]
    if tasks:
        d_res = np.array([np.mean(per_task[t]["controller"]["res"]) - np.mean(per_task[t]["fixed"]["res"]) for t in tasks])
        d_cost = np.array([np.mean(per_task[t]["controller"]["cost"]) - np.mean(per_task[t]["fixed"]["cost"]) for t in tasks])
        summary["paired_controller_minus_fixed"] = {
            "n_tasks": len(tasks),
            "resolve_rate_diff": float(d_res.mean()), "resolve_rate_diff_ci95": bootstrap_ci(d_res, cfg["seed"]),
            "cost_diff_usd": float(d_cost.mean()), "cost_diff_ci95": bootstrap_ci(d_cost, cfg["seed"] + 1),
        }
        # Variability across repeats (pilot input for sizing the main run).
        var = {}
        for pol in ("fixed", "controller"):
            sds = [np.std(per_task[t][pol]["cost"], ddof=1) for t in tasks if len(per_task[t][pol]["cost"]) > 1]
            flips = [0.0 < np.mean(per_task[t][pol]["res"]) < 1.0 for t in tasks if len(per_task[t][pol]["res"]) > 1]
            var[pol] = {"mean_within_task_cost_sd": float(np.mean(sds)) if sds else None,
                        "share_tasks_with_mixed_outcomes": float(np.mean(flips)) if flips else None,
                        "sd_of_task_cost_diff": float(d_cost.std(ddof=1)) if len(d_cost) > 1 else None}
        summary["variability"] = var

    (out / f"summary_{args.stage}.json").write_text(json.dumps(summary, indent=2, default=float))
    print(json.dumps(summary, indent=2, default=float))


if __name__ == "__main__":
    main()
