"""Stops paid practice runs before they could pass the agreed total.

Adds up what earlier paid runs cost, from the LEDGER line each one prints. A paid task without that line
(it crashed, or its log is gone) counts at its full limit. The new run may start only when everything it is
allowed to spend still fits in budget.json.

Usage: ledger.py TASK_COUNT CAP_USD      needs gh, GH_TOKEN and GITHUB_REPOSITORY; exits 1 to stop the run
"""

import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESERVE = 0.25  # see pack_result.JUDGE_RESERVE
JOB = re.compile(r"paid (\d+(?:\.\d+)?)")


def gh(path: str) -> str:
    return subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout


def job_cost(name: str, log: str | None, started: bool) -> float:
    """What one job of an earlier run cost. Its name holds its limit: '... paid 3'. Free jobs cost nothing."""
    cap = JOB.search(name)
    if not cap or not started:
        return 0.0
    lines = re.findall(r"LEDGER (\d+(?:\.\d+)?)\s*$", log or "", re.M)
    return float(lines[-1]) if lines else float(cap.group(1)) + RESERVE


def decide(spent: float, tasks: int, cap: float, total: float) -> tuple[bool, str]:
    need = tasks * (cap + RESERVE)
    left = total - spent
    words = f"agreed ${total:.2f}, spent ${spent:.2f}, this run could spend ${need:.2f}"
    return need <= left + 1e-9, words


def spent_so_far(repo: str, current: str) -> float:
    total, page = 0.0, 1
    while True:
        runs = json.loads(gh(f"repos/{repo}/actions/workflows/dev-run.yml/runs?per_page=100&page={page}"))["workflow_runs"]
        for run in runs:
            if str(run["id"]) == current:
                continue
            for attempt in range(1, int(run.get("run_attempt") or 1) + 1):
                jobs = json.loads(gh(f"repos/{repo}/actions/runs/{run['id']}/attempts/{attempt}/jobs?per_page=100"))["jobs"]
                for job in jobs:
                    if not JOB.search(job["name"]):
                        continue
                    started = bool(job.get("steps")) and job.get("conclusion") != "skipped"
                    try:
                        log = gh(f"repos/{repo}/actions/jobs/{job['id']}/logs") if started else None
                    except subprocess.CalledProcessError:
                        log = None
                    total += job_cost(job["name"], log, started)
        if len(runs) < 100:
            return total
        page += 1


if __name__ == "__main__":
    agreed = float(json.loads((ROOT / "budget.json").read_text())["total_usd"])
    fits, said = decide(spent_so_far(os.environ["GITHUB_REPOSITORY"], os.environ.get("GITHUB_RUN_ID", "")),
                        int(sys.argv[1]), float(sys.argv[2]), agreed)
    print(said)
    if not fits:
        print("::error::stopped before spending: this run could pass the agreed total")
        sys.exit(1)
