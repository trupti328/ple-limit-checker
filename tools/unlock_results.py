"""Opens a locked practice run on the entrant's own computer, into a new folder outside the repository.

Usage: unlock_results.py RUN.cms PRIVATE_KEY.pem NEW_FOLDER
"""

import pathlib
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent


def unlock(locked: pathlib.Path, key: pathlib.Path, folder: pathlib.Path) -> int:
    """Returns how many files came out."""
    folder = folder.resolve()
    if folder == ROOT or ROOT in folder.parents:
        raise SystemExit("choose a folder outside the repository: these files may not be published")
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit("choose a new, empty folder")
    with tempfile.TemporaryDirectory() as tmp:
        bundle = pathlib.Path(tmp) / "bundle.tar.gz"
        done = subprocess.run(["openssl", "cms", "-decrypt", "-binary", "-inform", "DER", "-in", str(locked), "-inkey", str(key),
                               "-out", str(bundle)], capture_output=True, text=True)
        if done.returncode:
            raise SystemExit("this key does not open this file, or the file was changed")
        folder.mkdir(parents=True, exist_ok=True)
        with tarfile.open(bundle) as tar:
            tar.extractall(folder, filter="data")  # refuses paths that lead out of the folder
    return sum(1 for p in folder.rglob("*") if p.is_file())


if __name__ == "__main__":
    print(unlock(*map(pathlib.Path, sys.argv[1:4])), "files in", sys.argv[3])
