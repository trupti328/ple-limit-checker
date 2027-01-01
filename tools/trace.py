"""Says every half minute how far a practice run has come, in numbers only, so that a stuck job can be explained.

The run's own logs can quote the contest's practice data, so they stay on the runner. This reads them and prints
counts: model calls made, containers up, whether our program started, tools found, files written.

Usage: trace.py RUNS_DIR SPEND_LOG     prints TRACE lines until it is stopped
"""

import json
import pathlib
import re
import subprocess
import sys
import time

MARKS = {  # fixed phrases of our own program and the kit, counted and never printed with their line
    "started": r"task: workdir", "tool_servers": r"MCP server [^\n:]{1,80}: \d+ tools",
    "servers_down": r"MCP server [^\n]{1,80} unavailable", "finished": r"METRIC \{", "errors": r"Traceback \(most recent",
}


def count(folder: pathlib.Path) -> dict:
    found, files = dict.fromkeys(MARKS, 0), 0
    for p in folder.rglob("*") if folder.is_dir() else []:
        if not p.is_file():
            continue
        files += 1
        if p.suffix in (".log", ".txt", ".jsonl", "") and p.stat().st_size < 20_000_000:
            text = p.read_text(errors="replace")
            for k, mark in MARKS.items():
                found[k] += len(re.findall(mark, text))
    return {**found, "files": files}


def run(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def line(folder: str, spend: str) -> dict:
    calls = pathlib.Path(spend)
    return {"model_calls": len(calls.read_text().splitlines()) if calls.is_file() else 0,
            "containers": len(run("docker", "ps", "-q").split()), "images": len(run("docker", "images", "-q").split()),
            "building": int("buildx" in run("ps", "-eo", "args") or "docker build" in run("ps", "-eo", "args")),
            **count(pathlib.Path(folder))}


if __name__ == "__main__":
    began = time.time()
    while True:
        try:
            print("TRACE", json.dumps({"seconds": round(time.time() - began), **line(*sys.argv[1:3])}), flush=True)
        except OSError:
            pass  # a file went away while it was read
        time.sleep(30)
