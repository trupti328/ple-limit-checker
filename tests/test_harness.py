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

  def go(self, steps, reader=None, seconds=3600, alone=None):
    """steps: replies in order. alone, reader: replies of the second engineer before and after seeing the work."""
    main, second = iter(steps), iter(reader or [json.dumps({"problems": [], "limits_seen": [], "questions": [
        {"number": n, "answer": "holds", "proof": "their words and the record"} for n in (1, 2, 3, 4)]})])
    first = iter(alone or ['{"expected": [], "must_have": []}'])

    def policy(body):
      system = body["messages"][0]["content"]
      if body["messages"][-1]["content"] == harness.core.SUMMARY_PROMPT:
        return "Notes: the load is worked out."
      if "checking someone else's" not in system:
        return next(main)
      return next(second if "THEIR DELIVERABLES" in json.dumps(body["messages"][2:]) else first)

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

  def test_map_of_the_documents_knows_the_question(self):
    (pathlib.Path(self.d) / "paint.md").write_text("# Paint colours\nThe fence must be green.")
    self.go([self.write(39), self.limit(), self.finish()])
    start = SCRIPT["calls"][0]["messages"][1]["content"]
    self.assertIn("NEAREST TO THE REQUEST", start)
    self.assertIn("- criteria.md: load", start)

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
    second = self.review()[-1]["messages"][-1]["content"]
    self.assertIn("NO PROGRAM BEHIND THEM", second)
    self.assertIn("the load is 39 psf", second)

  def review(self):
    """The calls of the second engineer."""
    return [c for c in SCRIPT["calls"] if "checking someone else's" in c["messages"][0]["content"]]

  def broken(self, when, steps, error=None):
    """Runs the steps with a model service that fails at the given calls."""
    real, calls, old = harness.LimitAgent.complete, [0], harness.PATIENCE
    async def complete(agent, *a, **k):
      calls[0] += 1
      if calls[0] in when:
        raise error or harness.openai.OpenAIError("service down")
      return await real(agent, *a, **k)
    harness.LimitAgent.complete, harness.PATIENCE = complete, [0, 0]
    try:
      return self.go(steps)
    finally:
      harness.LimitAgent.complete, harness.PATIENCE = real, old

  def test_short_outage_is_waited_out(self):
    out = self.broken({2, 3}, [self.write(39), self.limit(), self.finish("39 psf")])
    self.assertEqual((out, self.row()["outages"], self.row()["cut_short"]), ("39 psf", 2, 0))

  def test_long_outage_hands_in_what_is_saved(self):
    out = self.broken(range(3, 99), [self.write(55), self.limit()])
    self.assertIn(f"- {self.d}/output/answer.json", out)
    self.assertIn("Not shown to be met:\n- load <= 40 psf", out)
    self.assertEqual((self.answer(), self.row()["cut_short"]), (55, 1))

  def test_refused_call_is_not_waited_for(self):
    self.broken(range(3, 99), [self.write(39), self.limit()], harness.core.StreamBadRequest("400"))
    self.assertEqual((self.row()["outages"], self.row()["cut_short"]), (0, 1))

  def test_task_that_never_started_is_an_error(self):
    with self.assertRaises(harness.openai.OpenAIError):
      self.broken(range(1, 99), [])

  def test_fault_in_the_harness_still_hands_in(self):
    real = harness.LimitAgent.reminder
    async def reminder(agent):
      if agent.turns > 2:
        raise taskbridge.TaskError("container hiccup")
      return ""
    harness.LimitAgent.reminder = reminder
    try:
      out = self.go([self.write(39), self.limit(), self.write(38)])
    finally:
      harness.LimitAgent.reminder = real
    self.assertIn("answer.json", out)
    self.assertEqual(self.answer(), 38)

  def test_second_engineer_works_alone_first(self):
    mine = '{"expected": [{"what": "load", "value": "38.6 psf", "source": "criteria.md"}], "must_have": ["load"]}'
    look = [("bash", {"command": "cat criteria.md"})]
    self.go([self.write(39), self.limit(), self.finish("The load is 39 psf.")], alone=[look, mine])
    calls = self.review()
    for c in calls[:2]:  # nothing of the answer before its own results are written down
      self.assertNotIn("The load is 39 psf.", json.dumps(c["messages"]))
      self.assertNotIn("PASS  load", json.dumps(c["messages"]))
    after = calls[2]["messages"][-1]["content"]
    self.assertIn("The load is 39 psf.", after)
    self.assertIn("38.6 psf", after)
    self.assertEqual((self.row()["reader_expected"], self.row()["reader_verdict"]), (1, 1))

  def test_second_engineer_who_never_ends_part_one_still_sees_the_work(self):
    look = [("bash", {"command": "true"})]
    half = harness.READER_TURNS // 2
    self.go([self.write(39), self.limit(), self.finish()], alone=[look] * half + ["Nothing yet."])
    self.assertEqual(self.review()[half]["tool_choice"], "none")
    self.assertEqual(self.row()["reader_verdict"], 1)

  def test_written_answers_get_the_memo_questions(self):
    self.go([self.write(39), self.limit(), self.finish()])
    self.assertNotIn("THEIR ANSWER IS A WRITTEN ONE", self.told())
    SCRIPT["calls"].clear()
    self.task = f"Write {self.d}/output/memo.md"
    memo = f"{self.d}/output/memo.md"
    self.go([[("write_file", {"path": memo, "content": "Not approved."})], [("finish", {"deliverables": [memo], "summary": "x"})],
             *[[("finish", {"deliverables": [memo], "summary": "x"})]] * 2])
    self.assertIn("THEIR ANSWER IS A WRITTEN ONE", self.told())

  def test_written_answer_is_questioned_once_before_the_second_look(self):
    self.task = f"Write {self.d}/output/memo.md"
    memo = f"{self.d}/output/memo.md"
    done = [("finish", {"deliverables": [memo], "summary": "x"})]
    save = lambda words: [("write_file", {"path": memo, "content": words})]
    limit = [("record_limits", {"limits": [{"id": "load", "must": "load <= 40 psf", "document": "criteria.md", "quote": "must not exceed 40 psf"}]}),
             ("explain_limit", {"id": "load", "file": memo, "words": "the load stays below 40 psf", "how_confirmed": "it gives the limit"})]
    self.go([save("Accepted: the load stays below 40 psf."), limit, done, save("Held: the load stays below 40 psf on other ground."), done])
    asked = [i for i, c in enumerate(SCRIPT["calls"]) if "answer these four questions" in json.dumps(c["messages"][-1])]
    read = [i for i, c in enumerate(SCRIPT["calls"]) if "checking someone else's" in c["messages"][0]["content"]]
    self.assertEqual(len(asked), 1)
    self.assertLess(asked[0], read[0])
    self.assertTrue(pathlib.Path(memo).read_text().startswith("Held"))

  def test_page_on_the_code_is_named_to_everyone_when_the_documents_call_for_it(self):
    (pathlib.Path(self.d) / "notes.md").write_text("Work follows the International\nBuilding Code as adopted here.")
    self.task = f"Write {self.d}/output/memo.md"
    memo = f"{self.d}/output/memo.md"
    done = [("finish", {"deliverables": [memo], "summary": "x"})]
    limit = [("record_limits", {"limits": [{"id": "load", "must": "load <= 40 psf", "document": "criteria.md", "quote": "must not exceed 40 psf"}]}),
             ("explain_limit", {"id": "load", "file": memo, "words": "the load stays below 40 psf", "how_confirmed": "it gives the limit"})]
    self.go([[("open_card", {"card": "code-inspections"})],
             [("write_file", {"path": memo, "content": "Held: the load stays below 40 psf."})], limit, done, done])
    named = '- code-inspections, because '
    calls = SCRIPT["calls"]
    self.assertIn(named, calls[0]["messages"][1]["content"])
    self.assertIn('says \\"International Building Code\\"', json.dumps(calls[0]["messages"][1]))
    asked = next(c for c in calls if "answer these four questions" in json.dumps(c["messages"][-1]))
    self.assertIn(named, json.dumps(asked["messages"][-1]))
    reader = [c for c in calls if "checking someone else's" in c["messages"][0]["content"]]
    self.assertIn(named, json.dumps(reader[-1]["messages"][2:]))
    self.assertIn("open_card", [t["function"]["name"] for t in reader[0]["tools"]])
    page = next(m["content"] for m in calls[1]["messages"] if m["role"] == "tool")
    self.assertIn("Continuous: materials, procedure, densities", page)
    self.assertNotIn("Look for:", page)
    self.assertEqual((self.row()["references"], self.row()["cards"]), (1, 1))

  def test_page_on_the_code_is_not_named_without_cause(self):
    self.go([self.write(39), self.limit(), self.finish()])
    self.assertNotIn("REFERENCE PAGES THAT FIT", self.told())
    self.assertIn("- code-inspections: work is accepted", SCRIPT["calls"][0]["messages"][0]["content"])
    self.assertEqual(self.row()["references"], 0)

  def test_design_files_are_not_asked_the_written_questions(self):
    self.go([self.write(39), self.limit(), self.finish()])
    self.assertNotIn("answer these four questions", self.told())
    self.assertIn("FOUR QUESTIONS THAT CAN OVERTURN AN ANSWER", self.told())

  def test_problem_that_decides_comes_first_and_is_marked(self):
    found = json.dumps({"problems": [*({"what": f"slip {n}"} for n in range(5)), {"what": "a date is off", "hard_limit": True},
                                     {"what": "the test is for other ground", "hard_limit": False, "decides": True}]})
    self.go([self.write(39), self.limit(), self.finish(), self.write(38), self.finish()], [found])
    self.assertIn("1. THIS DECIDES THE ANSWER. the test is for other ground", self.told())
    self.assertIn("2. a date is off", self.told())
    self.assertIn("slip 2", self.told())
    self.assertEqual((self.row()["reader_problems"], self.row()["reader_decides"]), (2 + harness.SMALL_PROBLEMS, 1))

  def test_second_engineer_has_to_answer_the_four_questions(self):
    self.task = f"Write {self.d}/output/memo.md"
    memo = f"{self.d}/output/memo.md"
    done = [("finish", {"deliverables": [memo], "summary": "x"})]
    four = [{"number": n, "answer": "fails" if n == 2 else "holds", "proof": f"proof number {n} from the record"} for n in (1, 2, 3, 4)]
    self.go([[("write_file", {"path": memo, "content": "Held."})], done, done, done, done],
            ['{"problems": []}', json.dumps({"questions": four, "problems": []})])
    self.assertIn("Question 1, 2, 3, 4 of the four has no answer", self.told())
    self.assertIn("1. THIS DECIDES THE ANSWER. Question 2 of the four fails", self.told())
    self.assertEqual((self.row()["reader_answers"], self.row()["reader_decides"]), (4, 1))

  def test_second_engineer_is_reminded_only_once(self):
    self.task = f"Write {self.d}/output/memo.md"
    memo = f"{self.d}/output/memo.md"
    done = [("finish", {"deliverables": [memo], "summary": "x"})]
    self.go([[("write_file", {"path": memo, "content": "Held."})], done, done, done], ['{"problems": []}'] * 2)
    self.assertEqual((self.row()["reader_answers"], self.row()["reader_verdict"]), (0, 1))

  def test_same_step_again_and_again_ends(self):
    again = [("bash", {"command": "cat nothing-here"})]
    out = self.go([self.write(39)] + [again] * harness.STALE_STOP + [again, "Load is 39 psf."])
    self.assertEqual(out, "Load is 39 psf.")
    self.assertIn("Doing it again will not help", self.told())
    self.assertEqual((self.row()["stopped_looping"], self.row()["stale_most"]), (1, harness.STALE_STOP))

  def test_going_round_in_a_circle_ends(self):
    a, b = [("bash", {"command": "echo a"})], [("bash", {"command": "echo b"})]
    self.assertEqual(self.go([a, b] * (1 + harness.STALE_STOP // 2) + ["Stopped."]), "Stopped.")
    self.assertEqual(self.row()["stopped_looping"], 1)

  def test_building_again_after_each_edit_is_no_loop(self):
    build = [("bash", {"command": "echo built"})]
    steps = [s for n in range(1, 21) for s in (self.write(n), build)]
    self.go(steps + [self.limit(), self.finish()])
    self.assertEqual((self.row()["stopped_looping"], self.row()["stale_most"], self.answer()), (0, 1, 20))
    self.assertNotIn("Doing it again will not help", self.told())

  def test_waiting_for_a_long_run_is_no_loop(self):
    wait = [("bash", {"command": "sleep 0.01; echo still running"})]
    self.go([self.write(39)] + [wait] * 20 + [self.limit(), self.finish()])
    self.assertEqual(self.row()["stopped_looping"], 0)
    self.go([self.write(39)] + [wait] * (harness.REPEAT_STOP + 1) + ["Gave up waiting."])
    self.assertEqual(self.row()["stopped_looping"], 1)

  def test_cards_are_listed_first_and_opened_when_asked(self):
    self.go([[("open_card", {"card": "power-cables"})], [("open_card", {"card": "nothing"})], self.write(39), self.limit(), self.finish()])
    start = SCRIPT["calls"][0]["messages"][0]["content"]
    for name, (when, text) in harness.CARD.items():
      self.assertIn(f"- {name}: {when}", start)
      self.assertNotIn(text[-200:], start)
    shown = [m["content"] for m in SCRIPT["calls"][2]["messages"] if m["role"] == "tool"]
    self.assertTrue(shown[0].startswith("# Power cables"))
    self.assertIn("error: no card 'nothing'", shown[1])
    self.assertEqual(self.row()["cards"], 1)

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
    look = [[("bash", {"command": f"echo {n}"})] for n in range(harness.PLAN_TURNS + 1)]
    self.go(look + [self.write(55), self.limit(), self.finish(), self.write(30), self.finish()])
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
