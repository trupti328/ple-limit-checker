"""The map and the cards: short, complete, and general engineering only."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CARDS = sorted((ROOT / "knowledge/cards").glob("*.md"))
PAGES = sorted((ROOT / "knowledge/reference").glob("*.md"))
ALL = [*CARDS, ROOT / "knowledge/map.md", ROOT / "knowledge/memo_points.md", ROOT / "knowledge/first_questions.md"]


class Knowledge(unittest.TestCase):
  def test_every_card_has_the_same_parts(self):
    self.assertGreaterEqual(len(CARDS), 10)
    for p in CARDS:
      text = p.read_text(encoding="utf-8")
      self.assertRegex(text, r"\A# .+\nUse when: .{30,260}\n", p.name)
      for part in ("Order of work", "Traps", "Check before finish"):
        self.assertIn(f"\n{part}\n", text, p.name)

  def test_short_enough(self):
    for p in ALL:
      self.assertLess(len(p.read_text(encoding="utf-8").split()), 700 if p.name == "map.md" else 420, p.name)

  def test_reference_pages_name_their_source(self):
    """What a code asks may be written down only with its edition and where it was read, and never with a project's facts."""
    self.assertTrue(PAGES)
    for p in PAGES:
      text = p.read_text(encoding="utf-8")
      self.assertRegex(text, r"\A# .+\nUse when: .{30,260}\nLook for: .+\nSource: .*\b20\d\d edition.+\n", p.name)
      re.compile(re.search(r"^Look for: (.+)$", text, re.M).group(1))
      self.assertIn("They win over this page", text, p.name)
      self.assertLess(len(text.split()), 700, p.name)
      self.assertEqual(re.findall(r"\b[A-Z]{1,5}-\d{2,}\b", text), [], p.name)
      self.assertNotRegex(text, r"(?i)\bdev task|\bgrader|\brubric", p.name)
      self.assertNotIn(p.stem, [c.stem for c in CARDS])

  def test_the_four_questions_stand_in_the_map(self):
    self.assertEqual((ROOT / "knowledge/map.md").read_text(encoding="utf-8").count("{first}"), 1)
    first = (ROOT / "knowledge/first_questions.md").read_text(encoding="utf-8")
    self.assertEqual(re.findall(r"^(\d)\. ", first, re.M), ["1", "2", "3", "4"])

  def test_helpers_named_on_cards_exist(self):
    have = set(re.findall(r"^def (\w+)", (ROOT / "container/limitkit.py").read_text(encoding="utf-8"), re.M)) | {"view_page"}
    for p in CARDS:
      row = re.search(r"^Helpers\n(.+)$", p.read_text(encoding="utf-8"), re.M)
      for name in re.findall(r"\b[a-z]+(?:_[a-z0-9]+)+\b", row.group(1)) if row else []:
        self.assertIn(name, have, p.name)

  def test_nothing_from_a_task(self):
    """The cards may hold no file, tag, site or answer of a task: no codes such as AB-123, and no measured values."""
    for p in ALL:
      text = p.read_text(encoding="utf-8")
      self.assertEqual(re.findall(r"\b[A-Z]{1,5}-\d{2,}\b|\b\d+[.,]\d+\b|\b(?:19|20)\d\d\b", text), [], p.name)
      self.assertNotRegex(text, r"(?i)\bdev task|\bgrader|\brubric", p.name)


if __name__ == "__main__":
  unittest.main()
