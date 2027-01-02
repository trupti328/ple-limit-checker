"""Looks at what a practice run would hand in, and says whether it holds only this agent's own work.

The contest wants each practice task's finished files committed. Some tasks also export copies of their input
files, which may not be published. This opens the exported folder, zips included, and compares it with the task's
own files. It prints numbers only, and exits 1 when anything in the folder came from the task.

Some tasks may save under any name, so a path alone cannot say whose work a file is. When the whole folder passes, the
fingerprint of each file goes into CLEARED, and check_public.py lets exactly those files be committed.

Usage: check_export.py ARTIFACTS_DIR TASK_ID TASK_FOLDER [CLEARED]
"""

import hashlib
import io
import json
import pathlib
import re
import sys
import tarfile
import zipfile

SMALL = 200  # bytes: shorter files can be equal by chance
LINE = 60  # characters: shorter lines are common words
COPIED_LINES = 25  # quoting the rules that a limit comes from is part of the work; whole pages are not


def contents(name: str, data: bytes, depth: int = 0):
    """Yields (name, bytes) for a file and for everything inside it when it is an archive."""
    yield name, data
    if depth > 3:
        return
    try:
        if data[:4] == b"PK\x03\x04":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for i in z.infolist():
                    if not i.is_dir() and i.file_size < 200_000_000:
                        yield from contents(f"{name}!{i.filename}", z.read(i), depth + 1)
        elif re.search(r"\.(tar|tgz|tar\.\w+)$", name):
            with tarfile.open(fileobj=io.BytesIO(data)) as t:
                for m in t:
                    if m.isfile() and m.size < 200_000_000:
                        yield from contents(f"{name}!{m.name}", t.extractfile(m).read(), depth + 1)
    except (zipfile.BadZipFile, tarfile.TarError, OSError, RuntimeError, EOFError):
        return


def under(folder: pathlib.Path):
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.is_symlink():
            yield from contents(str(p.relative_to(folder)), p.read_bytes())


def lines(data: bytes) -> set[str]:
    if b"\0" in data[:4096]:
        return set()
    text = re.sub(r"[ \t]+", " ", data.decode("utf-8", "replace"))
    return {s.strip() for s in text.splitlines() if len(s.strip()) >= LINE}


def look(folder: pathlib.Path, source: pathlib.Path) -> dict[str, int]:
    hashes, known, inputs = set(), set(), 0
    for _, data in under(source):
        inputs += 1
        if len(data) >= SMALL:
            hashes.add(hashlib.sha256(data).digest())
        known |= lines(data)
    n = {"files": 0, "bytes": 0, "same_as_input": 0, "app_data": 0, "copied_lines": 0, "input_files": inputs}
    for name, data in under(folder):
        if "!" not in name:
            n["files"] += 1
            n["bytes"] += len(data)
        n["same_as_input"] += len(data) >= SMALL and hashlib.sha256(data).digest() in hashes
        n["app_data"] += ".apps_data/" in name
        n["copied_lines"] += len(lines(data) & known)
    return n


def own_work(n: dict[str, int]) -> bool:
    return bool(n["files"] and n["input_files"] and not n["same_as_input"] and not n["app_data"]
                and n["copied_lines"] <= COPIED_LINES)


def clear(folder: pathlib.Path, cleared: pathlib.Path) -> None:
    """Adds the fingerprint of every file in a folder that passed."""
    have = set(cleared.read_text().split()) if cleared.is_file() else set()
    have |= {hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file() and not p.is_symlink()}
    cleared.write_text("\n".join(sorted(have)) + "\n")


if __name__ == "__main__":
    found = look(pathlib.Path(sys.argv[1]) / sys.argv[2], pathlib.Path(sys.argv[3]))
    if len(sys.argv) > 4 and own_work(found):
        clear(pathlib.Path(sys.argv[1]) / sys.argv[2], pathlib.Path(sys.argv[4]))
    print("EXPORT " + json.dumps({**found, "own_work": int(own_work(found))}))
    sys.exit(not own_work(found))
