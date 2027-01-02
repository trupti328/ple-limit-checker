"""Packs a practice run's files and locks them, so that only the holder of the private key can open them.

The run page is public, and the files quote the contest's practice data. So they leave the runner only inside a file
that is encrypted for tools/results_public.crt. The private half never comes near the repository or GitHub.

Usage: lock_results.py OUT.cms PATH...     prints one line of numbers
       lock_results.py --test              locks and checks a small text; run it before money is spent
"""

import json
import pathlib
import subprocess
import sys
import tarfile
import tempfile

CERT = pathlib.Path(__file__).resolve().parent / "results_public.crt"
# logs that could hold a key, and folders that only repeat what is elsewhere
LEFT_OUT = {"proxy.log", "proxy.key", ".env", ".venv", "node_modules", "__pycache__", ".git"}


def lock(out: pathlib.Path, paths: list[pathlib.Path], cert: pathlib.Path = CERT) -> dict[str, int]:
    n = {"files": 0, "unreadable": 0, "packed_bytes": 0}
    with tempfile.TemporaryDirectory() as tmp:
        bundle = pathlib.Path(tmp) / "bundle.tar.gz"
        with tarfile.open(bundle, "w:gz", compresslevel=6) as tar:
            for top in paths:
                found = [top] if top.is_file() else sorted(top.rglob("*")) if top.is_dir() else []
                for p in found:
                    if p.is_symlink() or not p.is_file() or LEFT_OUT & set(p.relative_to(top.parent).parts):
                        continue
                    try:
                        tar.add(p, arcname=str(p.relative_to(top.parent)), recursive=False)
                        n["files"] += 1
                    except OSError:
                        n["unreadable"] += 1
        subprocess.run(["openssl", "cms", "-encrypt", "-binary", "-aes-256-gcm", "-in", str(bundle), "-outform", "DER", "-out", str(out),
                        "-recip", str(cert), "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256"],
                       check=True, capture_output=True)
    n["packed_bytes"] = out.stat().st_size
    return n


def test() -> None:
    """Raises when the lock does not work here."""
    with tempfile.TemporaryDirectory() as tmp:
        plain, out = pathlib.Path(tmp) / "plain.txt", pathlib.Path(tmp) / "x.cms"
        plain.write_text("a line that must not be readable\n" * 50)
        made = lock(out, [plain])
        data = out.read_bytes()
        assert made["files"] == 1 and len(data) > 200 and data[:1] == b"\x30", "no locked file came out"
        assert b"must not be readable" not in data and b"\x1f\x8b\x08" not in data[:3], "the file is not locked"


if __name__ == "__main__":
    if sys.argv[1:] == ["--test"]:
        test()
        print("LOCK ok")
    else:
        print("LOCKED " + json.dumps(lock(pathlib.Path(sys.argv[1]), [pathlib.Path(p) for p in sys.argv[2:]])))
