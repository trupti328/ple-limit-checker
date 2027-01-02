"""A pretend model for free tests: speaks Chat Completions, costs nothing, knows no engineering.

    python3 tools/mock_model.py 4000

It writes a small stand-in where a practice task wants its file, so that the export can be tested. It can also answer a short prompt, create the small file the kit's smoke task asks for, call one MCP tool and
save what it says, and hand in. Enough for `kit check`. Where it may not write, it tries other folders, and after a few
tries it hands in without a file, so a free run always comes to an end.
"""
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TRIES = 4  # tool results after which it stops trying to save a file


def example(shape, top=None, depth=0):
  """A smallest value that fits a JSON schema, so that a grader which asks for a fixed form gets one."""
  top = shape if top is None else top
  if depth > 12 or not isinstance(shape, dict):
    return "stand-in"
  if "$ref" in shape:
    found = top
    for part in shape["$ref"].lstrip("#/").split("/"):
      found = found.get(part, {})
    return example(found, top, depth + 1)
  for several in ("anyOf", "oneOf", "allOf"):
    if shape.get(several):
      return example(shape[several][0], top, depth + 1)
  if "const" in shape:
    return shape["const"]
  if shape.get("enum"):
    return shape["enum"][0]
  kind = shape.get("type")
  kind = kind[0] if isinstance(kind, list) else kind
  if kind == "object" or "properties" in shape:
    return {k: example(v, top, depth + 1) for k, v in (shape.get("properties") or {}).items()}
  if kind == "array":
    return [example(shape.get("items") or {}, top, depth + 1) for _ in range(shape.get("minItems") or 0)]
  return {"integer": shape.get("minimum", 0), "number": shape.get("minimum", 0), "boolean": False, "null": None}.get(kind, "stand-in")


def decide(body):
  """Returns text, or a list of (tool name, arguments)."""
  form = body.get("response_format") or {}
  if form.get("type") == "json_schema":  # a grader that wants its answer in a fixed form
    return json.dumps(example((form.get("json_schema") or {}).get("schema") or {}))
  messages = body.get("messages") or []
  tools = {t["function"]["name"]: t["function"] for t in body.get("tools") or []}
  flat = lambda c: c if isinstance(c, str) else json.dumps(c)
  system = flat(messages[0].get("content") or "") if messages else ""
  if "checking someone else's" in system:
    return '{"problems": [], "limits_seen": []}'
  if tools and "bash" not in tools and isinstance(body.get("tool_choice"), dict):  # a grader that wants one tool used
    name = body["tool_choice"].get("function", {}).get("name") or next(iter(tools))
    return [(name, example(tools[name].get("parameters") or {}))]
  if not tools or body.get("tool_choice") == "none":
    return "ok"
  task = next((flat(m["content"]) for m in messages if m["role"] == "user"), "")
  done = [m for m in messages if m["role"] == "tool"]
  named = re.search(r"file named `([\w.]+)`", task)
  path = "/app/" + (named.group(1) if named else "note.txt")
  own = {"bash", "read_file", "write_file", "edit_file", "mcp_find", "mcp_call", "view_page", "open_card", "record_limits",
         "set_check", "explain_limit", "run_checks", "finish"}
  served = [n for n in tools if n not in own]
  if served and not done:
    return [(served[0], {k: "x" for k in (tools[served[0]].get("parameters") or {}).get("required") or []})]
  saved = re.search(r"stand-in saved (\S+)", " ".join(flat(m["content"]) for m in done))
  kept = any("now holds" in flat(m["content"]) for m in done)
  if len(done) >= TRIES and not saved and not kept:
    return [("finish", {"deliverables": [], "summary": "No stand-in could be saved."})] if "finish" in tools else "done"
  wanted = re.search(r"/filesystem/[\w./-]+/output/submission\.zip", task)
  if not named and "bash" in tools and not saved:
    place = f"Path({wanted.group(0)!r})" if wanted else (
        "next((p / 'output/solution.py' for p in box), Path('/app/output/memo.md'))" if "solution.py" in task else
        "next((p / 'submission/model.ifc' for p in box), Path('/app/output/memo.md'))" if "model.ifc" in task else
        "Path('/app/output/memo.md')")
    code = ("import zipfile\nfrom pathlib import Path\nbox = [p for p in sorted(Path('/app/files').glob('*')) if p.is_dir()]\n"
            f"for p in [{place}, Path.cwd() / 'output/memo.md', Path('/tmp/stand-in/memo.md')]:\n"
            "  try:\n"
            "    p.parent.mkdir(parents=True, exist_ok=True)\n"
            "    if p.suffix == '.zip':\n      with zipfile.ZipFile(p, 'w') as z: z.writestr('README.md', 'A stand-in from a free test run.')\n"
            "    else: p.write_text('# A stand-in from a free test run.\\n')\n"
            "    print('stand-in saved', p)\n    break\n"
            "  except OSError as e: print('not here:', type(e).__name__)")
    return [("bash", {"command": f"python3 - <<'PY'\n{code}\nPY"})]
  if not named and "bash" in tools:
    return [("finish", {"deliverables": [saved.group(1)], "summary": "A stand-in from a free test run."})] if "finish" in tools else "done"
  if not kept:
    words = re.sub(r"\n\[\d+ minutes left\]", "", flat(done[-1]["content"])).strip() if served else "HELLO"
    return [("write_file", {"path": path, "content": words + "\n"})]
  return [("finish", {"deliverables": [path], "summary": "done"})] if "finish" in tools else "done"


class Handler(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.0"

  def log_message(self, *args):
    pass

  def do_GET(self):
    self.reply({"data": [{"id": "gemini-helium", "object": "model"}]})

  def reply(self, value):
    raw = json.dumps(value).encode()
    self.send_response(200)
    self.send_header("Content-Type", "application/json")
    self.end_headers()
    self.wfile.write(raw)

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
    made = decide(body)
    print("FORM", (body.get("response_format") or {}).get("type"), "tools" if body.get("tools") else "no tools", flush=True)
    message, why = {"role": "assistant", "content": made}, "stop"
    if not isinstance(made, str):
      why = "tool_calls"
      message = {"role": "assistant", "content": None, "tool_calls": [
          {"index": i, "id": f"call_{len(body['messages'])}_{i}", "type": "function",
           "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(made)]}
    base = {"id": "mock", "created": 0, "model": body.get("model") or "mock"}
    usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
    if not body.get("stream"):
      self.reply({**base, "object": "chat.completion", "usage": usage,
                  "choices": [{"index": 0, "message": message, "finish_reason": why}]})
      return
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.end_headers()
    for part in ({"choices": [{"index": 0, "delta": message, "finish_reason": None}]},
                 {"choices": [{"index": 0, "delta": {}, "finish_reason": why}]}, {"choices": [], "usage": usage}):
      self.wfile.write(f"data: {json.dumps({**base, 'object': 'chat.completion.chunk', **part})}\n\n".encode())
    self.wfile.write(b"data: [DONE]\n\n")


if __name__ == "__main__":
  ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 4000), Handler).serve_forever()
