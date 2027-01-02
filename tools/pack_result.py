"""Turns one practice run into the few numbers that may be shown in public.

This repository's run pages are public, and the contest forbids publishing its practice data. A run's
files, logs and trajectory can all quote that data, so nothing but fixed words and numbers leaves the
runner: Google's score, and the harness's own counters (its METRIC lines). There is no download.

Usage: pack_result.py RUN_DIR CAP_USD [LOG ...]     prints SCORES, METRIC, LEDGER and ERRORS lines
"""

import json
import math
import os
import pathlib
import re
import sys

NUMBERS = ("score", "reward", "minutes", "seconds")
WORD = re.compile(r"[a-z0-9][a-z0-9 _-]{0,40}")
COUNTER = re.compile(r"[a-z][a-z0-9_]{1,30}")
METRIC = re.compile(r"METRIC (\{[^{}\n]{2,2000}\})")
ERROR = re.compile(r"\b([A-Z][A-Za-z]{2,40}(?:Error|Exception|Timeout))\b")
JUDGE_RESERVE = 0.25  # dollars set aside for the marking model when the proxy's own count is missing
PRICES = (1.5, 7.5, 0.075)  # gemini-helium, dollars per million tokens: input, output, cached input


def proxy_usd(path: str | None) -> tuple[float, int]:
    """What every call through the proxy cost, the marking model's included (tools/spend_log.py), and how many."""
    total, calls = 0.0, 0
    for line in pathlib.Path(path).read_text().splitlines() if path and pathlib.Path(path).is_file() else []:
        try:
            row = json.loads(line)
            out = max(row["output"], row["total"] - row["input"])  # thinking is sometimes only in the total
            total += ((row["input"] - row["cached"]) * PRICES[0] + out * PRICES[1] + row["cached"] * PRICES[2]) / 1e6
            calls += 1
        except (ValueError, KeyError, TypeError):
            continue
    return total, calls


def number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def public_scores(results: dict) -> dict:
    """Keeps numbers and short fixed words. Free text (`status`, judge notes) is dropped: it can quote a task."""
    tasks = []
    for row in results.get("tasks", []):
        kept = {k: row[k] for k in NUMBERS if number(row.get(k))}
        for k in ("id", "kind"):
            if isinstance(row.get(k), str) and WORD.fullmatch(row[k]):
                kept[k] = row[k]
        tasks.append(kept)
    score = results.get("score")
    return {"score": score if number(score) else None, "complete": results.get("complete") is True, "tasks": tasks}


def counters(text: str) -> dict:
    """The harness's own counters, the largest seen of each. Numbers only, under plain names."""
    found = {}
    for line in METRIC.findall(text.replace('\\"', '"')):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        for k, v in row.items():
            if COUNTER.fullmatch(k) and number(v):
                found[k] = max(found.get(k, v), v)
    return found


def error_names(text: str) -> dict:
    """Class names of errors and how often each appears. Never the message."""
    seen = {}
    for name in ERROR.findall(text):
        seen[name] = seen.get(name, 0) + 1
    return dict(sorted(seen.items(), key=lambda x: -x[1])[:12])


def texts(run: pathlib.Path | None, logs: list[str]):
    for p in [*(sorted(run.rglob("*")) if run and run.is_dir() else []), *map(pathlib.Path, logs)]:
        if p.is_file() and p.suffix in (".log", ".txt", ".json", ".jsonl", "") and p.stat().st_size < 200_000_000:
            yield p.read_text(encoding="utf-8", errors="replace")


def main(run: str, cap: str, *logs: str) -> None:
    folder = pathlib.Path(run) if run else None
    found = folder / "results.json" if folder else None
    ok = bool(found and found.is_file())
    print("SCORES " + json.dumps(public_scores(json.loads(found.read_text())) if ok else {"score": None, "complete": False, "tasks": []}))
    count, errors = {}, {}
    for text in texts(folder, list(logs)):
        for k, v in counters(text).items():
            count[k] = max(count.get(k, v), v)
        for k, v in error_names(text).items():
            errors[k] = errors.get(k, 0) + v
    everything, calls = proxy_usd(os.environ.get("SPEND_LOG"))
    count.update(all_usd=round(everything, 4), all_calls=calls)
    print("METRIC " + json.dumps(count))
    print("ERRORS " + json.dumps(errors))
    if float(cap) > 0:
        # with no counter to go by, the whole limit is taken as spent
        if "usd" not in count:
            spent = float(cap) + JUDGE_RESERVE
        elif count.get("on_plan"):  # solved on a subscription: only the marking cost money
            spent = everything * 1.05 if calls else JUDGE_RESERVE
        elif everything >= 0.9 * count["usd"] > 0:
            spent = everything * 1.05
        else:
            spent = count["usd"] * 1.05 + JUDGE_RESERVE
        print(f"LEDGER {spent:.2f}")


if __name__ == "__main__":
    main(*sys.argv[1:])
