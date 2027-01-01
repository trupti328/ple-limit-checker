import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_public  # noqa: E402
import pack_result  # noqa: E402

SECRET = "the client requires 104 sprinkler heads"


class PublicOutput(unittest.TestCase):
    def test_scores_hold_no_task_text(self):
        row = {"id": "roof-deck-design", "score": 0.4, "kind": "ok", "status": f"grader failed: {SECRET}", "trial": SECRET, "notes": [SECRET]}
        out = pack_result.public_scores({"score": 0.4, "complete": True, "submission_dir": SECRET, "tasks": [row, {"id": SECRET + "!", "score": SECRET}]})
        self.assertNotIn("sprinkler", json.dumps(out))
        self.assertEqual(out["tasks"][0], {"score": 0.4, "id": "roof-deck-design", "kind": "ok"})

    def test_full_result_is_locked_and_opens_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            run, out, key = tmp / "run1", tmp / "out", tmp / "k.pem"
            run.mkdir(), out.mkdir()
            (run / "results.json").write_text(json.dumps({"note": SECRET}))
            (tmp / "run.log").write_text(SECRET)
            subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", key], check=True, capture_output=True)
            subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", tmp / "p.pem"], check=True)
            pack_result.lock([run, tmp / "run.log"], out, tmp / "p.pem")
            for f in out.iterdir():
                self.assertNotIn(b"sprinkler", f.read_bytes())
            subprocess.run([ROOT / "tools/open_result.sh", out, key, tmp / "back"], check=True)
            self.assertIn(SECRET, (tmp / "back/run1/results.json").read_text())
            self.assertIn(SECRET, (tmp / "back/run.log").read_text())

    def test_guard(self):
        bad = ["artifacts/x/files/app/tools/.apps_data/a.sql", "artifacts/x/trajectory.json", "artifacts/x/files/app/files/spec.pdf",
               "artifacts/x/files/filesystem/in.pdf", "runs/1/results.json", "tasks/x/instruction.md", "results-private.pem"]
        good = ["harness.py", "artifacts/manifest.json", "tools/results_public.pem",
                "artifacts/x/files/app/files/dc_model/output/solution.py", "artifacts/x/files/filesystem/dc/output/submission.zip"]
        self.assertEqual(len({p.split(":")[0] for p in check_public.problems(bad)}), len(bad))
        self.assertEqual(check_public.problems(good), [])


if __name__ == "__main__":
    unittest.main()
