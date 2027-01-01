"""Runs the whole agent against a pretend model and a pretend evaluator. No key, no cost."""
import asyncio, base64, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SCRIPT = {"policy": None, "calls": []}


class Model(BaseHTTPRequestHandler):
  """Speaks streamed Chat Completions; SCRIPT['policy'] decides each reply."""

  def log_message(self, *a):
    pass

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    SCRIPT["calls"].append(body)
    made = SCRIPT["policy"](body)
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.end_headers()
    if isinstance(made, str):
      delta, why = {"content": made}, "stop"
    else:
      delta, why = {"tool_calls": [
          {"index": i, "id": f"c{len(SCRIPT['calls'])}_{i}", "type": "function",
           "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(made)]}, "tool_calls"
    usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
    for c in ({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {}, "finish_reason": why}]}, {"choices": [], "usage": usage}):
      c.update(id="x", object="chat.completion.chunk", created=0, model="m")
      self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
    self.wfile.write(b"data: [DONE]\n\n")


server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ.update(MODEL_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1", MODEL_API_KEY="x", MODEL_NAME="gemini-helium")
for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
  os.environ.pop(name, None)
import harness  # noqa: E402
import taskbridge  # noqa: E402


class Session(taskbridge.Session):
  """Carries out requests on this machine instead of sending them to an evaluator."""

  def __init__(self, instruction, workdir, seconds=3600):
    super().__init__(None, {"instruction": instruction, "workdir": workdir,
                            "limits": {"agent_timeout_sec": seconds, "exec_timeout_sec": 600}})
    self.logs = []

  async def send(self, message):
    if message.get("type") == "log":
      self.logs.append(message["text"])

  async def request(self, kind, **f):
    if kind == "exec":
      p = await asyncio.to_thread(subprocess.run, ["bash", "-c", f["command"]], cwd=self.workdir,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=f["timeout_sec"])
      return {"exit_code": p.returncode, "output": p.stdout.decode("utf-8", "replace"), "timed_out": False}
    path = pathlib.Path(f["path"])
    if kind == "write_file":
      path.parent.mkdir(parents=True, exist_ok=True)
      with open(path, "ab" if f.get("append") else "wb") as out:
        out.write(base64.b64decode(f["content_b64"]))
      return {"ok": True, "size": path.stat().st_size}
    if not path.is_file():
      return {"ok": False, "error": f"{path}: no such file"}
    data = path.read_bytes()
    return {"ok": True, "content_b64": base64.b64encode(data).decode(), "size": len(data), "truncated": False}


CHECK = "import json\nv = json.load(open('{d}/output/answer.json'))['psf']\nprint('value', v, 'limit 40')\nraise SystemExit(v > 40)\n"


class Whole(unittest.TestCase):
  def setUp(self):
    self.d = tempfile.mkdtemp()
    (pathlib.Path(self.d) / "criteria.md").write_text("Load must not exceed 40 psf.")
    shutil.rmtree(harness.BOX, ignore_errors=True)
    SCRIPT["calls"].clear()
    self.task = f"Work out the load. Write {self.d}/output/answer.json with the key psf."

  def tearDown(self):
    shutil.rmtree(self.d, ignore_errors=True)

  def go(self, steps, reader=None, seconds=3600):
    """steps: replies in order. reader: replies for the second engineer."""
    main, second = iter(steps), iter(reader or ['{"problems": [], "limits_seen": []}'])

    def policy(body):
      system = body["messages"][0]["content"]
      if body["messages"][-1]["content"] == harness.core.SUMMARY_PROMPT:
        return "Notes: the load is worked out."
      return next(second if "checking someone else's" in system else main)

    SCRIPT["policy"] = policy
    self.session = Session(self.task, self.d, seconds)
    return asyncio.run(harness.solve(self.session))

  def write(self, psf):
    return [("write_file", {"path": f"{self.d}/output/answer.json", "content": json.dumps({"psf": psf})})]

  def finish(self, words="Done."):
    return [("finish", {"deliverables": [f"{self.d}/output/answer.json"], "summary": words})]

  def limit(self):
    return [("record_limits", {"limits": [{"id": "load", "must": "load <= 40 psf", "document": "criteria.md", "value": "40",
                                            "quote": "must not exceed 40 psf"}]}),
            ("set_check", {"ids": ["load"], "program": CHECK.format(d=self.d)})]

  def answer(self):
    return json.loads(pathlib.Path(self.d, "output/answer.json").read_text())["psf"]

  def told(self):
    """Everything the model was shown."""
    return json.dumps([c["messages"] for c in SCRIPT["calls"]])

  def test_broken_limit_is_sent_back(self):
    out = self.go([self.write(55), self.limit(), self.finish(), self.write(39), self.finish("Load is 39 psf.")])
    self.assertEqual((out, self.answer()), ("Load is 39 psf.", 39))
    self.assertIn("Not accepted yet", self.told())
    self.assertIn("value 55 limit 40", self.told())
    self.assertIn("criteria.md", SCRIPT["calls"][0]["messages"][1]["content"])

  def test_second_engineer_problem_comes_back_once(self):
    found = '{"problems": [{"what": "load is rounded up", "where": "answer.json", "evidence": "38.6", "hard_limit": false}]}'
    out = self.go([self.write(39), self.limit(), self.finish(), self.write(38.6), self.finish("38.6")],
                  ["Here it is:\n```json\n" + found + "\n```"])
    self.assertEqual((out, self.answer()), ("38.6", 38.6))
    self.assertIn("load is rounded up", self.told())

  def test_second_engineer_cannot_change_the_work(self):
    spoil = [("bash", {"command": f"echo '{{\"psf\": 1}}' > {self.d}/output/answer.json"})]
    self.go([self.write(39), self.limit(), self.finish()], [spoil, '{"problems": []}'])
    self.assertEqual(self.answer(), 39)
    tools = [t["function"]["name"] for c in SCRIPT["calls"] if "checking someone" in c["messages"][0]["content"]
             for t in c["tools"]]
    self.assertNotIn("write_file", tools)

  def test_later_edit_that_breaks_a_limit_is_undone(self):
    found = '{"problems": [{"what": "check it", "where": "x", "evidence": "y", "hard_limit": true}]}'
    self.go([self.write(39), self.limit(), self.finish(), self.write(90)] + [self.finish()] * 6, [found])
    self.assertEqual(self.answer(), 39)

  def test_missing_file_is_sent_back(self):
    self.go([self.limit(), [("finish", {"deliverables": [], "summary": "x"})], self.write(30), self.finish()])
    self.assertIn("answer.json does not exist", self.told())
    self.assertEqual(self.answer(), 30)

  def test_changed_limit_needs_a_new_check(self):
    change = [("record_limits", {"limits": [{"id": "load", "must": "load <= 30 psf", "document": "addendum.pdf"}]})]
    self.go([self.write(39), self.limit(), change, self.finish(), self.limit(), self.finish()])
    self.assertIn("NO CHECK YET  load: load <= 30 psf", self.told())

  def test_model_that_never_uses_finish_still_ends(self):
    out = self.go([self.write(20), self.limit(), "All done: 20 psf.", "All done: 20 psf.", "All done: 20 psf."])
    self.assertEqual(out, "All done: 20 psf.")

  def test_stubborn_model_still_ends(self):
    out = self.go([self.write(99), self.limit()] + [self.finish("cannot meet it")] * 9)
    self.assertEqual(out, "cannot meet it\n\nNot shown to be met:\n- load <= 40 psf [criteria.md]")
    self.assertIn("This is the last round", self.told())

  def test_out_of_time_still_answers(self):
    out = self.go(["Wrote nothing in time."], seconds=0.0001 + 8)
    self.assertTrue(isinstance(out, str))

  def test_one_program_proves_many_limits(self):
    both = [("record_limits", {"limits": [{"id": "load", "must": "load <= 40 psf", "document": "criteria.md", "quote": "must not exceed 40 psf"},
                                          {"id": "floor", "must": "load >= 10 psf", "document": "criteria.md"}]})]
    program = (f"import json\nv = json.load(open('{self.d}/output/answer.json'))['psf']\n"
               "print('load', 'PASS' if v <= 40 else 'FAIL', v, 40)\nprint('floor: PASS a 1')\n"
               "print('floor:', 'PASS' if v >= 10 else 'FAIL', v, 10)\nprint('floor: PASS z 1')\n")
    self.go([self.write(5), both, [("set_check", {"ids": ["load", "floor"], "program": program})], self.finish(), self.write(20),
             self.finish()])
    self.assertIn("FAIL  floor: load >= 10 psf [criteria.md]\\n      floor: FAIL 5 10", self.told())
    self.assertEqual(self.answer(), 20)
    saved = json.loads(pathlib.Path(harness.BOX, "limits.json").read_text())
    self.assertEqual([(r["id"], r["ok"]) for r in saved], [("load", True), ("floor", True)])

  def test_check_that_only_says_ok_is_refused(self):
    empty = [("record_limits", {"limits": [{"id": "load", "must": "load <= 40 psf", "document": "criteria.md"}]}),
             ("set_check", {"ids": ["load"], "program": "print('ok')"})]
    self.go([self.write(99), empty, self.finish(), self.write(39), self.limit(), self.finish("39")])
    self.assertIn("passes even when the deliverable is missing", self.told())
    self.assertEqual(self.answer(), 39)

  def test_constant_pass_beside_a_real_check_is_refused(self):
    both = [("record_limits", {"limits": [{"id": "load", "must": "a", "document": "criteria.md"}, {"id": "b", "must": "b", "document": "criteria.md"}]}),
            ("set_check", {"ids": ["load", "b"], "program": f"print('b PASS 1 1')\nimport json\nv = json.load(open('{self.d}/output/answer.json'))['psf']\nprint('load PASS', v)"})]
    self.go([self.write(5), both] + [self.finish("x")] * 9)
    self.assertIn("FAIL  b: b", self.told())
    self.assertNotIn("FAIL  load", self.told())

  def test_words_must_be_in_the_deliverable(self):
    said = lambda words: [("explain_limit", {"id": "load", "file": f"{self.d}/output/answer.json", "words": words, "how_confirmed": "It states the load."})]
    limit = [("record_limits", {"limits": [{"id": "load", "must": "the load is stated", "document": "criteria.md"}]})]
    self.go([[("write_file", {"path": f"{self.d}/output/answer.json", "content": '{"note": "the load is 39 psf"}'})], limit,
             said("everything is fine here"), said("the load is 39 psf"), self.finish()])
    self.assertIn("these words are not in answer.json", self.told())
    second = next(c for c in SCRIPT["calls"] if "checking someone else's" in c["messages"][0]["content"])
    self.assertIn("NO PROGRAM BEHIND THEM", second["messages"][1]["content"])
    self.assertIn("the load is 39 psf", second["messages"][1]["content"])

  def row(self):
    return json.loads(next(x for x in reversed(self.session.logs) if x.startswith("METRIC "))[7:])

  def test_reader_without_an_answer_is_no_verdict(self):
    look = [("bash", {"command": "true"})]
    self.go([self.write(39), self.limit(), self.finish()], [look] * harness.READER_TURNS + ["I am not sure."])
    self.assertEqual(self.row()["reader_verdict"], 0)
    self.assertTrue(any("reader: no verdict" in x for x in self.session.logs))

  def test_reader_stays_under_its_dollars(self):
    look = [("bash", {"command": "true"})]
    old, harness.MAX_TASK_USD = harness.MAX_TASK_USD, 0.25
    try:
      self.go([self.write(39), self.limit(), self.finish()], [look] * 40 + ['{"problems": []}'])
    except StopIteration:
      pass
    finally:
      harness.MAX_TASK_USD = old
    self.assertLessEqual(self.row()["reader_usd"], 0.05)
    self.assertGreater(self.row()["reader_usd"], 0.01)

  def test_better_design_is_asked_for_before_the_second_look(self):
    self.task += " Minimize the cost."
    self.go([self.write(39), self.limit(), self.finish(), self.write(38), self.finish("38")])
    self.assertEqual(self.answer(), 38)
    order = [("reader" if "checking someone else's" in c["messages"][0]["content"] else "solver") for c in SCRIPT["calls"]]
    self.assertEqual(order[-1], "reader")
    self.assertIn("Every check passed, and this version is kept", self.told())

  def test_limit_list_comes_back_after_shortening(self):
    old, harness.core.COMPACT_AT_TOKENS = harness.core.COMPACT_AT_TOKENS, 900
    look = [("bash", {"command": "seq 1 900"})]
    try:
      self.go([self.write(39), self.limit()] + [look] * 16 + [self.finish()])
    finally:
      harness.core.COMPACT_AT_TOKENS = old
    talks = [json.dumps(c["messages"]) for c in SCRIPT["calls"]]
    self.assertEqual(max(x.count(harness.LIST_MARK) for x in talks), 1)
    self.assertIn("load <= 40 psf [criteria.md]", next(x for x in talks if harness.LIST_MARK in x).split(harness.LIST_MARK)[1])
    self.assertGreater(self.row()["compactions"], 0)

  def test_silent_program_proves_nothing(self):
    both = [("record_limits", {"limits": [{"id": "load", "must": "a", "document": "criteria.md"}, {"id": "b", "must": "b", "document": "criteria.md"}]})]
    self.go([self.write(5), both, [("set_check", {"ids": ["load", "b"], "program": f"open('{self.d}/criteria.md')\nprint('load PASS')"})]]
            + [self.finish()] * 9)
    self.assertIn("printed no PASS or FAIL line", self.told())

  def test_quote_that_is_not_in_the_document(self):
    wrong = [("record_limits", {"limits": [{"id": "load", "must": "load <= 60 psf", "document": "criteria.md", "value": "60",
                                            "quote": "must not exceed 60 psf"}]})]
    self.go([self.write(5), wrong, self.limit(), self.finish()])
    self.assertIn("these words are not in criteria.md", self.told())

  def test_effort_is_high_for_the_plan_and_for_repairs(self):
    look = [("bash", {"command": "true"})]
    self.go([look] * (harness.PLAN_TURNS + 1) + [self.write(55), self.limit(), self.finish(), self.write(30), self.finish()])
    efforts = [c["reasoning_effort"] for c in SCRIPT["calls"]]
    self.assertEqual(efforts[0], "high")
    self.assertEqual(efforts[harness.PLAN_TURNS + 2], "medium")
    self.assertEqual(efforts[harness.PLAN_TURNS + 4], "high")  # after the work came back

  def test_same_failure_twice_asks_for_another_method(self):
    self.go([self.write(99), self.limit()] + [self.finish("x")] * 9)
    self.assertIn("These failed before too: load", self.told())

  def test_long_result_is_shortened_and_kept(self):
    self.go([[("bash", {"command": "seq 1 9000"})], self.write(5), self.limit(), self.finish()])
    shown = next(m["content"] for m in SCRIPT["calls"][1]["messages"] if m["role"] == "tool")
    self.assertLess(len(shown), harness.RESULT_CHARS + 900)
    kept = pathlib.Path(harness.BOX, "work/result-1.txt").read_text()
    self.assertIn("\n5000\n", kept) if len(kept) > 40000 else self.assertGreater(len(kept), harness.RESULT_CHARS)

  def test_money_runs_out(self):
    old, harness.MAX_TASK_USD = harness.MAX_TASK_USD, 0.006
    try:
      out = self.go([self.write(5), self.limit(), [("bash", {"command": "true"})], "Handed in what there is."])
    finally:
      harness.MAX_TASK_USD = old
    self.assertEqual(out, "Handed in what there is.")
    self.assertIn("of this task's money is used", self.told())

  def test_counters_hold_only_numbers(self):
    self.go([self.write(5), self.limit(), self.finish()])
    row = json.loads(next(x for x in reversed(self.session.logs) if x.startswith("METRIC "))[7:])
    self.assertTrue(all(isinstance(v, (int, float)) for v in row.values()))
    self.assertEqual((row["limits"], row["limits_passing"], row["docs"]), (1, 1, 1))

  def test_picture(self):
    try:
      from PIL import Image
    except ImportError:
      self.skipTest("no Pillow")
    Image.new("RGB", (300, 200), "white").save(f"{self.d}/plan.png")
    self.go([[("view_page", {"path": "plan.png", "crop": "0,0,0.5,0.5"})], self.write(20), self.limit(), self.finish()])
    self.assertTrue(any(isinstance(m["content"], list) and m["content"][1]["type"] == "image_url"
                        for m in SCRIPT["calls"][1]["messages"]))


if __name__ == "__main__":
  unittest.main()
