"""The lock on practice results: only the private key opens it, and nothing readable is left in it."""
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import lock_results  # noqa: E402
import unlock_results  # noqa: E402

SECRET = "the client requires 104 sprinkler heads"


def pair(folder, name):
  key, cert = folder / f"{name}.pem", folder / f"{name}.crt"
  config = folder / "req.cnf"
  config.write_text("[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN=test\n")
  subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", config, "-keyout", key, "-out", cert],
                 check=True, capture_output=True)
  return key, cert


class Lock(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.d = pathlib.Path(self.tmp.name)
    (self.d / "runs/one/.git").mkdir(parents=True)
    (self.d / "runs/one/log.txt").write_text(SECRET)
    (self.d / "runs/one/model.bin").write_bytes(bytes(range(256)) * 4000)
    (self.d / "runs/one/proxy.log").write_text("key=abc")
    (self.d / "runs/one/.git/config").write_text("x")
    (self.d / "run.log").write_text("all of it: " + SECRET)
    self.key, self.cert = pair(self.d, "mine")
    self.out = self.d / "x.cms"
    self.made = lock_results.lock(self.out, [self.d / "runs", self.d / "run.log", self.d / "not-there"], self.cert)

  def tearDown(self):
    self.tmp.cleanup()

  def test_only_the_key_opens_it(self):
    self.assertEqual(self.made["files"], 3)
    self.assertNotIn(b"sprinkler", self.out.read_bytes())
    new = self.d / "opened"
    self.assertEqual(unlock_results.unlock(self.out, self.key, new), 3)
    self.assertEqual((new / "runs/one/log.txt").read_text(), SECRET)
    self.assertEqual((new / "runs/one/model.bin").read_bytes(), bytes(range(256)) * 4000)
    self.assertFalse((new / "runs/one/proxy.log").exists())

  def test_another_key_or_a_changed_file_does_not(self):
    other, _ = pair(self.d, "other")
    with self.assertRaises(SystemExit):
      unlock_results.unlock(self.out, other, self.d / "a")
    data = bytearray(self.out.read_bytes())
    data[len(data) // 2] ^= 1
    (self.d / "y.cms").write_bytes(data)
    with self.assertRaises(SystemExit):
      unlock_results.unlock(self.d / "y.cms", self.key, self.d / "b")
    self.assertFalse((self.d / "a").exists() or (self.d / "b").exists())

  def test_never_into_the_repository(self):
    with self.assertRaises(SystemExit):
      unlock_results.unlock(self.out, self.key, ROOT / "opened")

  def test_the_repository_holds_only_the_public_half(self):
    self.assertNotIn("PRIVATE", lock_results.CERT.read_text())
    lock_results.test()


if __name__ == "__main__":
  unittest.main()
