"""Fails when a commit would publish the contest's practice data.

Practice tasks that export whole folders copy the task's own input files into `artifacts/`; trajectories and
run folders quote them too. A file that check_export.py compared with the task and found to be this agent's own work is
listed by its fingerprint in artifacts/cleared.txt, and only that exact content may pass. Usage: check_public.py [REPO]   (reads the files git tracks)
"""

import hashlib
import pathlib
import re
import subprocess
import sys

OTHER = "more than the one file that the task asks the agent to write"
CLEARED = "artifacts/cleared.txt"  # in there, because files outside artifacts/ count as the harness
BANNED = [
    (re.compile(r"(^|/)\.apps_data/"), "a copy of a task's own application data"),
    (re.compile(r"(^|/)trajectory\.json$"), "a run log that quotes the task"),
    (re.compile(r"^artifacts/(?!(manifest\.json|cleared\.txt|\.gitattributes|\.gitignore)$|[a-z0-9-]+/(final_message\.md|deleted\.txt)$"
                r"|[a-z0-9-]+/files/(filesystem/){1,2}[^/]+/output/submission\.zip$"
                r"|[a-z0-9-]+/files/app/files/[^/]+/(output/solution\.py|submission/model\.ifc)$)"),
     OTHER),
    (re.compile(r"(^|/)(runs|tasks|full)/"), "a run or task folder"),
    (re.compile(r"(^|/)(instruction\.md|task\.toml|wiki_dump\.sql)$"), "a task file"),
    (re.compile(r"\.(pem|key|env)$"), "a key file"),
]
ALLOWED: set[str] = set()


def problems(names: list[str], own: frozenset[str] | set[str] = frozenset()) -> list[str]:
    """own: names whose content was compared with the task. That answers only the question of whose file it is."""
    return [f"{n}: {why}" for n in names if n not in ALLOWED for rule, why in BANNED
            if rule.search(n) and not (why == OTHER and n in own)]


def compared(repo: pathlib.Path, names: list[str]) -> set[str]:
    """Names of the tracked files whose exact content is on the cleared list."""
    listed = repo / CLEARED
    known = set(listed.read_text().split()) if listed.is_file() else set()
    return {n for n in names if n.startswith("artifacts/") and (repo / n).is_file() and not (repo / n).is_symlink()
            and hashlib.sha256((repo / n).read_bytes()).hexdigest() in known}


if __name__ == "__main__":
    repo = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    tracked = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], check=True, capture_output=True, text=True).stdout
    files = [n for n in tracked.split("\0") if n]
    bad = problems(files, compared(repo, files))
    print("\n".join(bad) or "ok: no practice data, run logs or keys are tracked")
    sys.exit(bool(bad))
