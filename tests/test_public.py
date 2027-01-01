import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_public  # noqa: E402
import ledger  # noqa: E402
import pack_result  # noqa: E402

SECRET = "the client requires 104 sprinkler heads"


class PublicOutput(unittest.TestCase):
    def test_scores_hold_no_task_text(self):
        row = {"id": "roof-deck-design", "score": 0.4, "kind": "ok", "status": f"grader failed: {SECRET}", "trial": SECRET, "notes": [SECRET]}
        out = pack_result.public_scores({"score": 0.4, "complete": True, "submission_dir": SECRET, "tasks": [row, {"id": SECRET + "!", "score": SECRET}]})
        self.assertNotIn("sprinkler", json.dumps(out))
        self.assertEqual(out["tasks"][0], {"score": 0.4, "id": "roof-deck-design", "kind": "ok"})

    def test_only_numbers_and_error_names_leave(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = pathlib.Path(tmp) / "run1"
            (run / "t").mkdir(parents=True)
            (run / "results.json").write_text(json.dumps({"score": 0.5, "note": SECRET, "tasks": []}))
            (run / "t" / "agent.log").write_text(
                'METRIC {"usd": 0.5, "turns": 3}\n' + SECRET + '\nValueError: ' + SECRET
                + '\nMETRIC {"usd": 1.25, "turns": 9, "note": "' + SECRET + '", "' + SECRET + '": 4}\n')
            out = subprocess.run([sys.executable, ROOT / "tools/pack_result.py", run, "3"], check=True, capture_output=True, text=True).stdout
            self.assertNotIn("sprinkler", out)
            self.assertIn('"usd": 1.25', out)
            self.assertIn('"ValueError": 1', out)
            self.assertIn("LEDGER 1.56", out)
            (run / "t" / "agent.log").write_text("killed")
            out = subprocess.run([sys.executable, ROOT / "tools/pack_result.py", run, "3"], check=True, capture_output=True, text=True).stdout
            self.assertIn("LEDGER 3.25", out)  # no counter: the whole limit counts as spent

    def test_workflow_has_no_download(self):
        text = (ROOT / ".github/workflows/dev-run.yml").read_text()
        self.assertNotIn("upload-artifact", text)
        self.assertNotIn("actions/cache", text)

    def test_ledger(self):
        self.assertEqual(ledger.job_cost("roof free", "LEDGER 9", True), 0)
        self.assertEqual(ledger.job_cost("roof paid 3", "x\n2027 LEDGER 1.56\n", True), 1.56)
        self.assertEqual(ledger.job_cost("roof paid 3", None, True), 3.25)
        self.assertEqual(ledger.job_cost("roof paid 3", None, False), 0)
        self.assertTrue(ledger.decide(0, 1, 3, 25)[0])
        self.assertTrue(ledger.decide(21.75, 1, 3, 25)[0])
        self.assertFalse(ledger.decide(21.76, 1, 3, 25)[0])
        self.assertFalse(ledger.decide(0, 8, 3, 25)[0])

    def test_guard(self):
        bad = ["artifacts/x/files/app/tools/.apps_data/a.sql", "artifacts/x/trajectory.json", "artifacts/x/files/app/files/spec.pdf",
               "artifacts/x/files/filesystem/in.pdf", "runs/1/results.json", "tasks/x/instruction.md", "results-private.pem", "tools/results_public.pem"]
        good = ["harness.py", "artifacts/manifest.json", "budget.json",
                "artifacts/x/files/app/files/dc_model/output/solution.py", "artifacts/x/files/filesystem/dc/output/submission.zip"]
        self.assertEqual(len({p.split(":")[0] for p in check_public.problems(bad)}), len(bad))
        self.assertEqual(check_public.problems(good), [])


if __name__ == "__main__":
    unittest.main()
