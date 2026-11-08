#!/usr/bin/env python3
"""Evaluate final patches with the hidden tests (Procedure step 7).

Builds one predictions file per (policy, repeat) from result.json files, runs the
official swebench harness on each, and writes <out>/eval/resolved.json:
    {"fixed_rep0": [resolved instance ids], "controller_rep0": [...], ...}

    python scripts/evaluate.py --stage pilot --max-workers 4
"""
import argparse
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import yaml


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/experiment.yaml")
    ap.add_argument("--stage", choices=["pilot", "main"], required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-workers", type=int, default=4)
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text())
    out = Path(args.out or f"results/{cfg['experiment']}")
    eval_dir = out / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)

    groups: dict[str, list[dict]] = defaultdict(list)
    for f in sorted((out / args.stage).glob("*/*/rep*/result.json")):
        r = json.loads(f.read_text())
        groups[f"{r['policy']}_rep{r['rep']}"].append(r)

    resolved_path = eval_dir / "resolved.json"
    resolved = json.loads(resolved_path.read_text()) if resolved_path.exists() else {}
    for name, runs in groups.items():
        key = f"{args.stage}:{name}"
        preds_path = eval_dir / f"{args.stage}_{name}.jsonl"
        with preds_path.open("w") as f:
            for r in runs:
                f.write(json.dumps({"instance_id": r["instance_id"], "model_name_or_path": name,
                                    "model_patch": r["patch"]}) + "\n")
        run_id = f"{cfg['experiment']}_{args.stage}"
        cmd = [sys.executable, "-m", "swebench.harness.run_evaluation",
               "--dataset_name", cfg["dataset"]["name"], "--split", cfg["dataset"]["split"],
               "--predictions_path", str(preds_path), "--max_workers", str(args.max_workers),
               "--run_id", run_id, "--report_dir", str(eval_dir),
               "--instance_ids", *[r["instance_id"] for r in runs]]
        print("running:", " ".join(cmd[:8]), "...", flush=True)
        subprocess.run(cmd, check=True)
        report = json.loads((eval_dir / f"{name.replace('/', '__')}.{run_id}.json").read_text())
        resolved[key] = sorted(report.get("resolved_ids", []))
        print(f"{key}: resolved {len(resolved[key])}/{len(runs)}")

    resolved_path.write_text(json.dumps(resolved, indent=2))


if __name__ == "__main__":
    main()
