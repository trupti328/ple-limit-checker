"""Practice only: runs this harness on the entrant's own subscription instead of a paid API key.

The official Agent SDK holds the conversation, signed in with the entrant's own token (`claude setup-token`). It gets
this harness's tools and no others: its built-in tools, web search among them, are off, and the run stops if one shows up.
The map, the cards, the limit list, the gate and the second engineer are the same code as in the contest entry.
serve.py never loads this file: the entry itself runs on the model named in submission.yaml.

Usage: PORT=8765 plan_run.py          serves tasks, for the kit's eval/run.py --url ws://127.0.0.1:8765
       plan_run.py --check            one short question, to test the sign-in and the tools
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import sys
from typing import Any, Awaitable, Callable

os.environ.setdefault("MODEL_NAME", "claude-sonnet-5-6")
for paid in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):  # these would be used before the plan, and billed
  os.environ.pop(paid, None)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import claude_agent_sdk as sdk  # noqa: E402
import core  # noqa: E402
import harness  # noqa: E402
import taskbridge  # noqa: E402

EFFORT = os.environ.get("PLAN_EFFORT") or "medium"
SERVER = "task"
QUIET = {
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1", "ENABLE_TOOL_SEARCH": "false", "MAX_MCP_OUTPUT_TOKENS": "50000",
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(core.COMPACT_AT_TOKENS),
}
RECEIVED = ("Received. End your turn now, without another tool call. The checks run next, and their result comes as the next"
            " message.")


class PlanStopped(core.OutOfTime):
  """The plan's limit is reached, or the sign-in failed. What is saved gets handed in."""


class Talk:
  """One conversation on the plan, with the given tools only."""

  def __init__(self, tools: list[dict[str, Any]], use: Callable[[str, dict[str, Any]], Awaitable[Any]], system: str,
               max_turns: int | None = None, max_usd: float | None = None):
    self.usd = 0.0  # what the same work would cost by the token; the plan is not charged for it
    self.tokens = {"prompt_tokens": 0, "cached_tokens": 0, "output_tokens": 0}
    self.windows: dict[str, float] = {}  # share of each plan limit in use, as last told
    self.replies = 0
    self._seen: set[str] = set()
    self._names = {f"mcp__{SERVER}__{t['function']['name']}" for t in tools}
    one_at_a_time = asyncio.Lock()

    def made(spec: dict[str, Any]) -> Any:
      async def handler(args: dict[str, Any]) -> dict[str, Any]:
        async with one_at_a_time:
          result = await use(spec["name"], args)
        text, url = result if isinstance(result, tuple) else (result, "")
        content = [{"type": "text", "text": text}]
        if url:
          kind, _, data = url.removeprefix("data:").partition(";base64,")
          content.append({"type": "image", "data": data, "mimeType": kind})
        return {"content": content}
      return sdk.tool(spec["name"], spec["description"], spec["parameters"])(handler)

    self.client = sdk.ClaudeSDKClient(sdk.ClaudeAgentOptions(
        model=core.MODEL, effort=EFFORT, system_prompt=system, tools=[], allowed_tools=sorted(self._names),
        mcp_servers={SERVER: sdk.create_sdk_mcp_server(SERVER, tools=[made(t["function"]) for t in tools])},
        strict_mcp_config=True, permission_mode="dontAsk", setting_sources=[], skills=[], max_turns=max_turns,
        max_budget_usd=max_usd, env=QUIET, extra_args={"no-session-persistence": None}))

  async def __aenter__(self) -> Talk:
    await self.client.connect()
    return self

  async def __aexit__(self, *exc: Any) -> None:
    await self.client.disconnect()

  async def ask(self, text: str, seconds: float | None = None) -> str:
    """Sends a message and returns the last words of the answer, after all its tool calls."""
    return await asyncio.wait_for(self._ask(text), seconds)

  async def _ask(self, text: str) -> str:
    words, trouble = "", ""
    await self.client.query(text)
    async for m in self.client.receive_response():
      if isinstance(m, sdk.SystemMessage) and m.subtype == "init":
        extra = set(m.data.get("tools", [])) - self._names
        if extra:
          raise RuntimeError(f"tools that do not belong to the harness: {sorted(extra)}")
      elif isinstance(m, sdk.RateLimitEvent):
        info = m.rate_limit_info
        if info.utilization is not None and info.rate_limit_type:
          self.windows[info.rate_limit_type] = info.utilization
        if info.status == "rejected":
          trouble = f"the plan's {info.rate_limit_type} limit is reached"
      elif isinstance(m, sdk.AssistantMessage):
        if m.error:
          trouble = str(m.error)
        if m.message_id not in self._seen:
          self._seen.add(m.message_id)
          self.replies += 1
          self.usd += self.price(m.usage or {})
        said = "".join(b.text for b in m.content if isinstance(b, sdk.TextBlock))
        words = said or words
      elif isinstance(m, sdk.ResultMessage):
        self.settle(m)
        if m.is_error and m.subtype == "success":
          trouble = trouble or str(m.api_error_status or m.terminal_reason)
        elif not m.is_error:
          trouble, words = "", m.result or words
    if trouble:
      raise PlanStopped(f"{trouble}: {words[:200]}" if words else trouble)
    return words

  @staticmethod
  def price(u: dict[str, Any]) -> float:
    i, o, c = harness.PRICES.get(core.MODEL, (3, 15, 0.3))
    return (((u.get("input_tokens") or 0) + 1.25 * (u.get("cache_creation_input_tokens") or 0)) * i
            + (u.get("cache_read_input_tokens") or 0) * c + (u.get("output_tokens") or 0) * o) / 1e6

  def settle(self, m: Any) -> None:
    """The closing message has the exact totals of the conversation so far."""
    if m.total_cost_usd:
      self.usd = m.total_cost_usd
    rows = list((m.model_usage or {}).values())
    if rows:
      total = lambda key: sum(r.get(key) or 0 for r in rows)
      cached = total("cacheReadInputTokens")
      self.tokens = {"prompt_tokens": total("inputTokens") + total("cacheCreationInputTokens") + cached,
                     "cached_tokens": cached, "output_tokens": total("outputTokens")}


