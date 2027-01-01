"""Starts the real server and plays the kit's smoke and MCP tasks over the real protocol, with the pretend model."""
import asyncio, base64, json, os, pathlib, socket, subprocess, sys, tempfile, unittest
import websockets

ROOT = pathlib.Path(__file__).resolve().parents[1]


def free_port():
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


class Wire(unittest.TestCase):
  def play(self, instruction, mcp=False):
    model, port = free_port(), free_port()
    env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
    env.update(PORT=str(port), MODEL_BASE_URL=f"http://127.0.0.1:{model}/v1", MODEL_API_KEY="x", MODEL_NAME="gemini-helium")
    procs = [subprocess.Popen([sys.executable, str(ROOT / "tools/mock_model.py"), str(model)]),
             subprocess.Popen([sys.executable, str(ROOT / "serve.py")], env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)]
    try:
      return asyncio.run(self.talk(port, instruction, mcp))
    finally:
      for p in procs:
        p.kill()
        p.wait()

  async def talk(self, port, instruction, mcp):
    files, spent = {}, []
    with tempfile.TemporaryDirectory() as d:
      for _ in range(100):
        try:
          ws = await websockets.connect(f"ws://127.0.0.1:{port}", ping_interval=None, proxy=None)
          break
        except OSError:
          await asyncio.sleep(0.1)
      servers = [{"name": "apps", "url": "http://127.0.0.1:8000/mcp/", "transport": "streamable-http"}] if mcp else []
      await ws.send(json.dumps({"type": "task", "protocol": 1, "session": "s", "instruction": instruction, "workdir": d,
                                "limits": {"agent_timeout_sec": 600, "exec_timeout_sec": 600}, "mcp_servers": servers}))
      while True:
        m = json.loads(await asyncio.wait_for(ws.recv(), 60))
        kind, out = m["type"], {"type": "result", "id": m.get("id")}
        if kind in ("done", "error"):
          await ws.close()
          return kind, m.get("final_message") or m.get("message"), files, spent
        if kind == "usage":
          spent.append(m)
        elif kind == "exec":
          p = subprocess.run(["bash", "-c", m["command"]], cwd=d, capture_output=True, timeout=60)
          await ws.send(json.dumps({**out, "exit_code": p.returncode, "timed_out": False, "truncated": False,
                                    "output": (p.stdout + p.stderr).decode("utf-8", "replace")}))
        elif kind == "write_file":
          data = base64.b64decode(m["content_b64"])
          files[m["path"]] = data
          if m["path"].startswith("/tmp/"):
            pathlib.Path(m["path"]).parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(m["path"]).write_bytes(data)
          await ws.send(json.dumps({**out, "ok": True, "size": len(data)}))
        elif kind == "http":
          ask = json.loads(base64.b64decode(m["body_b64"]) or b"{}")
          answer = {"initialize": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                   "serverInfo": {"name": "x", "version": "1"}},
                    "tools/list": {"tools": [{"name": "word", "description": "gives a word",
                                              "inputSchema": {"type": "object", "properties": {}}}]},
                    "tools/call": {"content": [{"type": "text", "text": "marigold"}]}}.get(ask.get("method"), {})
          raw = json.dumps({"jsonrpc": "2.0", "id": ask.get("id"), "result": answer}).encode()
          await ws.send(json.dumps({**out, "ok": True, "status": 200 if "id" in ask else 202, "truncated": False,
                                    "headers": {"content-type": "application/json"},
                                    "body_b64": base64.b64encode(raw if "id" in ask else b"").decode()}))

  def test_smoke(self):
    kind, _, files, spent = self.play("Create a file named `hello.txt` in the current working directory (`/app`) whose"
                                      " entire content is the single line:\n\nHELLO")
    self.assertEqual((kind, files["/app/hello.txt"]), ("done", b"HELLO\n"))
    self.assertTrue(spent and all(u["model"] == "gemini-helium" for u in spent))

  def test_mcp(self):
    kind, _, files, _ = self.play("Ask the tool for its word, then create a file named `mcp.txt` with it.", mcp=True)
    self.assertEqual((kind, files["/app/mcp.txt"]), ("done", b"marigold\n"))


if __name__ == "__main__":
  unittest.main()
