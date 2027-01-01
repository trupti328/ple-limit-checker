"""Limit Checker: an engineering agent that proves every hard limit before it hands work in.

The model solves the task with ordinary tools. Around it, plain code keeps a list
of the task's hard limits. Each limit has a small check program that reads the
saved deliverable, never the model's memory of it. The task ends only when the
files open, every check passes on the files as they stand, and one independent
reader, who has not seen the solver's list, has looked for limits it missed.

The model loop, MCP client, retries and context handling come from Google's
custom-openai sample (core.py, Apache-2.0). This file adds the rest.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import pathlib
import re
import shlex
import sys
from typing import Any

import openai

import core
import taskbridge

HERE = pathlib.Path(__file__).resolve().parent
BOX = "/tmp/limitbook"  # in the task container; outside every graded path
KIT = f"{BOX}/limitkit.py"


def _int(name: str, default: int) -> int:
  return int(os.environ.get(name) or default)


MAX_GATE_ROUNDS = _int("MAX_GATE_ROUNDS", 4)  # times the work is sent back at the end
READER_TURNS = _int("READER_TURNS", 24)  # model calls the independent reader may make
READER = os.environ.get("READER", "1") != "0"
LIMITS = os.environ.get("LIMITS", "1") != "0"  # 0 turns the limit list off, for comparison runs
MAX_TASK_USD = float(os.environ.get("MAX_TASK_USD") or 8)
# dollars per million tokens: input, output, cached input
PRICES = {
    "gemini-helium": (1.5, 7.5, 0.075), "gemini-4-neon": (3, 15, 0.15), "gemini-4-hydrogen": (1.5, 7.5, 0.075),
    "gemini-3.8-flash": (1.5, 7.5, 0.15), "claude-sonnet-5-6": (2, 10, 0.1), "claude-opus-5-6": (4, 20, 0.2),
    "gpt-oss-120b": (0.09, 0.36, 0.09),
}
IMAGE_KEEP = 4  # drawings kept in the conversation

GUIDE = """

## How your work is scored
Most tasks have hard limits: safety, capacity, clearance, code, format or file rules. Missing one caps the score near \
40%, however good the rest is. Once every limit is met, a better design (cheaper, lighter, closer to the optimum) \
earns the rest.

## Method
1. Read every document that sets a rule, in full, including addenda, replies, notes on drawings and tables. Work out \
which version governs: a replaced, cancelled or draft document must not be used or cited as current.
2. As you find them, call record_limits with every hard limit: what must be true, the number and unit, and the file \
and page it comes from. Include rules on file names, formats, columns, units and rounding. Record what the task says, \
not what you remember from a code book, unless the task points to the code.
3. Save a complete first version of every deliverable early, then improve it.
4. Calculate with code. Keep units in variable names. Use unrounded values until the end.
5. For each hard limit that a program can test, call set_check with a short Python program. It must open the saved \
deliverable, take the value from it, recalculate what it can from the source data, print the value and the limit, and \
exit 0 when the limit is met or 1 when it is not. Do not copy numbers from your own working into it.
6. When the limits pass and the task has something to optimise, search the options with code and keep the best that \
still passes every check. Leave no safety margin that the task did not ask for, and none that is too thin to survive \
rounding.
7. Call finish with the list of deliverables and your summary. Your files are then opened and every check is run again. \
Problems come back to you to fix.

{box} holds limitkit.py, a module of engineering helpers (units, ampacity, voltage drop, pipe loss, load combinations, \
diaphragms, settlement, bearing, present value, tank shells, cheapest passing option, 3D routing and clash tests, IFC \
boxes). To see it: python3 -c "import sys; sys.path.insert(0, '{box}'); import limitkit; help(limitkit)". The \
project's own documents win over its tables. Keep scratch files in {box}/work, never beside the deliverables.

If a fact is missing from the record, say so in the deliverable and hold that decision. Never invent a source."""

READER_SYSTEM = """You are a licensed engineer checking someone else's finished work before it is issued. You did not \
do the work, and you have no stake in it. You have tools inside the task's container. You may run programs and write \
scratch files under {box}/reader, but you must not change any deliverable.

