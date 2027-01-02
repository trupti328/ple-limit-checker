"""Plan mode (tools/plan_run.py) against a pretend Agent SDK. No sign-in, no cost."""
import asyncio, json, pathlib, shutil, sys, tempfile, types, unittest
from types import SimpleNamespace as Row

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
try:  # sets the model's address before harness is loaded
  import test_harness as base  # noqa: E402
except ImportError:
  from tests import test_harness as base  # noqa: E402

SCRIPT = {"solver": [], "reader": [], "asked": [], "options": [], "tools": None, "status": "allowed"}


class Kind:
  def __init__(self, **k):
    self.__dict__.update(k)


class SystemMessage(Kind): pass
class RateLimitEvent(Kind): pass
class AssistantMessage(Kind): pass
class ResultMessage(Kind): pass
class TextBlock(Kind): pass


class Client:
  """Plays the scripted steps: a list of (tool, arguments) is one turn with tools, a text ends the answer."""

  def __init__(self, options):
    self.o, self.n = options, 0
    self.who = "reader" if "checking someone else's" in options.system_prompt else "solver"
    SCRIPT["options"].append(options)

  async def connect(self): pass
  async def disconnect(self): pass

  async def query(self, text):
    SCRIPT["asked"].append((self.who, text))

  async def receive_response(self):
    yield SystemMessage(subtype="init", data={"tools": SCRIPT["tools"] or self.o.allowed_tools})
    yield RateLimitEvent(rate_limit_info=Row(status=SCRIPT["status"], rate_limit_type="five_hour", utilization=0.4))
    if SCRIPT["status"] == "rejected":  # as the real service refuses: an error in words, and a closing message marked as one
      yield AssistantMessage(content=[TextBlock(text="You've hit your limit")], error="rate_limit", usage={}, message_id="no")
      yield ResultMessage(subtype="success", is_error=True, result="You've hit your limit", total_cost_usd=0, model_usage={},
                          api_error_status=429, terminal_reason="api_error")
      return
    while True:
      step = SCRIPT[self.who].pop(0)
      self.n += 1
      usage = {"input_tokens": 1000, "output_tokens": 100}
      yield AssistantMessage(content=[TextBlock(text=step)] if isinstance(step, str) else [], error=None, usage=usage,
                             message_id=f"{id(self)}-{self.n}")
      if isinstance(step, str):
        break
      for name, args in step:
        SCRIPT["asked"].append((name, await self.o.mcp_servers["task"][name](args)))
    yield ResultMessage(subtype="success", is_error=False, result=step, total_cost_usd=0.01 * self.n, api_error_status=None,
                        terminal_reason="completed",
                        model_usage={"m": {"inputTokens": 1000 * self.n, "outputTokens": 100 * self.n, "cacheReadInputTokens": 0}})


fake = types.ModuleType("claude_agent_sdk")
fake.__dict__.update(
    SystemMessage=SystemMessage, RateLimitEvent=RateLimitEvent, AssistantMessage=AssistantMessage, ResultMessage=ResultMessage,
    TextBlock=TextBlock, ClaudeSDKClient=Client, ClaudeAgentOptions=lambda **k: Row(**k),
    tool=lambda name, description, schema: lambda f: (name, f), create_sdk_mcp_server=lambda name, tools: dict(tools))
sys.modules["claude_agent_sdk"] = fake
import plan_run  # noqa: E402
import harness  # noqa: E402


