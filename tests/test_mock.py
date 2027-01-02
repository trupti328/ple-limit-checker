"""The pretend model has to come to an end on every task, also where it may not write."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
import mock_model  # noqa: E402

OWN = ["bash", "read_file", "write_file", "edit_file", "mcp_find", "mcp_call", "view_page", "open_card", "record_limits",
       "set_check", "explain_limit", "run_checks", "finish"]


class Mock(unittest.TestCase):
  def play(self, task, answer, extra=()):
    """Plays a task in which every tool gives the same answer. Returns the tools it called."""
    tools = [{"type": "function", "function": {"name": n, "parameters": {}}} for n in [*OWN, *extra]]
    messages, used = [{"role": "system", "content": "s"}, {"role": "user", "content": task}], []
    for _ in range(30):
      made = mock_model.decide({"messages": messages, "tools": tools})
      if isinstance(made, str):
        return used
      used.append(made[0][0])
      if made[0][0] == "finish":
        return used
      messages.append({"role": "tool", "content": answer})
    self.fail(f"no end: {used[:8]}")

  def test_ends_where_nothing_can_be_saved(self):
    for task in ("Write a memo.", "Create a file named `hello.txt`.", "Write output/solution.py", "Edit submission/model.ifc",
                 "Save /filesystem/x/output/submission.zip"):
      for extra in ((), ("apps__search",)):
        self.assertEqual(self.play(task, "error: read-only file system", extra)[-1], "finish")

  def test_hands_in_what_it_saved(self):
    self.assertEqual(self.play("Write a memo.", "stand-in saved /app/output/memo.md"), ["bash", "finish"])

  def test_cards_are_not_taken_for_a_tool_server(self):
    self.assertNotIn("open_card", self.play("Write a memo.", "x"))


if __name__ == "__main__":
  unittest.main()
