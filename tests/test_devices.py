"""Unit tests for the saved-device book and the launcher's audit hook."""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

_TMP = tempfile.mkdtemp(prefix="rsh-devices-test-")
os.environ["RSH_HOME"] = _TMP

from agent_ssh import devices, util  # noqa: E402
from agent_ssh.daemon import Daemon  # noqa: E402
from agent_ssh.form import parse_form  # noqa: E402

TEST_PASSWORD = "test-only-password-7f3a"
TEST_HOST = "test-device.invalid"
TEST_USER = "tester"


class DevicesTest(unittest.TestCase):
    def setUp(self):
        devices.save([])

    def test_empty(self):
        self.assertEqual(devices.load(), [])

    def test_upsert_and_secret_roundtrip(self):
        entry = {
            "name": "测试设备",
            "host": TEST_HOST,
            "port": 22,
            "user": TEST_USER,
            "mode": 4,
            "root": None,
            "secret": util.seal_secret(TEST_PASSWORD),
        }
        devices.upsert(entry)
        entries = devices.load()
        self.assertEqual(len(entries), 1)
        self.assertEqual(devices.password_of(entries[0]), TEST_PASSWORD)
        self.assertIn("%s@%s" % (TEST_USER, TEST_HOST), devices.describe(entries[0]))
        # the plaintext password must not appear in the file
        with open(devices.devices_path(), "r", encoding="utf-8") as fh:
            raw = fh.read()
        self.assertNotIn(TEST_PASSWORD, raw)

    def test_upsert_replaces_same_device(self):
        for mode in (1, 2, 4):
            devices.upsert({
                "host": "10.0.0.5", "port": 22, "user": "pi", "mode": mode,
                "secret": util.seal_secret("pw"),
            })
        entries = devices.load()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["mode"], 4)

    def test_remove_and_clear(self):
        for host in ("a", "b"):
            devices.upsert({"host": host, "port": 22, "user": "u", "mode": 1,
                            "secret": util.seal_secret("pw")})
        removed = devices.remove_at(0)
        self.assertEqual(removed["host"], "a")
        self.assertEqual(len(devices.load()), 1)
        self.assertIsNone(devices.remove_at(9))
        self.assertEqual(devices.remove_all(), 1)
        self.assertEqual(devices.load(), [])


class AuditTest(unittest.TestCase):
    def test_exec_event_reports_command_and_exit(self):
        lines = []
        daemon = Daemon()
        daemon.on_event = lines.append

        def fake_exec(payload):
            return {"ok": True, "exit_code": 0, "output": "hi\n", "truncated": 0, "timed_out": False}

        daemon.op_exec = fake_exec
        daemon.dispatch({"op": "exec", "command": "uname -a\nwhoami"})
        self.assertEqual(len(lines), 1)
        self.assertIn("exec", lines[0])
        self.assertIn("退出码 0", lines[0])
        self.assertIn("uname -a whoami", lines[0])  # newlines collapsed

    def test_denied_event(self):
        lines = []
        daemon = Daemon()
        daemon.on_event = lines.append
        daemon.op_exec = lambda p: {"ok": False, "error": {"code": "POLICY_DENIED"}}
        daemon.dispatch({"op": "exec", "command": "rm -rf /"})
        self.assertIn("POLICY_DENIED", lines[0])

    def test_put_event_uses_path_keys(self):
        lines = []
        daemon = Daemon()
        daemon.on_event = lines.append
        daemon.op_put = lambda p: {"ok": True}
        daemon.dispatch({"op": "put", "local_path": r"C:\tmp\a.txt",
                         "remote_path": "/tmp/a.txt", "recursive": True})
        self.assertIn(r"C:\tmp\a.txt -> /tmp/a.txt", lines[0])
        self.assertIn("递归", lines[0])

    def test_quiet_ops(self):
        lines = []
        daemon = Daemon()
        daemon.on_event = lines.append
        daemon.dispatch({"op": "ping"})
        self.assertEqual(lines, [])


class FormTest(unittest.TestCase):
    def test_defaults(self):
        spec = parse_form({"host": " 1.2.3.4 ", "port": "2222", "user": "pi",
                           "password": "pw", "mode": 4, "root": "/x"})
        self.assertEqual(spec["host"], "1.2.3.4")
        self.assertEqual(spec["port"], 2222)
        self.assertIsNone(spec["root"])  # root only matters in mode 2

    def test_mode2_keeps_root(self):
        spec = parse_form({"host": "h", "port": "22", "user": "u",
                           "password": "p", "mode": 2, "root": "/srv"})
        self.assertEqual(spec["root"], "/srv")

    def test_errors(self):
        base = {"host": "h", "port": "22", "user": "u", "password": "p", "mode": 4}
        for patch, word in (
            ({"host": " "}, "IP"),
            ({"user": ""}, "用户名"),
            ({"port": "abc"}, "端口"),
            ({"port": "70000"}, "端口"),
            ({"password": ""}, "密码"),
            ({"mode": 9}, "模式"),
        ):
            values = dict(base)
            values.update(patch)
            with self.assertRaises(ValueError) as ctx:
                parse_form(values)
            self.assertIn(word, str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