class Plan(unittest.TestCase):
  def setUp(self):
    self.d = tempfile.mkdtemp()
    (pathlib.Path(self.d) / "criteria.md").write_text("Load must not exceed 40 psf. Work to the International Building Code.")
    shutil.rmtree(harness.BOX, ignore_errors=True)
    self.memo = f"{self.d}/output/memo.md"
    SCRIPT.update(solver=[], reader=[], asked=[], options=[], tools=None, status="allowed")

  def tearDown(self):
    shutil.rmtree(self.d, ignore_errors=True)

  def go(self, solver, reader=()):
    SCRIPT.update(solver=list(solver), reader=list(reader))
    self.session = base.Session(f"Write {self.memo}", self.d)
    return asyncio.run(plan_run.solve(self.session))

  def save(self, words):
    return [("write_file", {"path": self.memo, "content": words})]

  def limit(self):
    return [("record_limits", {"limits": [{"id": "load", "must": "load <= 40 psf", "document": "criteria.md", "quote": "must not exceed 40 psf"}]}),
            ("explain_limit", {"id": "load", "file": self.memo, "words": "stays below 40 psf", "how_confirmed": "it gives the limit"})]

  def done(self, words="Held."):
    return [("finish", {"deliverables": [self.memo], "summary": words})]

  def row(self):
    return json.loads(next(x for x in reversed(self.session.logs) if x.startswith("METRIC "))[7:])

  def heard(self, who):
    return [t for w, t in SCRIPT["asked"] if w == who]

  def test_whole_task_with_gate_and_second_engineer(self):
    four = [{"number": n, "answer": "holds", "proof": f"proof number {n} from the record"} for n in (1, 2, 3, 4)]
    found = json.dumps({"questions": four, "problems": [{"what": "the date is for other work", "where": "memo", "evidence": "x", "decides": True}]})
    out = self.go([self.save("Held: it stays below 40 psf."), self.limit(), self.done(), "Waiting.", self.done(), "Waiting.",
                   self.save("Held: it stays below 40 psf. Date corrected."), self.done("Held, date corrected."), "Waiting."],
                  ['{"expected": [{"what": "load"}]}', found])
    self.assertEqual(out, "Held, date corrected.")
    self.assertIn("corrected", pathlib.Path(self.memo).read_text())
    told = self.heard("solver")
    self.assertIn("- code-inspections, because", told[0])
    self.assertIn("answer these four questions", told[1])
    self.assertIn("THIS DECIDES THE ANSWER. the date is for other work", told[2])
    self.assertEqual(len(told), 3)
    self.assertIn("PART 2. THEIR WORK", self.heard("reader")[1])
    row = self.row()
    self.assertEqual((row["reader_problems"], row["reader_expected"], row["plan_five_hour"]), (1, 1, 0.4))
    self.assertAlmostEqual(row["usd"], 0.01 * (9 + 2))
    self.assertEqual(row["prompt_tokens"], 11_000)

  def test_plan_use_is_not_counted_as_money(self):
    import contextlib, io, os
    import pack_result
    log, spend = pathlib.Path(self.d, "plan.log"), pathlib.Path(self.d, "spend.jsonl")
    log.write_text('METRIC {"usd": 3.1, "on_plan": 1}\n')
    spend.write_text(json.dumps({"input": 100_000, "output": 10_000, "total": 110_000, "cached": 0}) + "\n")
    os.environ["SPEND_LOG"] = str(spend)
    try:
      with contextlib.redirect_stdout(io.StringIO()) as out:
        pack_result.main("", "1", str(log))
    finally:
      del os.environ["SPEND_LOG"]
    self.assertIn("LEDGER 0.24", out.getvalue())

  def test_only_the_harness_tools_are_open(self):
    self.go([self.save("x"), self.done(), "w", self.done(), "w", self.done(), "w"], ["{}", '{"problems": []}', "{}"])
    solver, reader = SCRIPT["options"]
    self.assertEqual((solver.tools, solver.setting_sources, solver.strict_mcp_config), ([], [], True))
    self.assertTrue(all(t.startswith("mcp__task__") for t in solver.allowed_tools))
    self.assertNotIn("mcp__task__write_file", reader.allowed_tools)
    self.assertNotIn("mcp__task__finish", reader.allowed_tools)
    SCRIPT["tools"] = ["mcp__task__bash", "WebSearch"]
    with self.assertRaisesRegex(RuntimeError, "WebSearch"):
      self.go(["x"])

  def test_plan_limit_hands_in_what_is_saved(self):
    steps = [self.save("Held."), "pause", "never sent"]
    real = Client.receive_response

    async def limited(client):
      async for m in real(client):
        yield m
      SCRIPT["status"] = "rejected"
    Client.receive_response = limited
    try:
      out = self.go(steps)
    finally:
      Client.receive_response = real
    self.assertEqual(self.row()["cut_short"], 1)
    self.assertTrue(any("cut short: PlanStopped" in x for x in self.session.logs))
    self.assertEqual(SCRIPT["solver"], ["never sent"])
    self.assertNotIn("hit your limit", out)
    self.assertTrue(pathlib.Path(self.memo).exists())
    self.assertTrue(out)

  def test_no_finish_still_meets_the_gate(self):
    self.go([self.save("x"), "I am done.", "I am done.", "I am done.", "ok", "ok", "ok"] + ["ok"] * 30, ["{}", '{"problems": []}', "{}"])
    self.assertIn("Continue the task", self.heard("solver")[1])
    self.assertGreater(self.row()["gate_rounds"], 0)


if __name__ == "__main__":
  unittest.main()