Do this, in order:
1. Read the task and the project documents that set rules. Write down for yourself every hard limit and every required \
file, name, format, unit and rounding rule.
2. Open the deliverables. For each limit, recalculate the value from the source documents with your own program, and \
compare it with what the deliverable says. Look hardest at units, superseded documents, sign, which load or case \
governs, sums that do not add up, and required items that are missing.
3. Report only problems you have confirmed with evidence. A matter of style is not a problem.

End with one JSON object and nothing after it:
{{"problems": [{{"what": "...", "where": "file and place", "evidence": "the numbers or the quoted rule", \
"hard_limit": true}}], "limits_seen": ["each hard limit in a few words"]}}
Use an empty list when you confirmed no problem."""

TOOLS = [
    core.tool(
        "view_page",
        "Look at one page of a PDF, or at an image file, as a picture. Use it for drawings, plans and scanned"
        " pages. Zoom with crop to read small text.",
        ["path"],
        path={"type": "string"},
        page={"type": "integer", "description": "Page number from 1 (PDF only)."},
        crop={
            "type": "string",
            "description": "Part to enlarge, as shares of the page: x0,y0,x1,y1 such as 0.5,0,1,0.5.",
        },
    ),
    core.tool(
        "record_limits",
        "Add hard limits to the list that is checked before the task can end. Send an id again to correct it.",
        ["limits"],
        limits={
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Short name, a-z 0-9 and -."},
                    "must": {"type": "string", "description": "What must be true, with the number and unit."},
                    "source": {"type": "string", "description": "File and page or section."},
                },
                "required": ["id", "must", "source"],
            },
        },
    ),
    core.tool(
        "set_check",
        "Attach a Python program to a recorded limit and run it. It reads the saved deliverable, prints the value and"
        " the limit, and exits 0 when the limit is met, 1 when it is not.",
        ["id", "program"],
        id={"type": "string"},
        program={"type": "string"},
    ),
    core.tool(
        "explain_limit",
        "For a limit that no program can test (a judgement or wording rule): say how you confirmed it and where the"
        " deliverable shows it.",
        ["id", "how_confirmed"],
        id={"type": "string"},
        how_confirmed={"type": "string"},
    ),
    core.tool("run_checks", "Run every check again on the files as they are now.", []),
    core.tool(
        "finish",
        "Hand the work in. The files are opened and every check is run again; problems come back to you.",
        ["deliverables", "summary"],
        deliverables={
            "type": "array",
            "items": {"type": "string"},
            "description": "Full path of every file you deliver. Empty only when the task asks for no file.",
        },
        summary={
            "type": "string",
            "description": "What you delivered and where, the key results with units, and anything left open.",
        },
    ),
]
LIMIT_TOOLS = {"record_limits", "set_check", "explain_limit", "run_checks"}
READ_ONLY = {"bash", "read_file", "view_page", "mcp_find", "mcp_call"}


def final_json(text: str) -> dict[str, Any] | None:
  """Returns the last JSON object in `text` that has a problems list."""
  decoder, found = json.JSONDecoder(), None
  for m in re.finditer(r"\{", text or ""):
    try:
      value, _ = decoder.raw_decode(text[m.start():])
    except ValueError:
      continue
    if isinstance(value, dict) and isinstance(value.get("problems"), list):
      found = value
  return found


class LimitBook:
  """The task's hard limits, their checks and the last result of each."""

  def __init__(self, session: taskbridge.Session):
    self.session = session
    self.items: dict[str, dict[str, Any]] = {}

  def record(self, limits: Any) -> str:
    if isinstance(limits, str):
      limits = json.loads(limits)
    added, bad = [], []
    for item in limits if isinstance(limits, list) else []:
      if not isinstance(item, dict) or not item.get("must"):
        bad.append(str(item)[:80])
        continue
      key = re.sub(r"[^a-z0-9-]+", "-", str(item.get("id") or item["must"]).lower()).strip("-")[:48] or "limit"
      old = self.items.get(key)
      if old and old["must"] != str(item["must"]):
        old = None  # the limit changed, so its old check no longer proves it
      self.items[key] = {
          "program": None, "explained": None, "ok": None, "said": "",
          **(old or {}), "must": str(item["must"]), "source": str(item.get("source") or "not given"),
      }
      added.append(key)
    note = f" Skipped (no 'must'): {bad}." if bad else ""
    return f"{len(self.items)} limits on the list. Saved: {', '.join(added) or 'none'}.{note}"

  async def attach(self, key: str, program: str) -> str:
    if key not in self.items:
      return f"error: no limit {key!r}; record it first. On the list: {', '.join(self.items) or 'none'}"
    await self.session.write_file(f"{BOX}/checks/{key}.py", program)
    item = self.items[key]
    item.update(program=program, explained=None)
    await self.run_one(key)
    warn = ""
    if not re.search(r"open\(|read|load|parse|sys\.path|import ", program) or not re.search(r"/", program):
      warn = "\nwarning: this program does not seem to open a saved file, so it proves nothing about the deliverable."
    return f"{self.line(key)}{warn}"

  def explain(self, key: str, how: str) -> str:
    if key not in self.items:
      return f"error: no limit {key!r}"
    if len(how.strip()) < 30:
      return "error: say where the deliverable shows it and how you confirmed it"
    self.items[key].update(explained=how.strip(), program=None, ok=True, said="confirmed by reading")
    return self.line(key)

  async def run_one(self, key: str) -> None:
    item = self.items[key]
    if not item["program"]:
      return
    path = f"{BOX}/checks/{key}.py"
    r = await self.session.exec(f"PYTHONPATH={BOX} PYTHONDONTWRITEBYTECODE=1 python3 {shlex.quote(path)}", 300)
    item["ok"] = r["exit_code"] == 0
    said = (r["output"] or "").strip()
    if r.get("timed_out"):
      said += " [timed out after 300 s]"
    elif "Traceback (most recent call last)" in said:
      said = "the check program itself failed: " + said[-600:]
    item["said"] = said[-900:]

  async def run_all(self) -> None:
    keys = [k for k, v in self.items.items() if v["program"]]
    for start in range(0, len(keys), 4):
      await asyncio.gather(*(self.run_one(k) for k in keys[start:start + 4]))

  def line(self, key: str) -> str:
    v = self.items[key]
    state = "PASS" if v["ok"] else "NO CHECK YET" if v["ok"] is None else "FAIL"
    return f"{state}  {key}: {v['must']} [{v['source']}]" + (f"\n      {v['said']}" if v["said"] else "")

  def report(self) -> str:
    return "\n".join(self.line(k) for k in self.items) or "no limits recorded"

  def failing(self) -> list[str]:
    return [k for k, v in self.items.items() if v["ok"] is False]

  def unchecked(self) -> list[str]:
    return [k for k, v in self.items.items() if v["ok"] is None]


