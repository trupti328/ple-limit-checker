"""Limit Checker: an engineering agent that proves every hard limit before it hands work in.

The model solves the task with ordinary tools. Around it, plain code keeps a list
of the task's hard limits. Each limit has a small check program that reads the
saved deliverable, never the model's memory of it. The task ends only when the
files open, every check passes on the files as they stand, and one independent
reader, who works out the key results before seeing the answer, has compared them.

What the model knows at the start is a short map (knowledge/map.md). Advice for
one kind of work sits in a card (knowledge/cards), opened only when it is needed.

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
READER_SHARE = float(os.environ.get("READER_SHARE") or 0.2)  # most of the task's money it may use
READER_OUTPUT = _int("READER_OUTPUT", 16_000)  # most tokens in one of its replies, so that one call cannot pass its limit
# Thinking is the largest cost. Full effort goes to the plan and to fixing what failed, the routine one to the rest.
ROUTINE_EFFORT = os.environ.get("ROUTINE_EFFORT") or "medium"
PLAN_TURNS = _int("PLAN_TURNS", 14)  # first model calls, at full effort
SMALL_PROBLEMS = 3  # most matters of detail that the second engineer may send back
FIX_TURNS = _int("FIX_TURNS", 6)  # model calls at full effort after work is sent back
RESULT_CHARS = _int("RESULT_CHARS", 16_000)  # the part of a tool result the model is shown; the rest stays in a file
READER = os.environ.get("READER", "1") != "0"
LIMITS = os.environ.get("LIMITS", "1") != "0"  # 0 turns the limit list off, for comparison runs
CARDS = os.environ.get("CARDS", "1") != "0"  # 0 takes the cards away, for comparison runs
MAX_TASK_USD = float(os.environ.get("MAX_TASK_USD") or 5)
# A stuck model repeats itself. These count turns in a row that brought nothing new.
STALE_WARN = _int("STALE_WARN", 3)  # same calls, same results: say so
STALE_STOP = _int("STALE_STOP", 8)  # and then end the work
REPEAT_STOP = _int("REPEAT_STOP", 30)  # same calls, even if the results differ or they only wait
WAITS = re.compile(r"\b(sleep|wait)\b")
# Seconds to wait when the model service stays down after the sample's own retries of about four minutes
PATIENCE = [int(x) for x in (os.environ.get("PATIENCE") or "300,600,900").split(",")]
# dollars per million tokens: input, output, cached input
PRICES = {
    "gemini-helium": (1.5, 7.5, 0.075), "gemini-4-neon": (3, 15, 0.15), "gemini-4-hydrogen": (1.5, 7.5, 0.075),
    "gemini-3.8-flash": (1.5, 7.5, 0.15), "claude-sonnet-5-6": (2, 10, 0.1), "claude-opus-5-6": (4, 20, 0.2),
    "gpt-oss-120b": (0.09, 0.36, 0.09),
}
LIST_MARK = "The limit list as it stands"
AIM = re.compile(r"minimi[sz]|lowest|cheapest|lightest|least[- ]cost|shortest|optimi[sz]|economical|life.?cycle cost|objective", re.I)
IMAGE_KEEP = 4  # drawings kept in the conversation

KNOWLEDGE = HERE / "knowledge"


def load_cards() -> dict[str, tuple[str, str]]:
  """Reads the cards: name -> (when to use it, the whole card)."""
  cards = {}
  for path in sorted((KNOWLEDGE / "cards").glob("*.md")):
    text = path.read_text(encoding="utf-8").strip()
    when = re.search(r"^Use when: (.+)$", text, re.M)
    cards[path.stem] = (when.group(1) if when else "", text.replace("{box}", BOX))
  return cards


CARD = load_cards()


def load_references() -> dict[str, tuple[str, str, str]]:
  """Reads the reference pages: name -> (when to use it, the words in a project's documents that call for it, the page)."""
  pages = {}
  for path in sorted((KNOWLEDGE / "reference").glob("*.md")):
    text = path.read_text(encoding="utf-8").strip()
    when, words = (re.search(rf"^{part}: (.+)$", text, re.M) for part in ("Use when", "Look for"))
    pages[path.stem] = (when.group(1), words.group(1), re.sub(r"^Look for: .+\n", "", text, flags=re.M))
  return pages


REFERENCE = load_references()
FIRST = (KNOWLEDGE / "first_questions.md").read_text(encoding="utf-8").strip()  # one text for the solver, the gate and the reader
GUIDE = "\n\n" + (KNOWLEDGE / "map.md").read_text(encoding="utf-8").strip().replace("{box}", BOX).replace("{first}", FIRST).replace(
    "{cards}", "\n".join(f"- {name}: {when}" for name, (when, _) in CARD.items()) if CARDS else "(none in this run)").replace(
    "{references}", "\n".join(f"- {name}: {page[0]}" for name, page in REFERENCE.items()) if CARDS else "(none in this run)")
MEMO_POINTS = (KNOWLEDGE / "memo_points.md").read_text(encoding="utf-8").strip()
WRITTEN = (".md", ".txt", ".docx", ".doc", ".pdf", ".rtf", ".html", ".eml")

READER_SYSTEM = """You are a licensed engineer checking someone else's finished work before it is issued. You did not \
do the work, and you have no stake in it. You have tools inside the task's container. You may run programs and write \
scratch files under {box}/reader, but you must not change any deliverable.

The check has two parts. You are given only the task now. Their work comes in the second part, so that it cannot steer you.

PART 1. YOUR OWN RESULTS. Work from the task and the project documents only. Do not open their output, {box}/limits.json or \
{box}/checks. {box}/docs.json lists every project file, {box}/text holds the text of every page, and {box}/rules.txt the \
sentences that set rules. Settle which document and revision governs. Then work out, with your own program, the few results \
that decide the task: the governing value, the limit beside it, and the decision that follows. For each value, test or \
approval that the decision rests on, write down what it was made for and which record ties it to the item here. With no such \
record the result is "not determined", and that is your result. Write down every required \
file, name, format, unit and rounding rule too. Be quick: the results that matter most come first. End with one JSON object:
{{"expected": [{{"what": "...", "value": "number and unit, or the decision", "source": "document, clause or page"}}], \
"rests_on": [{{"value": "...", "made_for": "...", "used_for": "...", "tied_by": "the record, or none"}}], \
"must_have": ["each hard limit or required item in a few words"]}}

PART 2. THEIR WORK. You then get their files and summary. Open the files. Compare each of your results with theirs. Where \
they differ, find out who is right by going back to the source; you can be wrong too. First look for what would overturn the \
decision, with the four questions you are given, in the files themselves: one table, footnote or condition that says less \
than the decision is such a problem. Answer each of the four by its number, "holds" or "fails", with the words from their \
files and from the record that prove it; "fails" when you find no such words. Mark what fails as a problem with \
"decides": true, and put it first. Only then look hardest at units, superseded \
documents, sign, which load or case governs, sums that do not add up, and required items that are missing. Report only \
problems you have confirmed with evidence. A matter of style is not a problem, and a date, name or typing slip counts only \
when someone would act wrongly on it. End with one JSON object and nothing after it:
{{"questions": [{{"number": 1, "answer": "holds or fails", "proof": "their words, and the record's words"}}], \
"problems": [{{"what": "...", "where": "file and place", "evidence": "the numbers or the quoted rule", \
"hard_limit": true, "decides": false}}], "limits_seen": ["each hard limit in a few words"]}}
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
        "open_card",
        "Read a one-page card for a kind of engineering work: the order to work in, the usual traps, the helpers and the"
        " checks. Open the one or two that fit, before you plan. It also opens the reference pages, which say what codes ask: "
        + ", ".join(REFERENCE) + ".",
        ["card"],
        card={"type": "string", "enum": [*CARD, *REFERENCE]},
    ),
    core.tool(
        "record_limits",
        "Add hard requirements to the list that is checked before the task can end. One requirement per entry. Send an id"
        " again to correct it.",
        ["limits"],
        limits={
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Short name, a-z 0-9 and -."},
                    "must": {"type": "string", "description": "What must be true, with the number and unit."},
                    "document": {"type": "string", "description": "File name of the document that sets it."},
                    "clause": {"type": "string", "description": "Its clause, table, page or sheet, as the document writes it."},
                    "value": {"type": "string", "description": "The number it fixes, if any."},
                    "unit": {"type": "string"},
                    "applies_to": {"type": "string", "description": "The items it binds."},
                    "quote": {"type": "string", "description": "4 to 15 words copied exactly from the document."},
                },
                "required": ["id", "must", "document"],
            },
        },
    ),
    core.tool(
        "set_check",
        "Attach a Python program to one or more recorded limits and run it. It reads the saved deliverables and prints one"
        " line for each limit: its id, PASS or FAIL, then the value and the limit.",
        ["ids", "program"],
        ids={"type": "array", "items": {"type": "string"}},
        program={"type": "string"},
    ),
    core.tool(
        "explain_limit",
        "For a limit that no program can test (a judgement or wording rule): point to the words in the deliverable that"
        " meet it. A program confirms that they are there, and the second engineer tests each of these.",
        ["id", "file", "words", "how_confirmed"],
        id={"type": "string"},
        file={"type": "string", "description": "Full path of the deliverable, or 'summary' for your final message."},
        words={"type": "string", "description": "5 to 20 words copied exactly from it."},
        how_confirmed={"type": "string", "description": "Why these words meet the limit."},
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
READ_ONLY = {"bash", "read_file", "view_page", "open_card", "mcp_find", "mcp_call"}


def final_json(text: str, key: str = "problems") -> dict[str, Any] | None:
  """Returns the last JSON object in `text` that has a list under `key`."""
  decoder, found = json.JSONDecoder(), None
  for m in re.finditer(r"\{", text or ""):
    try:
      value, _ = decoder.raw_decode(text[m.start():])
    except ValueError:
      continue
    if isinstance(value, dict) and isinstance(value.get(key), list):
      found = value
  return found


def written(paths: list[str]) -> bool:
  """Whether the answer is words, not a design. Also true when it is only the final message."""
  return all(p.lower().endswith(WRITTEN) for p in paths)


def decides(problem: dict[str, Any]) -> bool:
  """Whether the reader says that this problem overturns the answer."""
  return str(problem.get("decides")).lower() == "true"


def answered(found: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
  """The reader's answers to the four questions, by number. One without an answer or a proof does not count."""
  rows = (found or {}).get("questions")
  return {str(q.get("number")).strip(): q for q in (rows if isinstance(rows, list) else []) if isinstance(q, dict)
          and re.match(r"(?i)\W*(holds|fails)\b", str(q.get("answer"))) and len(str(q.get("proof") or "").split()) > 2}


def found_problems(found: dict[str, Any] | None) -> list[dict[str, Any]]:
  """The reader's problems, worst first. A question that fails is one, also when the reader left it out of the list."""
  problems = [p for p in (found or {}).get("problems", []) if isinstance(p, dict) and p.get("what")]
  failed = [q for q in answered(found).values() if "fails" in str(q["answer"]).lower()]
  if len(failed) > sum(map(decides, problems)):
    problems += [{"what": f"Question {q.get('number')} of the four fails", "where": "the whole answer", "evidence": q["proof"],
                  "hard_limit": True, "decides": True} for q in failed]
  problems.sort(key=lambda p: (not decides(p), not p.get("hard_limit")))
  heavy = [p for p in problems if decides(p) or p.get("hard_limit")]
  return (heavy + problems[len(heavy):][:SMALL_PROBLEMS])[:12]


def VERDICT(line: str) -> re.Match[str] | None:  # pylint: disable=invalid-name
  """Reads one line of a check program: the limit's id, PASS or FAIL, and the rest."""
  return re.match(r"\W*([A-Za-z0-9-]+)\W+(PASS|FAIL|OK)\b(.*)", line)


class LimitBook:
  """The task's hard limits, their checks and the last result of each."""

  FIELDS = ("document", "clause", "value", "unit", "applies_to", "quote")

  def __init__(self, session: taskbridge.Session):
    self.session = session
    self.items: dict[str, dict[str, Any]] = {}
    self.programs: dict[str, str] = {}  # check name -> program
    self.outputs: list[str] = []  # deliverables that the checks have to open
    self.proved: dict[str, tuple[str, tuple[str, ...]]] = {}  # check name -> what its proof covered
    self.hollow: dict[str, set[str]] = {}  # check name -> limits it passes even with the deliverables hidden
    self.stuck: dict[str, int] = {}  # times in a row that a limit failed at the gate

  async def record(self, limits: Any) -> str:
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
          "check": None, "explained": None, "ok": None, "said": "", "found": None,
          **(old or {}), "must": str(item["must"]),
          **{f: str(item.get(f) or (old or {}).get(f) or "") for f in self.FIELDS},
      }
      added.append(key)
    doubts = await self.confirm(added)
    await self.save()
    note = f"\nSkipped (no 'must'): {bad}." if bad else ""
    if doubts:
      note += "\nSources to look at again:\n" + "\n".join(doubts)
    return f"{len(self.items)} limits on the list. Saved: {', '.join(added) or 'none'}.{note}"

  async def confirm(self, keys: list[str]) -> list[str]:
    """Has a program look for each quote in the document it is said to come from."""
    keys = [k for k in keys if self.items[k]["document"]]
    if not keys:
      return []
    rows = [[self.items[k]["document"], self.items[k]["quote"], self.items[k]["value"]] for k in keys]
    try:
      await self.session.write_file(f"{BOX}/work/sources.json", json.dumps(rows))
      r = await self.session.exec(f"python3 {KIT} sources {BOX} {BOX}/work/sources.json", 120)
      states = json.loads(r["output"].strip().splitlines()[-1])
    except (taskbridge.TaskError, ValueError, IndexError):
      return []
    out = []
    for k, (state, words) in zip(keys, states):
      self.items[k]["found"] = state
      if state in ("missing", "picture") or "warning" in words:
        out.append(f"- {k}: {words}")
    return out

  async def save(self) -> None:
    """Keeps the list in the container, so the task's own register can be written from it."""
    rows = [{"id": k, "must": v["must"], **{f: v[f] for f in self.FIELDS}, "hard": True, "ok": v["ok"]}
            for k, v in self.items.items()]
    try:
      await self.session.write_file(f"{BOX}/limits.json", json.dumps(rows, indent=1))
    except taskbridge.TaskError:
      pass

  async def attach(self, keys: list[str], program: str) -> str:
    unknown = [k for k in keys if k not in self.items]
    keys = [k for k in keys if k in self.items]
    if not keys:
      return f"error: no limit {unknown}; record it first. On the list: {', '.join(self.items) or 'none'}"
    name = keys[0] if len(keys) == 1 else f"{keys[0]}-and-{len(keys) - 1}-more"
    await self.session.write_file(f"{BOX}/checks/{name}.py", program)
    self.programs[name] = program
    for k in keys:
      self.items[k].update(check=name, explained=None)
    used = {v["check"] for v in self.items.values()}
    self.programs = {n: p for n, p in self.programs.items() if n in used}
    await self.run_one(name)
    warn = f"\nNot on the list: {', '.join(unknown)}." if unknown else ""
    return "\n".join(self.line(k) for k in keys) + warn

  async def explain(self, key: str, file: str, words: str, how: str) -> str:
    if key not in self.items:
      return f"error: no limit {key!r}"
    if len(words.split()) < 3 or len(how.strip()) < 15:
      return "error: copy 5 to 20 words from the deliverable, and say why they meet the limit"
    self.items[key].update(explained={"file": file, "words": words.strip(), "how": how.strip()}, check=None, ok=None)
    await self.reread()
    return self.line(key)

  async def reread(self) -> None:
    """Looks again for the words behind each limit that was confirmed by reading."""
    keys = [k for k, v in self.items.items() if v["explained"]]
    rows = []
    for k in keys:
      e = self.items[k]["explained"]
      if e["file"].strip().lower() in ("summary", "final message", "message"):
        await self.session.write_file(f"{BOX}/work/summary.txt", self.session.final_message or "")
        rows.append([f"{BOX}/work/summary.txt", e["words"]])
      else:
        rows.append([e["file"], e["words"]])
    if not rows:
      return
    await self.session.write_file(f"{BOX}/work/shown.json", json.dumps(rows))
    r = await self.session.exec(f"python3 {KIT} shown {BOX}/work/shown.json", 300)
    try:
      states = json.loads(r["output"].strip().splitlines()[-1])
    except (ValueError, IndexError):
      states = [["missing", "the file could not be searched"]] * len(keys)
    for k, (state, said) in zip(keys, states):
      self.items[k].update(ok=state != "missing", said=f"confirmed by reading: {said}" if state != "missing" else said)

  async def prove(self, name: str) -> None:
    """Runs a check with the deliverables hidden. What it still passes, it does not prove."""
    now = (self.programs[name], tuple(self.outputs))
    if not self.outputs or self.proved.get(name) == now:
      return
    keys = [k for k, v in self.items.items() if v["check"] == name]
    path = f"{BOX}/checks/{name}.py"
    r = await self.session.exec(
        f"PYTHONPATH={BOX} PYTHONDONTWRITEBYTECODE=1 python3 {KIT} ghost {shlex.quote(path)} "
        + " ".join(shlex.quote(p) for p in self.outputs), 300)
    said, hollow = r["output"] or "", set()
    failed = {m.group(1).lower() for m in map(VERDICT, said.splitlines()) if m and m.group(2) == "FAIL"}
    passed = {m.group(1).lower() for m in map(VERDICT, said.splitlines()) if m and m.group(2) != "FAIL"}
    if not failed and not passed and r["exit_code"] == 0 and len(keys) == 1:
      hollow = set(keys)
    self.hollow[name] = hollow | {k for k in keys if k in passed and k not in failed}
    self.proved[name] = now

  async def run_one(self, name: str) -> None:
    """Runs one check program and reads its verdict on each limit it covers."""
    keys = [k for k, v in self.items.items() if v["check"] == name]
    path = f"{BOX}/checks/{name}.py"
    await self.prove(name)
    r = await self.session.exec(f"PYTHONPATH={BOX} PYTHONDONTWRITEBYTECODE=1 python3 {shlex.quote(path)}", 300)
    said = (r["output"] or "").strip()
    crash = ""
    if r.get("timed_out"):
      crash = "the check program timed out after 300 s"
    elif "Traceback (most recent call last)" in said:
      crash = "the check program itself failed: " + said[-600:]
    verdicts = {}
    for line in said.splitlines():
      m = VERDICT(line)
      if m and m.group(1).lower() in keys:
        k, good = m.group(1).lower(), m.group(2) != "FAIL"
        was = verdicts.get(k)
        # a limit tested on many items passes only when each one does
        verdicts[k] = (good and (was is None or was[0]), line if was is None or not good else was[1])
    for k in keys:
      item = self.items[k]
      if k in verdicts and not (crash and verdicts[k][0]):
        item["ok"], item["said"] = verdicts[k][0], verdicts[k][1].strip()[:400]
      elif crash:
        item["ok"], item["said"] = False, crash
      elif len(keys) == 1:
        item["ok"], item["said"] = r["exit_code"] == 0, said[-700:]
      else:
        item["ok"], item["said"] = False, "the check program printed no PASS or FAIL line for this id"
      if item["ok"] and k in self.hollow.get(name, ()):
        item["ok"] = False
        item["said"] = ("not proven: this check passes even when the deliverable is missing. Open the final file by its"
                        f" full path, written as one string ({', '.join(self.outputs[:3])}), and test what is in it")

  async def run_all(self) -> None:
    names = list(self.programs)
    for start in range(0, len(names), 4):
      await asyncio.gather(*(self.run_one(n) for n in names[start:start + 4]))
    await self.reread()
    await self.save()

  def line(self, key: str) -> str:
    v = self.items[key]
    state = "PASS" if v["ok"] else "NO CHECK YET" if v["ok"] is None else "FAIL"
    source = " ".join(x for x in (v["document"], v["clause"]) if x) or "no source"
    return f"{state}  {key}: {v['must']} [{source}]" + (f"\n      {v['said']}" if v["said"] else "")

  def report(self) -> str:
    """Failures in full, passes as a count: a long list of passes is money spent on nothing."""
    bad = [self.line(k) for k, v in self.items.items() if not v["ok"]]
    good = [k for k, v in self.items.items() if v["ok"]]
    return "\n".join(bad + ([f"PASS ({len(good)}): {', '.join(good)}"] if good else [])) or "no limits recorded"

  def failing(self) -> list[str]:
    return [k for k, v in self.items.items() if v["ok"] is False]

  def unchecked(self) -> list[str]:
    return [k for k, v in self.items.items() if v["ok"] is None]

  def by_reading(self) -> list[str]:
    return [k for k, v in self.items.items() if v["explained"]]

  def unsourced(self) -> list[str]:
    return [k for k, v in self.items.items() if v["found"] == "missing"]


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
    self.hard_until = PLAN_TURNS  # model calls up to this one think at full effort
    self.turns = 0
    self.count = {"prompt_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "file_problems": 0,
                  "reader_problems": 0, "reader_usd": 0.0, "unsourced": 0, "reader_verdict": -1, "hollow": 0,
                  "by_reading": 0, "changed_after_reader": 0, "compactions": 0, "cards": 0, "reader_expected": 0,
                  "stale_most": 0, "stopped_looping": 0, "outages": 0, "cut_short": 0,
                  "reader_decides": 0, "reader_answers": 0, "references": 0}
    self.pages = ""  # the reference pages that this project's documents call for
    self.seen: dict[str, set[int]] = {}  # call -> results it has given
    self.stale = self.repeats = 0  # turns in a row that brought nothing new
    self.replies = self.outages = 0  # answers from the model; failures since the last one
    self.reviewed = ""  # fingerprint of the files the second engineer saw
    self.asked_cheaper = False
    self.asked_first = False
    self.warned: set[str] = set()
    self.outputs = 0
    self.tools += [t for t in TOOLS if (LIMITS or t["function"]["name"] not in LIMIT_TOOLS)
                   and (LIMITS and CARDS or t["function"]["name"] != "open_card")]

  # ---------------------------------------------------------------- start
  async def find_references(self) -> None:
    """A program, not the model, notices which reference pages the documents call for."""
    if not (LIMITS and CARDS and REFERENCE):
      return
    words = json.dumps({name: page[1] for name, page in REFERENCE.items()})
    try:
      r = await self.session.exec(f"python3 {KIT} mentions {BOX} {shlex.quote(words)}", 120)
      hits = json.loads(r["output"]) if r["exit_code"] == 0 else {}
    except (taskbridge.TaskError, ValueError) as exc:  # the work goes on without it
      await self.session.log(f"reference pages: {exc}")
      hits = {}
    self.count["references"] = len(hits)
    if hits:
      self.pages = ("\n\nREFERENCE PAGES THAT FIT THESE DOCUMENTS. Open them with open_card, and take what the code asks from there,"
                    " not from memory:\n" + "\n".join(f'- {name}, because {file} says "{said}"' for name, (said, file) in hits.items()))

  async def setup(self) -> str:
    """Puts the helpers in the container and returns a map of the project."""
    try:
      await self.session.write_file(KIT, (HERE / "container" / "limitkit.py").read_bytes())
      r = await self.session.exec(f"mkdir -p {BOX}/work {BOX}/checks {BOX}/reader && python3 --version", 60)
      if r["exit_code"] != 0:
        await self.session.log(f"no python3 in the task container: {r['output'][:200]}")
        return ""
      self.kit_ready = True
      await self.session.write_file(f"{BOX}/work/question.txt", self.session.instruction)
      roots = [self.session.workdir] + re.findall(r"(?<![\w.])/(?:filesystem|app|data|workspace|root/data)\b(?:/[\w.-]+)*",
                                                  self.session.instruction)
      want = sorted({p.rstrip("/.") for p in roots} - {"", "/"}) or ["."]
      top = [p for p in want if not any(p != q and p.startswith(q + "/") for q in want)]
      r = await self.session.exec(
          f"for d in {' '.join(shlex.quote(p) for p in top)}; do [ -e \"$d\" ] && printf '%s\\0' \"$d\"; done"
          f" | xargs -0 -r python3 {KIT} intake {BOX}", 600)
      if r["exit_code"] != 0:
        await self.session.log(f"intake failed: {(r['output'] or '')[-300:]}")
        return ""
      await self.find_references()
      text, _, counts = (r["output"] or "").rpartition("COUNTS ")
      try:
        self.count.update(json.loads(counts))
      except ValueError:
        pass
      return core.clip(text.strip(), 26_000)
    except taskbridge.TaskError as exc:
      await self.session.log(f"setup: {exc}")
      return ""

  async def opening(self) -> tuple[str, str]:
    """Prepares the container, and returns the system prompt and the first message."""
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
      first += "\n\n---\nOverview of the project files, made by a program before you started:\n" + project + self.pages
    return system, first

  async def run(self) -> str:
    """Runs the task: read, solve, check, hand in."""
    system, first = await self.opening()
    self.messages = [{"role": "system", "content": system}, {"role": "user", "content": first}]
    nudges, head = 0, ""
    while True:
      left = self.session.time_left()
      if left is not None and left < self.finish_margin:
        return await self.wrap_up("Time is almost up.")
      if self.usd > MAX_TASK_USD:
        return await self.wrap_up("The budget for this task is used up.")
      self.set_effort()
      try:
        reply = await self.complete(head=head)
      except core.OutOfTime:
        return await self.wrap_up("Time is almost up, and the model is not answering.")
      except core.CutOff:
        return await self.wrap_up("Time is almost up.")
      except openai.OpenAIError as exc:
        if await self.wait_out(exc):
          continue
        raise  # solve() hands in what is saved
      self.replies, self.outages = self.replies + 1, 0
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
      pictures, did = [], []
      for call, args in zip(reply.calls.values(), arguments):
        result = await self.run_tool(call["name"], args) if isinstance(args, dict) else args
        if reply.finish == "length" and isinstance(args, str):
          result += f" Your reply hit the {self.max_output}-token output limit; write large files in parts."
        if isinstance(result, tuple):
          result, url = result
          pictures.append((result, url))
        did.append((call["name"], args if isinstance(args, dict) else call["arguments"], result))
        self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": await self.shorten(result)})
      if self.ending is not None:
        return self.ending
      stuck = self.notice_loop(did)
      if stuck is None:
        self.count["stopped_looping"] = 1
        await self.session.log(f"loop: {self.stale} turns with nothing new, {self.repeats} with no new call; ending")
        return await self.wrap_up("You are repeating the same steps and nothing changes.")
      self.messages[-1]["content"] += stuck + await self.reminder()
      self.show(pictures)
      if self.prompt_tokens > self.compact_at():
        await self.compact()

  def notice_loop(self, did: list[tuple[str, Any, str]]) -> str | None:
    """Returns a warning when turns bring nothing new, "" when all is well, or None when the work has to end.

    Running the same program again after an edit is normal work, and the edit is a new call. So only turns in a row count,
    and one new call or one new result starts the count again.
    """
    new_call = new_result = waiting = False
    for name, args, result in did:
      call = name + " " + (args if isinstance(args, str) else json.dumps(args, sort_keys=True))
      waiting = waiting or bool(WAITS.search(call))
      new_call = new_call or call not in self.seen
      known = self.seen.setdefault(call, set())
      new_result = new_result or hash(result) not in known
      known.add(hash(result))
    self.repeats = 0 if new_call else self.repeats + 1
    if new_call or new_result:
      self.stale = 0
    elif not waiting:  # waiting for a long calculation looks the same each time
      self.stale += 1
    self.count["stale_most"] = max(self.count["stale_most"], self.stale)
    if self.stale >= STALE_STOP or self.repeats >= REPEAT_STOP:
      return None
    if self.stale >= STALE_WARN:
      return (f"\n[You have made the same calls {self.stale + 1} times with the same results. Doing it again will not help."
              " Read the last message again and try another way, or save what you have and call finish."
              f" The work ends by itself after {STALE_STOP - self.stale} more.]")
    return ""

  def say(self, text: str) -> None:
    self.messages.append({"role": "user", "content": text})

  # ------------------------------------------------------- money and attention
  def set_effort(self) -> None:
    """Full effort for the plan and for repairs, the routine one in between."""
    if self.effort:
      hard = self.turns < self.hard_until
      self.effort = {"reasoning_effort": core.EFFORT if hard else ROUTINE_EFFORT}
    self.turns += 1

  async def shorten(self, result: str) -> str:
    """Shows the model the start and the end of a long result, and keeps the whole in a file."""
    if len(result) <= RESULT_CHARS + 500:
      return result
    self.outputs += 1
    path = f"{BOX}/work/result-{self.outputs}.txt"
    try:
      await self.session.write_file(path, result)
    except taskbridge.TaskError:
      return core.clip(result, RESULT_CHARS)
    return core.clip(result, RESULT_CHARS) + f"\n[the longer version is in {path}; search it with grep]"

  async def reminder(self) -> str:
    """Time and money left, said only when it matters."""
    left = self.session.time_left()
    used = self.usd / MAX_TASK_USD
    words = f"\n[{int(left // 60)} minutes left]" if left is not None and (left < 3600 or self.turns % 10 == 1) else ""
    if used > 0.3 and "first" not in self.warned:
      self.warned.add("first")
      missing = self.named_outputs([])
      if missing:
        r = await self.session.exec("ls -d " + " ".join(shlex.quote(m) for m in missing) + " 2>/dev/null", 60)
        missing = [m for m in missing if m not in (r["output"] or "").split("\n")]
      if missing:
        words += ("\n[30% of this task's money is used and these files do not exist yet: " + ", ".join(missing)
                  + ". Save a complete first version now.]")
    if used > 0.6 and "late" not in self.warned:
      self.warned.add("late")
      words += "\n[60% of this task's money is used. Finish what decides the score, then call finish.]"
    if used > 0.85 and "last" not in self.warned:
      self.warned.add("last")
      words += "\n[85% of this task's money is used. Save the files and call finish now.]"
    return words

  def metrics(self) -> str:
    """Counters for the run page: numbers only, so they can be public."""
    book = self.book
    row = {"usd": round(self.usd, 4), "turns": self.turns, "gate_rounds": self.gate_rounds, "limits": len(book.items),
           "limits_failing": len(book.failing()), "limits_unproven": len(book.unchecked()),
           "limits_passing": sum(1 for v in book.items.values() if v["ok"]), **self.count}
    return "METRIC " + json.dumps({k: round(v, 4) for k, v in row.items()})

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
        "open_card": self.open_card,
        "record_limits": self.record_limits,
        "set_check": self.set_check,
        "explain_limit": self.explain_limit,
        "run_checks": self.run_checks,
        "finish": self.hand_in,
    }.get(name)
    if mine is None:
      return await super().run_tool(name, args)
    await self.session.log(f"{name} {json.dumps(args)[:300]}")
    if name == "set_check" and not args.get("program"):
      return "error: send the program"
    try:
      result = await mine(**args)
      return result if isinstance(result, tuple) else core.clip(result)
    except (taskbridge.TaskError, AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
      return f"error: {type(exc).__name__}: {exc}"

  async def open_card(self, card: str) -> str:
    if card not in CARD and card not in REFERENCE:
      return f"error: no card {card!r}. There are: {', '.join([*CARD, *REFERENCE])}"
    self.count["cards"] += 1
    return CARD[card][1] if card in CARD else REFERENCE[card][2]

  async def record_limits(self, limits: Any) -> str:
    return await self.book.record(limits)

  async def set_check(self, program: str, ids: Any = None, id: str = "") -> str:  # pylint: disable=redefined-builtin
    if isinstance(ids, str):
      ids = re.findall(r"[A-Za-z0-9-]+", ids)
    return await self.book.attach([str(k).lower() for k in (ids or [id])], program)

  async def explain_limit(self, id: str, file: str, words: str, how_confirmed: str) -> str:  # pylint: disable=redefined-builtin
    spoken = file.strip().lower() in ("summary", "final message", "message")
    return await self.book.explain(str(id).lower(), file if spoken else self.path(file), words, how_confirmed)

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
    self.book.outputs = sorted(set(paths + missing))
    await self.book.run_all()
    failing, unchecked = self.book.failing(), self.book.unchecked()
    parts = []
    if bad:
      parts.append("Files:\n- " + "\n- ".join(bad))
    self.count["file_problems"] = len(bad)
    self.count["unsourced"] = len(self.book.unsourced())
    self.count["by_reading"] = len(self.book.by_reading())
    self.count["hollow"] = max(self.count["hollow"], sum(len(v) for v in self.book.hollow.values()))
    self.book.stuck = {k: self.book.stuck.get(k, 0) + 1 for k in failing}
    if failing:
      parts.append("Limits that fail on the saved files:\n" + "\n".join(self.book.line(k) for k in failing))
      again = [k for k in failing if self.book.stuck[k] > 1]
      if again:
        parts.append("These failed before too: " + ", ".join(again) + ". Patching has not worked. Go back to the source,"
                     " work the requirement out again by another method, and check the check program as well.")
    if LIMITS and unchecked:
      parts.append("Limits with no proof yet (use set_check, or explain_limit when no program can test it):\n"
                   + "\n".join(self.book.line(k) for k in unchecked))
    if LIMITS and not self.book.items and self.gate_rounds == 1:
      parts.append("You recorded no hard limits. Read the task and its documents again and record every one, including"
                   " file and format rules. If there are truly none, call finish again.")
    if LIMITS and self.gate_rounds == 1 and self.book.unsourced():
      parts.append("Limits whose quote or number is not in the document you named. Correct the document, clause or value, or"
                   " drop the limit if nothing supports it:\n"
                   + "\n".join(self.book.line(k) for k in self.book.unsourced()[:25]))
    await self.session.log(
        f"gate {self.gate_rounds}: {len(bad)} file problems, {len(self.book.items)} limits, {len(failing)} failing,"
        f" {len(unchecked)} unproven, ${self.usd:.2f} so far")
    await self.session.log(self.metrics())
    if parts:
      self.hard_until = self.turns + FIX_TURNS
    if parts and not last:
      if notes:
        parts.append("Worth a look:\n- " + "\n- ".join(notes))
      final = self.gate_rounds == MAX_GATE_ROUNDS
      return ("Not accepted yet.\n\n" + "\n\n".join(parts) + "\n\nFix these, save the files and call finish again. "
              + ("This is the last round. Show every limit that you still cannot meet as not met, in the deliverable and"
                 " in the summary, with the value and the limit." if final else
                 "If a limit cannot be met, say so plainly in the deliverable and the summary."))
    if not parts:
      await self.keep(paths)
      if not self.asked_cheaper and not last and AIM.search(self.session.instruction) and self.usd < 0.6 * MAX_TASK_USD:
        self.asked_cheaper = True
        return ("Every check passed, and this version is kept. The task also rewards a better design. If you have not yet"
                " searched the allowed options with code for a cheaper, lighter or shorter one that passes every check, do"
                " it now and save it. A second engineer then reads the final version, so finish improving first. Call"
                " finish again when it is as good as you can make it.")
      if LIMITS and not self.asked_first and not last and written(paths or self.named_outputs([])) and self.usd < 0.6 * MAX_TASK_USD:
        self.asked_first = True
        return ("Every check passed, and this version is kept. Your answer is a written one, and checks cannot see whether it"
                " rests on the right ground. Open the saved files and answer these four questions from the records, each with"
                f" the document it comes from:\n\n{FIRST}{self.pages}\n\nWhere an answer changes the decision, correct the decision and"
                " every table, figure and condition that rests on it. Where the files already hold up, change nothing. Then"
                " call finish again; a second engineer reads the final version.")
    elif self.best:
      await self.restore()
    if READER and not self.read_once and not last and self.time_for_reader():
      self.read_once = True
      self.reviewed = await self.stamp(paths)
      problems = await self.independent_reader(paths)
      self.count["reader_problems"] = len(problems)
      if problems:
        self.hard_until = self.turns + FIX_TURNS
        listed = "\n".join(
            f"{i}. {'THIS DECIDES THE ANSWER. ' if decides(p) else ''}{p.get('what')} ({p.get('where')}). Evidence: {p.get('evidence')}"
            for i, p in enumerate(problems, 1))
        extra = ("\n\nThese were also worth a look:\n- " + "\n- ".join(notes)) if notes else ""
        return ("Every check passed. A second engineer worked out the key results first, then read your files and reported the"
                f" problems below. They can be wrong too.\n\n{listed}{extra}\n\nTest each one against the source. Fix"
                " the real ones. One that decides the answer is fixed only when the decision, every table and every condition"
                " say the same; a caveat beside the old result, or a new name for it, is no correction. Add any missed hard limit"
                " with record_limits and set_check, and leave correct work alone. Then call finish again.")
    if self.reviewed and await self.stamp(paths) != self.reviewed:
      self.count["changed_after_reader"] = 1
    self.disclose()
    return None

  def disclose(self) -> None:
    """Names every limit that is not proven in the final message, so that nothing is handed in as met when it is not."""
    open_ones = self.book.failing() + self.book.unchecked()
    if open_ones and "Not shown to be met:" not in self.session.final_message:
      self.session.final_message += "\n\nNot shown to be met:\n" + "\n".join(
          f"- {self.book.items[k]['must']} [{self.book.items[k]['document'] or 'no source'}]" for k in open_ones[:40])
    self.count["handed_in_open"] = len(open_ones)

  async def stamp(self, paths: list[str]) -> str:
    """A fingerprint of every deliverable."""
    names = " ".join(shlex.quote(p) for p in paths)
    r = await self.session.exec(f"find {names} -type f -exec md5sum {{}} + 2>/dev/null | sort", 120) if names else None
    return r["output"] if r else ""

  def time_for_reader(self) -> bool:
    left = self.session.time_left()
    return (left is None or left > 900) and self.usd < MAX_TASK_USD * (1 - READER_SHARE)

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

  def second_engineer(self, paths: list[str]) -> Reader:
    return Reader(self, paths)

  async def independent_reader(self, paths: list[str]) -> list[dict[str, Any]]:
    """Has a fresh conversation look for problems the solver missed. No answer is not the same as no problems."""
    reader = self.second_engineer(paths)
    try:
      found = await reader.read()
    except (core.OutOfTime, core.CutOff, openai.OpenAIError, taskbridge.TaskError) as exc:
      await self.session.log(f"reader stopped: {type(exc).__name__}: {str(exc)[:200]}")
      found = None
    self.usd += reader.usd
    self.count["reader_usd"] = reader.usd
    self.count["reader_expected"] = reader.count["reader_expected"]
    for k in ("prompt_tokens", "cached_tokens", "output_tokens", "thinking_tokens"):
      self.count[k] += reader.count[k]
    problems = found_problems(found)
    self.count["reader_answers"] = len(answered(found))
    self.count["reader_decides"] = sum(map(decides, problems))
    self.count["reader_verdict"] = 0 if found is None else 1
    await self.session.log(f"reader: {'no verdict' if found is None else f'{len(problems)} problems'}, ${reader.usd:.2f}")
    return problems

  async def wrap_up(self, why: str) -> str:
    """Ends the task when time or money runs out, on the best version there is."""
    text = await self.finish(why)
    try:
      await self.book.run_all()
      if self.best and self.book.failing():
        await self.restore()
      self.session.final_message = text
      self.disclose()
      text = self.session.final_message
    except (taskbridge.TaskError, KeyError):
      pass
    return text

  async def wait_out(self, exc: Exception) -> bool:
    """Waits while the model service is down. Returns False when waiting cannot help or there is no time for it."""
    refused = isinstance(exc, core.StreamBadRequest) or (
        isinstance(exc, openai.APIStatusError) and exc.status_code < 500 and exc.status_code not in (408, 409, 429))
    left = self.session.time_left()
    if refused or self.outages >= len(PATIENCE):
      return False
    wait = PATIENCE[self.outages]
    if left is not None and left - wait < self.finish_margin + 60:
      return False
    self.outages += 1
    self.count["outages"] += 1
    await self.session.log(f"the model service is down ({type(exc).__name__}); trying again in {wait}s")
    await asyncio.sleep(wait)
    return True

  async def hand_over(self, exc: Exception) -> str:
    """Hands in what is saved when the work cannot go on, without asking the model for anything."""
    self.count["cut_short"] = 1
    await self.session.log(f"cut short: {type(exc).__name__}: {str(exc)[:300]}")
    there: list[str] = []
    try:
      await self.book.run_all()
      if self.best and self.book.failing():
        await self.restore()
      named = sorted(set(self.best + self.book.outputs + self.named_outputs([])))
      if named:
        r = await self.session.exec("ls -d " + " ".join(shlex.quote(p) for p in named) + " 2>/dev/null", 60)
        there = [p for p in named if p in (r["output"] or "").split("\n")]
    except (taskbridge.TaskError, KeyError):
      pass  # the container may be gone too; say what there is to say
    self.session.final_message = self.session.final_message or (
        "The work was cut short by a fault before it was finished, so this is the last saved state. Nobody has reviewed it."
        + ("\n\nSaved files:\n" + "\n".join(f"- {p}" for p in there) if there else ""))
    self.disclose()
    return self.session.final_message

  async def compact(self, force: bool = False) -> bool:
    """Shortens the history, then puts the limit list back, so that it is never lost with the old turns."""
    done = await super().compact(force)
    if done and not force and self.prompt_tokens > 0.7 * self.compact_at():
      # cutting a little each turn would spoil the cached prompt every time, so make real room once
      await super().compact()
    if done and self.book.items:
      self.count["compactions"] += 1
      self.messages = [m for m in self.messages if not str(m.get("content")).startswith(LIST_MARK)]
      rows = "\n".join(self.book.line(k).split("\n")[0] for k in self.book.items)
      self.say(f"{LIST_MARK}, kept by the program ({BOX}/limits.json has the details):\n" + core.clip(rows, 12_000))
      self.prompt_tokens = self.estimate_prompt_tokens()
    return done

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
    for k, v in (("prompt_tokens", u.prompt_tokens or 0), ("cached_tokens", cached), ("output_tokens", out),
                 ("thinking_tokens", thinking)):
      self.count[k] += v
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
    self.output_ceiling = min(self.output_ceiling, READER_OUTPUT)
    self.cap = min(MAX_TASK_USD * READER_SHARE, max(0.0, MAX_TASK_USD - owner.usd))  # dollars, and it is never passed

  def claims(self) -> str:
    """Limits with no program behind them: the weakest proof there is, so each one gets looked at."""
    book = self.owner.book
    rows = [f"- {book.items[k]['must']} ({book.items[k]['document']}). They point to \"{book.items[k]['explained']['words']}\""
            f" in {book.items[k]['explained']['file']}: {book.items[k]['explained']['how']}" for k in book.by_reading()]
    return ("\n\nREQUIREMENTS THEY SAY ARE MET, WITH NO PROGRAM BEHIND THEM. Test every one against the source:\n"
            + "\n".join(rows)) if rows else ""

  def their_work(self, own: str) -> str:
    """The second part: their files and summary, beside the results the reader worked out alone."""
    return ("PART 2. THEIR WORK\n\nTHEIR DELIVERABLES\n" + ("\n".join(self.paths) or "(see the task for where they belong)")
            + "\n\nTHEIR SUMMARY\n" + self.session.final_message + self.claims()
            + "\n\nFOUR QUESTIONS THAT CAN OVERTURN AN ANSWER. Put them to the files first:\n" + FIRST + self.owner.pages
            + ("\n\n" + MEMO_POINTS if written(self.paths) else "")
            + "\n\nYOUR OWN RESULTS FROM PART 1\n" + (core.clip(own, 8000) or "(none written down)")
            + "\n\nCompare the two, then end with the JSON object that has the problems list.")

  async def read(self) -> dict[str, Any] | None:
    before = await self.stamp(self.paths)
    self.messages = [
        {"role": "system", "content": READER_SYSTEM.format(box=BOX)},
        {"role": "user", "content": "THE TASK THE OTHER ENGINEER WAS GIVEN\n\n" + self.session.instruction
         + "\n\nStart with part 1."},
    ]
    summary, found, dearest, alone = self.session.final_message, None, 0.0, True
    reminded = not written(self.paths)  # for a design the four questions may stay open
    try:
      for turn in range(READER_TURNS + 1):
        # one more look and the closing report must both still fit
        final = turn == READER_TURNS or self.usd + 2.5 * max(dearest, 0.01) > self.cap
        if self.usd >= self.cap:
          break
        if alone and final:  # no room for part 1: at least look at the work
          alone = False
          self.say(self.their_work(""))
        # part 1 may use half of the turns and half of the money
        enough = alone and (turn >= READER_TURNS // 2 or self.usd + 1.5 * dearest > self.cap / 2)
        if final:
          self.say("Stop checking now and report what you have confirmed, as the JSON object with the problems list.")
        elif enough:
          self.say("Stop part 1 now. Write down the results you have, as the JSON object with the expected list.")
        was = self.usd
        reply = await self.complete(tool_choice="none" if final or enough else "auto")
        dearest = max(dearest, self.usd - was)
        if reply.text or reply.calls:
          self.messages.append(reply.message())
        if alone and (enough or not reply.calls):
          own = core.visible(reply.text)
          self.count["reader_expected"] = len((final_json(own, "expected") or {}).get("expected", []))
          alone = False
          self.say(self.their_work(own))
          continue
        if not reply.calls or final:
          found = final_json(core.visible(reply.text))
          if found is None and not final:
            self.say("End with the JSON object described in your instructions.")
            continue
          open_ones = [n for n in re.findall(r"^(\d)\. ", FIRST, re.M) if n not in answered(found)]
          if open_ones and not reminded and not final:
            reminded = True
            self.say(f"Question {', '.join(open_ones)} of the four has no answer with a proof yet. Settle it in their files and"
                     " in the record, then send the whole JSON object again, with all four under questions.")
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
          self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": await self.shorten(result)})
        self.show(pictures)
        if self.prompt_tokens > self.compact_at():
          await self.compact()
    finally:
      self.session.final_message = summary
      if before and await self.stamp(self.paths) != before:
        await self.session.log("reader changed a deliverable; putting the solver's version back")
        await self.owner.restore()
    return found


async def solve(session: taskbridge.Session, engineer: type[LimitAgent] = LimitAgent) -> str:
  """Runs one task and returns the final message."""
  print(f"task: workdir {session.workdir}, model {core.MODEL}, {len(session.mcp_servers)} MCP server(s)",
        file=sys.stderr)
  agent = engineer(session)
  try:
    return await agent.run()
  except taskbridge.Cancelled:
    raise
  except Exception as exc:  # pylint: disable=broad-exception-caught
    if not agent.replies:
      raise  # nothing was done; an honest error lets the evaluator start the task again
    return await agent.hand_over(exc)
  finally:
    print(agent.metrics(), file=sys.stderr)
    try:
      await session.log(agent.metrics())
    except Exception:  # pylint: disable=broad-exception-caught
      pass  # the evaluator may have hung up already
