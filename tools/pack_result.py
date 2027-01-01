"""Splits one run into a small public score file and a locked full result.

This repository's run pages are public, and the contest forbids publishing its practice data. A run's
files, logs and trajectory can all quote that data, so only the numbers below leave the runner readable.
Everything else goes into `full.tar.gz.enc`, which only the holder of the private key can open.

Usage: pack_result.py RUN_DIR OUT_DIR [LOG ...]      (open one again with open_result.sh)
"""

import json
import os
import pathlib
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
NUMBERS = ("score", "reward", "cost_usd", "minutes", "seconds", "input_tokens", "output_tokens", "cached_tokens")
WORD = re.compile(r"[a-z0-9][a-z0-9 _-]{0,40}")


def public_scores(results: dict) -> dict:
    """Keeps numbers and short fixed words. Free text (`status`, judge notes) is dropped: it can quote a task."""
    tasks = []
    for row in results.get("tasks", []):
        kept = {k: row[k] for k in NUMBERS if isinstance(row.get(k), (int, float)) and not isinstance(row[k], bool)}
        for k in ("id", "kind"):
            if isinstance(row.get(k), str) and WORD.fullmatch(row[k]):
                kept[k] = row[k]
        tasks.append(kept)
    score = results.get("score")
    return {"score": score if isinstance(score, (int, float)) else None, "complete": results.get("complete") is True, "tasks": tasks}


def scrub(data: bytes) -> bytes:
    for name in ("GEMINI_API_KEY", "HF_TOKEN", "MODEL_PROXY_KEY"):
        value = os.environ.get(name, "").encode()
        if len(value) > 8:
            data = data.replace(value, b"[" + name.encode() + b"]")
    return data


def lock(paths: list[pathlib.Path], target: pathlib.Path, public_key: pathlib.Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        bundle, key = tmp / "full.tar.gz", tmp / "key"
        with tarfile.open(bundle, "w:gz") as tar:
            for path in paths:
                if path.is_file() and path.suffix == ".log":
                    clean = tmp / path.name
                    clean.write_bytes(scrub(path.read_bytes()))
                    tar.add(clean, arcname=path.name)
                elif path.exists():
                    tar.add(path, arcname=path.name)
        key.write_text(secrets.token_hex(32))
        key.chmod(0o600)
        subprocess.run(
            ["openssl", "enc", "-aes-256-ctr", "-pbkdf2", "-iter", "100000", "-salt",
             "-in", bundle, "-out", target / "full.tar.gz.enc", "-pass", f"file:{key}"], check=True)
        subprocess.run(
            ["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", public_key, "-pkeyopt", "rsa_padding_mode:oaep",
             "-pkeyopt", "rsa_oaep_md:sha256", "-in", key, "-out", target / "full.key.enc"], check=True)


def main(run: str, out: str, *logs: str) -> None:
    target = pathlib.Path(out)
    target.mkdir(parents=True, exist_ok=True)
    folder = pathlib.Path(run) if run else None
    found = folder / "results.json" if folder else None
    scores = public_scores(json.loads(found.read_text())) if found and found.is_file() else {"score": None, "complete": False, "tasks": []}
    (target / "scores.json").write_text(json.dumps(scores, indent=2) + "\n")
    print(json.dumps(scores))
    lock([p for p in [folder, *map(pathlib.Path, logs)] if p], target, HERE / "results_public.pem")


if __name__ == "__main__":
    main(*sys.argv[1:])