class LimitAgent(core.Agent):
  """Google's sample agent, plus the limit list, the end gate and the independent reader."""

  def __init__(self, session: taskbridge.Session):
    super().__init__(session)
    self.book = LimitBook(session)
    self.usd = 0.0
    self.gate_rounds = 0
    self.read_once = False
    self.best: list[str] = []
    self.ending: str | None = None
    self.kit_ready = False
    self.tools += [t for t in TOOLS if LIMITS or t["function"]["name"] not in LIMIT_TOOLS]

  # ---------------------------------------------------------------- start
  async def setup(self) -> str:
    """Puts the helpers in the container and returns a map of the project."""
    try:
      await self.session.write_file(KIT, (HERE / "container" / "limitkit.py").read_bytes())
      r = await self.session.exec(f"mkdir -p {BOX}/work {BOX}/checks {BOX}/reader && python3 --version", 60)
      if r["exit_code"] != 0:
        await self.session.log(f"no python3 in the task container: {r['output'][:200]}")
        return ""
      self.kit_ready = True
      roots = [self.session.workdir] + re.findall(r"(?<![\w.])/(?:filesystem|app|data|workspace|root/data)\b(?:/[\w.-]+)*",
                                                  self.session.instruction)
      r = await self.session.exec(
          "python3 - <<'PY'\nimport os,sys\n"
          f"sys.path.insert(0,{BOX!r})\nimport limitkit\n"
          f"want={sorted(set(roots))!r}\n"
          "want=[p for p in want if os.path.exists(p)]\n"
          "top=[p for p in want if not any(p!=q and p.startswith(q.rstrip('/')+'/') for q in want)]\n"
          "top=[p for p in top if p!='/'] or ['.']\n"
          "print(limitkit.recon(top))\nPY", 300)
      return core.clip(r["output"] or "", 14_000) if r["exit_code"] == 0 else ""
    except taskbridge.TaskError as exc:
      await self.session.log(f"setup: {exc}")
      return ""

  async def run(self) -> str:
    """Runs the task: read, solve, check, hand in."""
    mcp, project = await asyncio.gather(self.connect_mcp(), self.setup())
    left = self.session.time_left()
    self.finish_margin = (
        core.FINISH_MARGIN_SEC if left is None else min(core.FINISH_MARGIN_SEC, max(left, 0) / 4))
    system = core.SYSTEM.format(
        workdir=self.session.workdir, mcp=mcp, minutes=int(left / 60) if left else "unlimited")
    system = system.replace(
        "When the work is done, answer without calling a tool: a short summary", "When the work is done, call finish"
        " with a short summary")
    if LIMITS:
      system += GUIDE.replace("{box}", BOX)
    first = self.session.instruction
    if project:
      first += ("\n\n---\nMap of the project files, made by a program before you started (names and word counts"
                " only, so open what matters):\n" + project)
    self.messages = [{"role": "system", "content": system}, {"role": "user", "content": first}]
    nudges, head = 0, ""
    while True:
      left = self.session.time_left()
      if left is not None and left < self.finish_margin:
        return await self.wrap_up("Time is almost up.")
      if self.usd > MAX_TASK_USD:
        return await self.wrap_up("The budget for this task is used up.")
      try:
        reply = await self.complete(head=head)
      except core.OutOfTime:
        return await self.wrap_up("Time is almost up, and the model is not answering.")
      except core.CutOff:
        return await self.wrap_up("Time is almost up.")
      arguments = [core.parse_arguments(call) for call in reply.calls.values()]
      if reply.text or reply.calls:
        self.messages.append(reply.message())
      text = core.visible(head + reply.text)
      if text and not reply.calls:
        self.session.final_message = text
      if not reply.calls:
        if core.visible(reply.text) and reply.finish == "length":
          nudges, head = 0, head + reply.text
          self.say(f"Your reply was cut off at the {self.max_output}-token output limit. Continue where it stopped,"
                   " and put long content in files with write_file.")
          continue
        head = ""
        if nudges >= 2:
          # it will not use the tool: take its words as the summary, and still check the work
          sent_back = await self.gate([], text or self.session.final_message)
          if sent_back is None:
            return self.session.final_message
          nudges = 0
          self.say(sent_back)
          continue
        nudges += 1
        self.say("Continue the task. When it is done, call finish with the deliverables and your summary.")
        continue
      nudges, head = 0, ""
      pictures = []
      for call, args in zip(reply.calls.values(), arguments):
        result = await self.run_tool(call["name"], args) if isinstance(args, dict) else args
        if reply.finish == "length" and isinstance(args, str):
          result += f" Your reply hit the {self.max_output}-token output limit; write large files in parts."
        if isinstance(result, tuple):
          result, url = result
          pictures.append((result, url))
        self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
      if self.ending is not None:
        return self.ending
      left = self.session.time_left()
      if left is not None:
        self.messages[-1]["content"] += f"\n[{int(left // 60)} minutes left]"
      self.show(pictures)
      if self.prompt_tokens > self.compact_at():
        await self.compact()

  def say(self, text: str) -> None:
    self.messages.append({"role": "user", "content": text})

  # -------------------------------------------------------------- pictures
  def show(self, pictures: list[tuple[str, str]]) -> None:
    """Adds pictures the model asked for, and drops the oldest ones."""
    for label, url in pictures:
      self.messages.append({"role": "user", "content": [
          {"type": "text", "text": label}, {"type": "image_url", "image_url": {"url": url}}]})
    held = [m for m in self.messages if isinstance(m.get("content"), list)]
    # drop in one go, so the cached start of the conversation changes rarely
    if len(held) > IMAGE_KEEP * 2:
      for m in held[:-IMAGE_KEEP]:
        m["content"] = m["content"][0]["text"] + " [picture removed to save room; view it again if needed]"

  def estimate_prompt_tokens(self) -> int:
    total = 0
    for m in self.messages:
      if isinstance(m.get("content"), list):
        total += 1500
      else:
        total += len(json.dumps({k: v for k, v in m.items() if k != "output_items"})) // 4
    return total

  async def view_page(self, path: str, page: int = 1, crop: str = "") -> Any:
    out = f"{BOX}/work/view.png"
    shares = ""
    if crop:
      nums = [float(x) for x in re.findall(r"[\d.]+", str(crop))]
      if len(nums) != 4 or not (0 <= nums[0] < nums[2] <= 1 and 0 <= nums[1] < nums[3] <= 1):
        return "error: crop is x0,y0,x1,y1 as shares from 0 to 1"
      shares = ",".join(str(n) for n in nums)
    r = await self.session.exec(
        f"python3 {KIT} page {shlex.quote(self.path(path))} {int(page or 1)} {out} {shlex.quote(shares)}", 120)
    if r["exit_code"] != 0:
      return f"error: could not draw it: {(r['output'] or '')[-400:]}"
    data = await self.session.read_file(out)
    if len(data) > 6_000_000:
      return "error: the picture is too large; use crop"
    label = f"{path} {r['output'].strip()}" + (f", part {shares}" if shares else "")
    return f"Picture of {label}", "data:image/png;base64," + base64.b64encode(data).decode()

  # ----------------------------------------------------------------- tools
  async def run_tool(self, name: str, args: dict[str, Any]) -> Any:
    mine = {
        "view_page": self.view_page,
        "record_limits": self.record_limits,
        "set_check": self.set_check,
        "explain_limit": self.explain_limit,
        "run_checks": self.run_checks,
        "finish": self.hand_in,
    }.get(name)
    if mine is None:
      return await super().run_tool(name, args)
    await self.session.log(f"{name} {json.dumps(args)[:300]}")
    try:
      result = await mine(**args)
      return result if isinstance(result, tuple) else core.clip(result)
    except (taskbridge.TaskError, AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
      return f"error: {type(exc).__name__}: {exc}"

  async def record_limits(self, limits: Any) -> str:
    return self.book.record(limits)

  async def set_check(self, id: str, program: str) -> str:  # pylint: disable=redefined-builtin
    return await self.book.attach(id, program)

  async def explain_limit(self, id: str, how_confirmed: str) -> str:  # pylint: disable=redefined-builtin
    return self.book.explain(id, how_confirmed)

  async def run_checks(self) -> str:
    await self.book.run_all()
    return self.book.report()

  # ------------------------------------------------------------- the gate
  async def hand_in(self, deliverables: Any, summary: str) -> str:
    if isinstance(deliverables, str):
      try:
        deliverables = json.loads(deliverables)
      except ValueError:
        deliverables = [deliverables]
    paths = [self.path(str(p)) for p in deliverables or []]
    sent_back = await self.gate(paths, str(summary))
    if sent_back is None:
      self.ending = self.session.final_message
      return "Handed in."
    return sent_back

  async def audit(self, paths: list[str]) -> tuple[list[str], list[str]]:
    """Opens each deliverable. Returns (problems, notes)."""
    if not paths or not self.kit_ready:
      return [], []
    r = await self.session.exec(f"python3 {KIT} audit " + " ".join(shlex.quote(p) for p in paths), 300)
    try:
      found = json.loads(r["output"].strip().splitlines()[-1])
    except (ValueError, IndexError):
      await self.session.log(f"audit failed: {(r['output'] or '')[-300:]}")
      return [], []
    bad = [f"{p} {x}" for p, v in found.items() for x in v["problems"]]
    notes = [f"{p} {x}" for p, v in found.items() for x in v["notes"]]
    return bad, notes

  def named_outputs(self, paths: list[str]) -> list[str]:
    """Output files the task names that are not among the deliverables."""
    names = set(re.findall(
        r"[`\"'\s(](/[\w./-]*(?:output|submission|deliverable|results?)[\w./-]*\.[A-Za-z0-9]{2,5})\b",
        self.session.instruction))
    return sorted(n for n in names if not any(n == p or n.startswith(p.rstrip("/") + "/") for p in paths))

  async def gate(self, paths: list[str], summary: str) -> str | None:
    """Checks the finished work. Returns None to accept it, or what must be fixed."""
    self.session.final_message = summary or self.session.final_message
    self.gate_rounds += 1
    last = self.gate_rounds > MAX_GATE_ROUNDS
    missing = self.named_outputs(paths)
    bad, notes = await self.audit(paths + missing)
    await self.book.run_all()
    failing, unchecked = self.book.failing(), self.book.unchecked()
    parts = []
    if bad:
      parts.append("Files:\n- " + "\n- ".join(bad))
    if failing:
      parts.append("Limits that fail on the saved files:\n" + "\n".join(self.book.line(k) for k in failing))
    if LIMITS and unchecked:
      parts.append("Limits with no proof yet (use set_check, or explain_limit when no program can test it):\n"
                   + "\n".join(self.book.line(k) for k in unchecked))
    if LIMITS and not self.book.items and self.gate_rounds == 1:
      parts.append("You recorded no hard limits. Read the task and its documents again and record every one, including"
                   " file and format rules. If there are truly none, call finish again.")
    await self.session.log(
        f"gate {self.gate_rounds}: {len(bad)} file problems, {len(self.book.items)} limits, {len(failing)} failing,"
        f" {len(unchecked)} unproven, ${self.usd:.2f} so far")
    if parts and not last:
      if notes:
        parts.append("Worth a look:\n- " + "\n- ".join(notes))
      return ("Not accepted yet.\n\n" + "\n\n".join(parts) + "\n\nFix these, save the files and call finish again. If a"
              " limit cannot be met, say so plainly in the deliverable and the summary.")
    if not parts:
      await self.keep(paths)
    elif self.best:
      await self.restore()
    if READER and not self.read_once and not last and self.time_for_reader():
      self.read_once = True
      problems = await self.independent_reader(paths)
      if problems:
        listed = "\n".join(
            f"{i}. {p.get('what')} ({p.get('where')}). Evidence: {p.get('evidence')}"
            for i, p in enumerate(problems, 1))
        extra = ("\n\nThese were also worth a look:\n- " + "\n- ".join(notes)) if notes else ""
        return ("Every check passed. A second engineer then read your files without seeing your list and reported the"
                f" problems below. They can be wrong too.\n\n{listed}{extra}\n\nTest each one against the source. Fix"
                " the real ones, add any missed hard limit with record_limits and set_check, and leave correct work"
                " alone. Then call finish again.")
    return None

  def time_for_reader(self) -> bool:
    left = self.session.time_left()
    return (left is None or left > 900) and self.usd < MAX_TASK_USD * 0.75

  async def keep(self, paths: list[str]) -> None:
    """Saves a copy of deliverables that passed everything."""
    if not paths:
      return
    names = " ".join(shlex.quote(p.lstrip("/")) for p in paths)
    r = await self.session.exec(f"tar -C / -cf {BOX}/best.tar {names}", 300)
    if r["exit_code"] == 0:
      self.best = list(paths)

  async def restore(self) -> None:
    """Puts back the last version that passed, when later edits broke a limit."""
    r = await self.session.exec(f"tar -C / -xf {BOX}/best.tar", 300)
    await self.book.run_all()
    await self.session.log(f"restored the last version that passed: exit {r['exit_code']},"
                           f" {len(self.book.failing())} limits failing")

  async def independent_reader(self, paths: list[str]) -> list[dict[str, Any]]:
    """Has a fresh conversation look for problems the solver missed."""
    reader = Reader(self, paths)
    try:
      found = await reader.read()
    except (core.OutOfTime, core.CutOff, openai.OpenAIError, taskbridge.TaskError) as exc:
      await self.session.log(f"reader stopped: {type(exc).__name__}: {str(exc)[:200]}")
      found = None
    self.usd += reader.usd
    problems = [p for p in (found or {}).get("problems", []) if isinstance(p, dict) and p.get("what")]
    problems.sort(key=lambda p: not p.get("hard_limit"))
    await self.session.log(f"reader: {len(problems)} problems, ${reader.usd:.2f}")
    return problems[:12]

  async def wrap_up(self, why: str) -> str:
    """Ends the task when time or money runs out, on the best version there is."""
    text = await self.finish(why)
    try:
      await self.book.run_all()
      if self.best and self.book.failing():
        await self.restore()
    except (taskbridge.TaskError, KeyError):
      pass
    return text

  async def report(self, reply: core.Reply) -> None:
    await super().report(reply)
    u = reply.usage
    if u is None:
      return
    cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0
    thinking = getattr(getattr(u, "completion_tokens_details", None), "reasoning_tokens", 0) or 0
    total = getattr(u, "total_tokens", 0) or 0
    out = u.completion_tokens or 0
    # some endpoints leave thinking out of completion_tokens but count it in the total
    if total and total - (u.prompt_tokens or 0) - out == thinking > 0:
      out += thinking
    i, o, c = PRICES.get(core.MODEL, (3, 15, 0.3))
    self.usd += (((u.prompt_tokens or 0) - cached) * i + cached * c + out * o) / 1e6


class Reader(LimitAgent):
  """A second engineer with a fresh conversation, who may look but not change deliverables."""

  def __init__(self, owner: LimitAgent, paths: list[str]):
    super().__init__(owner.session)
    self.owner, self.paths = owner, paths
    self.mcp = owner.mcp
    self.kit_ready = owner.kit_ready
    self.finish_margin = max(owner.finish_margin, 420)
    self.tools = [t for t in owner.tools if t["function"]["name"] in READ_ONLY]

  async def stamp(self) -> str:
    names = " ".join(shlex.quote(p) for p in self.paths)
    r = await self.session.exec(f"find {names} -type f -exec md5sum {{}} + 2>/dev/null | sort", 120) if names else None
    return r["output"] if r else ""

  async def read(self) -> dict[str, Any] | None:
    before = await self.stamp()
    self.messages = [
        {"role": "system", "content": READER_SYSTEM.format(box=BOX)},
        {"role": "user", "content": "THE TASK THE OTHER ENGINEER WAS GIVEN\n\n" + self.session.instruction
         + "\n\nTHEIR DELIVERABLES\n" + ("\n".join(self.paths) or "(see the task for where they belong)")
         + "\n\nTHEIR SUMMARY\n" + self.session.final_message},
    ]
    summary, found = self.session.final_message, None
    try:
      for turn in range(READER_TURNS + 1):
        final = turn == READER_TURNS
        if final:
          self.say("Stop checking now and report what you have confirmed, as the JSON object.")
        reply = await self.complete(tool_choice="none" if final else "auto")
        if reply.text or reply.calls:
          self.messages.append(reply.message())
        if not reply.calls or final:
          found = final_json(core.visible(reply.text))
          if found is None and not final:
            self.say("End with the JSON object described in your instructions.")
            continue
          break
        pictures = []
        for call in reply.calls.values():
          args = core.parse_arguments(call)
          result = args
          if isinstance(args, dict):
            result = (await self.run_tool(call["name"], args) if call["name"] in READ_ONLY
                      else "error: you have no such tool")
          if isinstance(result, tuple):
            pictures.append(result)
            result = result[0]
          self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        self.show(pictures)
        if self.prompt_tokens > self.compact_at():
          await self.compact()
    finally:
      self.session.final_message = summary
      if before and await self.stamp() != before:
        await self.session.log("reader changed a deliverable; putting the solver's version back")
        await self.owner.restore()
    return found


async def solve(session: taskbridge.Session) -> str:
  """Runs one task and returns the final message."""
  print(f"task: workdir {session.workdir}, model {core.MODEL}, {len(session.mcp_servers)} MCP server(s)",
        file=sys.stderr)
  agent = LimitAgent(session)
  try:
    return await agent.run()
  finally:
    print(f"spent about ${agent.usd:.2f}", file=sys.stderr)
