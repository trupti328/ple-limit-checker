"""Fails when a commit would publish the contest's practice data.

Practice tasks that export whole folders copy the task's own input files into `artifacts/`; trajectories and
run folders quote them too. Usage: check_public.py [REPO]   (reads the files git tracks)
"""

import pathlib
import re
import subprocess
import sys

BANNED = [
    (re.compile(r"(^|/)\.apps_data/"), "a copy of a task's own application data"),
    (re.compile(r"(^|/)trajectory\.json$"), "a run log that quotes the task"),
    (re.compile(r"^artifacts/(?!(manifest\.json|\.gitattributes|\.gitignore)$|[a-z0-9-]+/(final_message\.md|deleted\.txt)$"
                r"|[a-z0-9-]+/files/(filesystem/){1,2}[^/]+/output/submission\.zip$"
                r"|[a-z0-9-]+/files/app/files/[^/]+/(output/solution\.py|submission/model\.ifc)$)"),
     "more than the one file that the task asks the agent to write"),
    (re.compile(r"(^|/)(runs|tasks|full)/"), "a run or task folder"),
    (re.compile(r"(^|/)(instruction\.md|task\.toml|wiki_dump\.sql)$"), "a task file"),
    (re.compile(r"\.(pem|key|env)$"), "a key file"),
]
ALLOWED: set[str] = set()


def problems(names: list[str]) -> list[str]:
    return [f"{n}: {why}" for n in names if n not in ALLOWED for rule, why in BANNED if rule.search(n)]


if __name__ == "__main__":
    repo = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    tracked = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], check=True, capture_output=True, text=True).stdout
    bad = problems([n for n in tracked.split("\0") if n])
    print("\n".join(bad) or "ok: no practice data, run logs or keys are tracked")
    sys.exit(bool(bad))
