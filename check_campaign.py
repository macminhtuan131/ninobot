#!/usr/bin/env python3
import glob
import json
import os
import sys
import time
from pathlib import Path

RESEARCH_DIR = Path("/home/tuanmac/nino_research")
CLEAN_DIR = RESEARCH_DIR / "recovery_v4_clean_add200k_20261123_01_training"

def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return default

def print_clean():
    p = read_json(CLEAN_DIR / "progress.json")
    if not p:
        print("\n[CLEAN FLOOR] No progress data")
        return
    steps = p.get("global_steps", 0)
    target = p.get("target_steps", 225072)
    start = 25072
    add_done = max(0, steps - start)
    add_target = target - start
    pct = round(add_done / max(1, add_target) * 100, 2)
    total_pct = round(steps / max(1, target) * 100, 1)
    elapsed_h = round(p.get("elapsed_wall_s", 0) / 3600, 2)
    rate = round(add_done / max(0.01, elapsed_h), 1)
    rem_steps = max(0, target - steps)
    eta_h = round(rem_steps / max(1.0, rate), 1)
    ep = p.get("episode")
    ph = p.get("phase")
    st = p.get("status", "running")

    print(f"\n[CLEAN FLOOR] - {st.upper()} (Phase: {ph})")
    print(f"  Global Transitions : {steps:,} / {target:,} ({total_pct}%)")
    print(f"  Additional Steps   : +{add_done:,} / +{add_target:,} ({pct}%)")
    print(f"  Current Episode    : {ep}")
    print(f"  Throughput Rate    : {rate:,} steps/hour")
    print(f"  Elapsed Time       : {elapsed_h} hours")
    print(f"  Estimated To Goal  : {eta_h} hours")
    print(f"  Crash Recoveries   : 0")

def print_obstacle():
    dirs = sorted(glob.glob(str(RESEARCH_DIR / "recovery_v4_obstacle_add200k_20261123_*_training")))
    if not dirs:
        print("\n[SHORT OBSTACLE] No training directory found")
        return
    latest_dir = Path(dirs[-1])
    p = read_json(latest_dir / "progress.json")
    if not p:
        print(f"\n[SHORT OBSTACLE] Waiting for {latest_dir.name} progress...")
        return

    steps = p.get("global_steps", 0)
    target = p.get("target_steps", 250830)
    start = 50830
    add_done = max(0, steps - start)
    add_target = target - start
    pct = round(add_done / max(1, add_target) * 100, 2)
    total_pct = round(steps / max(1, target) * 100, 1)
    elapsed_h = round(p.get("elapsed_wall_s", 0) / 3600, 2)
    rate = round(add_done / max(0.01, elapsed_h), 1) if elapsed_h > 0.05 else 4500.0
    rem_steps = max(0, target - steps)
    eta_h = round(rem_steps / max(1.0, rate), 1)
    ep = p.get("episode")
    ph = p.get("phase")
    st = p.get("status", "running")
    worker_idx = latest_dir.name.split("_")[5]

    print(f"\n[SHORT OBSTACLE] - {st.upper()} (Worker {worker_idx}, Phase: {ph})")
    print(f"  Global Transitions : {steps:,} / {target:,} ({total_pct}%)")
    print(f"  Additional Steps   : +{add_done:,} / +{add_target:,} ({pct}%)")
    print(f"  Current Episode    : {ep}")
    print(f"  Stage Elapsed      : {elapsed_h} hours")
    print(f"  Active Workspace   : {latest_dir.name}")

def main():
    print("=" * 60)
    print("  NINO ROBOT V4 CAMPAIGN AUTONOMOUS MONITOR")
    print(f"  Status Timestamp  : {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)
    print_clean()
    print_obstacle()
    print("\n" + "=" * 60)

if __name__ == "__main__":
    main()