class OnPlan:
  """Keeps a harness agent's counters in step with its conversation."""

  talk: Talk | None = None

  async def ask(self, text: str) -> str:
    left = self.session.time_left()
    seconds = None if left is None else max(5, left - self.finish_margin / 2)
    try:
      return await self.talk.ask(text, seconds)
    except asyncio.TimeoutError as exc:
      raise PlanStopped("time is almost up") from exc
    finally:
      await self.tally()

  _told = (0.0, 0, {"prompt_tokens": 0, "cached_tokens": 0, "output_tokens": 0})

  async def tally(self) -> None:
    usd, replies, tokens = self._told
    new = {k: v - tokens[k] for k, v in self.talk.tokens.items()}
    self.usd += self.talk.usd - usd
    self.turns += self.talk.replies - replies
    self.replies += self.talk.replies - replies
    for k, v in new.items():
      self.count[k] += v
    self.count["on_plan"] = 1
    for name, share in self.talk.windows.items():
      if name in ("five_hour", "seven_day"):
        self.count[f"plan_{name}"] = share
    self._told = (self.talk.usd, self.talk.replies, dict(self.talk.tokens))
    if new["prompt_tokens"] > 0:
      await self.session.usage(core.MODEL, new["prompt_tokens"], new["output_tokens"], new["cached_tokens"])

  async def complete(self, *args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("plan mode makes no calls of its own")


class PlanReader(OnPlan, harness.Reader):
  """The second engineer, in a conversation of its own."""

  async def use(self, name: str, args: dict[str, Any]) -> Any:
    await self.tally()
    if self.usd > self.cap:
      return "Stop checking now and report what you have confirmed, as the JSON object."
    result = await self.run_tool(name, args)
    return result if isinstance(result, tuple) else await self.shorten(result)

  async def read(self) -> dict[str, Any] | None:
    before = await self.stamp(self.paths)
    summary, found = self.session.final_message, None
    self.talk = Talk(self.tools, self.use, harness.READER_SYSTEM.format(box=harness.BOX), harness.READER_TURNS, self.cap * 1.5)
    try:
      async with self.talk:
        own = await self.ask("THE TASK THE OTHER ENGINEER WAS GIVEN\n\n" + self.session.instruction + "\n\nStart with part 1."
                             " End it with the JSON object that has the expected list; part 2 comes in the next message.")
        self.count["reader_expected"] = len((harness.final_json(own, "expected") or {}).get("expected", []))
        found = harness.final_json(await self.ask(self.their_work(own)))
        open_ones = [n for n in "1234" if n not in harness.answered(found)]
        if found is None or (open_ones and harness.written(self.paths)):
          again = await self.ask(f"Question {', '.join(open_ones)} of the four has no answer with a proof yet. Settle it in their"
                                 " files and in the record, then send the whole JSON object again, with all four under questions.")
          found = harness.final_json(again) or found
    finally:
      self.session.final_message = summary
      if before and await self.stamp(self.paths) != before:
        await self.session.log("reader changed a deliverable; putting the solver's version back")
        await self.owner.restore()
    return found


class PlanAgent(OnPlan, harness.LimitAgent):
  """The solver."""

  halt = ""  # why the work has to end
  handed: dict[str, Any] | None = None  # what finish was called with

  def second_engineer(self, paths: list[str]) -> PlanReader:
    return PlanReader(self, paths)

  async def use(self, name: str, args: dict[str, Any]) -> Any:
    """Carries out one tool call, with the same reminders and stops as in the entry."""
    await self.tally()
    left = self.session.time_left()
    if left is not None and left < self.finish_margin:
      self.halt = "Time is almost up."
    elif self.usd > harness.MAX_TASK_USD:
      self.halt = "The budget for this task is used up."
    if self.halt:
      return f"{self.halt} No more tools. Answer with your final summary: what you delivered, where, and the key results."
    if name == "finish":
      self.handed = args
      return RECEIVED
    result = await self.run_tool(name, args)
    text, url = result if isinstance(result, tuple) else (result, "")
    text = await self.shorten(text)
    stuck = self.notice_loop([(name, args, text)])
    if stuck is None:
      self.count["stopped_looping"] = 1
      self.halt = "You are repeating the same steps and nothing changes."
      stuck = f"\n{self.halt} Answer with your final summary."
    text += stuck + await self.reminder()
    return (text, url) if url else text

  async def run(self) -> str:
    system, first = await self.opening()
    self.talk = Talk(self.tools, self.use, system)
    async with self.talk:
      text, nudges = await self.ask(first), 0
      while True:
        self.session.final_message = text or self.session.final_message
        if self.halt:
          return await self.wrap_up(self.halt)
        if self.handed is not None:
          args, self.handed, nudges = self.handed, None, 0
          answer = await self.run_tool("finish", args)
          if self.ending is not None:
            return self.ending
        elif nudges >= 2:
          answer, nudges = await self.gate([], text), 0
          if answer is None:
            return self.session.final_message
        else:
          nudges += 1
          answer = "Continue the task. When it is done, call finish with the deliverables and your summary."
        text = await self.ask(answer)

  async def finish(self, why: str) -> str:
    return self.session.final_message  # the last answer already is the summary


async def check() -> None:
  """Asks one short question, to prove the sign-in, the tool and the picture."""
  red = "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAF0lEQVR4nGO4w8BAEiJN9aiGUQ1DSgMA0s/cAYOCNPwAAAAASUVORK5CYII="

  async def use(name: str, args: dict[str, Any]) -> Any:
    return "the code is 4711", "data:image/png;base64," + red
  ping = core.tool("ping", "Returns a code and a picture of one colour.", [])
  async with Talk([ping], use, "You test a connection.", 4, 0.5) as talk:
    try:
      said = await talk.ask("Call ping once. Then answer with the code and the colour in the picture, nothing else.", 120)
    except PlanStopped as exc:  # no task is involved yet, so the reason may be shown
      print(f"PLAN stopped, {exc}")
      raise SystemExit(1) from exc
    good = "4711" in said
    print(f"PLAN {'ok' if good else 'bad'}, replies {talk.replies}, worth ${talk.usd:.4f}, limits {talk.windows}")
    if "--show" in sys.argv:
      print(said)
    if not good:
      raise SystemExit(1)


async def solve(session: taskbridge.Session) -> str:
  return await harness.solve(session, PlanAgent)


if __name__ == "__main__":
  if "--check" in sys.argv:
    asyncio.run(check())
  else:
    taskbridge.run(solve)
