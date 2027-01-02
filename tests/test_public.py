import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_export  # noqa: E402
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

    def test_grading_calls_count_as_spent(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, log = pathlib.Path(tmp) / "run1", pathlib.Path(tmp) / "spend.jsonl"
            run.mkdir()
            (run / "agent.log").write_text('METRIC {"usd": 1.0, "turns": 3}\n')
            row = {"input": 1_000_000, "cached": 800_000, "output": 100_000, "total": 1_120_000}  # 20,000 thinking tokens on top
            log.write_text(json.dumps(row) + "\nbroken\n" + json.dumps({"input": 0, "cached": 0, "output": 0, "total": 0}) + "\n")
            self.assertAlmostEqual(pack_result.proxy_usd(str(log))[0], 0.3 + 0.06 + 0.9)
            out = subprocess.run([sys.executable, ROOT / "tools/pack_result.py", run, "3"], check=True, capture_output=True, text=True,
                                 env={**os.environ, "SPEND_LOG": str(log)}).stdout
            self.assertIn("LEDGER 1.32", out)
            self.assertIn('"all_calls": 2', out)

    def test_spend_log_reads_both_shapes(self):
        sys.modules.setdefault("litellm", types.ModuleType("litellm"))
        sys.modules.setdefault("litellm.integrations", types.ModuleType("litellm.integrations"))
        sys.modules["litellm.integrations.custom_logger"] = types.SimpleNamespace(CustomLogger=object)
        import spend_log
        usage = {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13, "prompt_tokens_details": {"cached_tokens": 5}}
        want = {"input": 9, "output": 4, "cached": 5, "total": 13}
        self.assertEqual(spend_log.numbers({"usage": usage}), want)
        deep = types.SimpleNamespace(**{**usage, "prompt_tokens_details": types.SimpleNamespace(cached_tokens=5)})
        self.assertEqual(spend_log.numbers(types.SimpleNamespace(usage=deep)), want)
        self.assertEqual(spend_log.numbers({}), {})

    def test_hand_in_with_task_files_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, out = pathlib.Path(tmp) / "task", pathlib.Path(tmp) / "artifacts/x/files/o"
            (task / "environment").mkdir(parents=True)
            out.mkdir(parents=True)
            rules = "\n".join(f"{i}. The contractor shall keep pipe {i} at least 50 mm clear of every cable tray in the hall." for i in range(60))
            (task / "environment/spec.md").write_text(rules)
            (out.parent.parent / "final_message.md").write_text("Done.")
            look = lambda: check_export.look(out.parent.parent, task)

            def pack(name, text):
                with zipfile.ZipFile(out / "submission.zip", "w") as z:
                    z.writestr(name, text)
            pack("calc.csv", "pipe,clear\n1,52\n" + rules.splitlines()[3])
            self.assertTrue(check_export.own_work(look()))
            pack("sources/spec.md", rules)
            self.assertEqual(look()["same_as_input"], 1)
            self.assertFalse(check_export.own_work(look()))
            pack("report.md", "My report\n" + rules)  # not the same file, but most of its text
            self.assertEqual(look()["same_as_input"], 0)
            self.assertFalse(check_export.own_work(look()))
            pack("calc.csv", "pipe,clear")
            (out / ".apps_data").mkdir()
            (out / ".apps_data/db").write_text("x")
            self.assertFalse(check_export.own_work(look()))

    def test_only_compared_content_may_be_committed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, task = pathlib.Path(tmp) / "repo", pathlib.Path(tmp) / "task"
            out = repo / "artifacts/some-task/files/filesystem/output"
            out.mkdir(parents=True), task.mkdir()
            source = "\n".join(f"{i}. The contractor shall test cable {i} before it is energized, and keep the record on site." for i in range(40))
            (task / "spec.md").write_text(source)
            git = lambda *a: subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True)
            git("init", "-q")

            def verdict():
                subprocess.run([sys.executable, ROOT / "tools/check_export.py", repo / "artifacts", "some-task", task,
                                repo / "artifacts/cleared.txt"], capture_output=True)
                git("add", "-A")
                return subprocess.run([sys.executable, ROOT / "tools/check_public.py", repo], capture_output=True).returncode
            (out / "memo.md").write_text("Not approved. The second test is missing.")
            self.assertEqual(verdict(), 0)
            (out / "memo.md").write_text(source)  # the same name, but the task's own text
            self.assertEqual(verdict(), 1)
            (out / "memo.md").write_text("Not approved.")
            self.assertEqual(verdict(), 0)
            (out / "spec.md").write_text(source)
            self.assertEqual(verdict(), 1)
            (out / "spec.md").unlink()
            (out / ".apps_data").mkdir()
            (out / ".apps_data/db").write_text("x")
            self.assertEqual(verdict(), 1)

    def test_cleared_list_is_kept_out_of_the_harness(self):
        self.assertTrue(check_public.CLEARED.startswith("artifacts/"))
        self.assertIn(f"../handin/{check_public.CLEARED}", (ROOT / ".github/workflows/dev-run.yml").read_text())

    def test_prices_match_the_agent(self):
        self.assertIn(f'"gemini-helium": {pack_result.PRICES}', (ROOT / "harness.py").read_text())

    def test_workflow_gives_out_only_the_locked_file(self):
        text = (ROOT / ".github/workflows/dev-run.yml").read_text()
        self.assertEqual(text.count("upload-artifact"), 1)
        self.assertEqual(re.findall(r"^          path: (.+)$", text, re.M), ["${{ runner.temp }}/results.cms"])
        self.assertEqual(text.count("results.cms"), 3)  # written by lock_results.py, handed to this user, uploaded
        self.assertLess(text.index("lock_results.py --test"), text.index("Start the model proxy"))
        self.assertNotIn("actions/cache", text)
        self.assertNotIn("git push", text)
        self.assertIn("github.run_attempt != '1'", text)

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
