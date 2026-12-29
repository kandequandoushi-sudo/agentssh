"""Offline tests for audit redaction, human approval and MCP cleanup."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from agent_ssh import daemon, mcp, redact


class RedactionTests(unittest.TestCase):
    def test_masks_common_secrets(self):
        cases = [
            ('curl -H "Authorization: Bearer sk-abcdefghijklmnop1234" https://x',
             "Authorization: ***"),
            ("mysql -uroot -pMySecret123 -e 'select 1'", "-p***"),
            ("mysql -uroot -p MySecret123", "-p ***"),
            ("export TOKEN=ghp_1234567890abcdefghijklmnop", "TOKEN=***"),
            ("curl --password=hunter2 https://x", "--password=***"),
            ("git clone https://alice:supersecret@github.com/a/b.git", "alice:***@"),
            ('APP_SECRET="a b c" python app.py', "APP_SECRET=***"),
        ]
        for command, expected in cases:
            masked = redact.redact_command(command)
            self.assertIn(expected, masked, command)
            self.assertNotIn("MySecret123", masked)
            self.assertNotIn("hunter2", masked)
            self.assertNotIn("supersecret", masked)

    def test_does_not_mask_harmless_arguments(self):
        self.assertEqual(redact.redact_command("PATH=/usr/bin ./deploy.sh"),
                         "PATH=/usr/bin ./deploy.sh")
        self.assertEqual(redact.redact_command("ls -la /home/pi && cp -pr a b"),
                         "ls -la /home/pi && cp -pr a b")
        self.assertEqual(redact.redact_command("  echo   hi  ", max_chars=20), "echo hi")


class _FakeSession:
    mode = 3
    cwd = "/home/u"
    root = "/home/u"
    home = "/home/u"

    def __init__(self):
        self.commands = []

    def exec(self, command, **kwargs):
        self.commands.append((command, kwargs))
        return SimpleNamespace(
            code=0, output="ok\n", cwd=self.cwd, duration_ms=5,
            truncated=0, timed_out=False, sudo_wrong=False,
            needs_sudo=False, complete=True,
        )


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.daemon = daemon.Daemon()
        self.session = _FakeSession()
        self.daemon.sessions["s"] = self.session
        self.daemon.specs["s"] = {"session": "s", "mode": 3, "host": "h"}
        self.events = []
        self.daemon.on_event = self.events.append
        self.daemon.on_audit = self.events.append

    def test_dangerous_command_requires_human_approval(self):
        cmd = "rm -rf /"
        # Client-supplied force must never bypass approval.
        resp = self.daemon.op_exec({"session": "s", "command": cmd, "force": True})
        self.assertFalse(resp["ok"])
        self.assertEqual(resp["error"]["code"], "DANGEROUS_DENIED")
        self.assertEqual(self.session.commands, [])

        self.daemon.on_approval = lambda c, r: False
        resp = self.daemon.op_exec({"session": "s", "command": cmd})
        self.assertEqual(resp["error"]["code"], "DANGEROUS_DENIED")
        self.assertEqual(self.session.commands, [])

        approved = []
        self.daemon.on_approval = lambda c, r: (approved.append(c) or True)
        resp = self.daemon.op_exec({"session": "s", "command": cmd})
        self.assertTrue(resp["ok"])
        self.assertEqual(approved, [cmd])
        self.assertEqual(len(self.session.commands), 1)

    def test_audit_masks_secrets(self):
        cmd = 'curl -H "Authorization: Bearer sk-abcdefghijklmnop1234" https://x'
        self.daemon.on_approval = lambda c, r: True
        self.daemon.dispatch({"op": "exec", "session": "s", "command": cmd})
        text = "\n".join(str(e) for e in self.events)
        self.assertNotIn("sk-abcdefghijklmnop1234", text)
        self.assertIn("Authorization: ***", text)


class _FakeChannel:
    def __init__(self, chunks, exit_status=0):
        self._chunks = list(chunks)
        self.exit_status = exit_status
        self.script = ""
        self.closed = False

    def settimeout(self, _t):
        pass

    def set_combine_stderr(self, _v):
        pass

    def exec_command(self, script):
        self.script = script

    def recv_ready(self):
        return bool(self._chunks)

    def recv(self, _n):
        return self._chunks.pop(0)

    def exit_status_ready(self):
        return not self._chunks

    def recv_exit_status(self):
        return self.exit_status

    def close(self):
        self.closed = True
        self._chunks.clear()


class BackgroundJobTests(unittest.TestCase):
    def test_output_collection_and_pagination(self):
        from agent_ssh.jobs import BackgroundJob

        job = BackgroundJob("job-1", "echo hello world", "/home/u")
        chan = _FakeChannel([b"hello ", b"world\n"])
        fake_client = SimpleNamespace(
            get_transport=lambda: SimpleNamespace(open_session=lambda: chan))
        job.start(fake_client)
        self.assertTrue(job.wait(3)["done"])
        info = job.info()
        self.assertEqual(info["status"], "exited")
        self.assertEqual(info["exit_code"], 0)
        self.assertEqual(chan.script, "cd -- /home/u && { echo hello world\n}")
        log = job.read(0, 1024)
        self.assertEqual(log["output"], "hello world\n")
        self.assertEqual(job.read(6, 1024)["output"], "world\n")

    def test_truncation_cap(self):
        from agent_ssh.jobs import BackgroundJob

        job = BackgroundJob("job-2", "echo big", "/home/u", max_output=4096)
        chan = _FakeChannel([b"x" * 5000])
        job.start(SimpleNamespace(
            get_transport=lambda: SimpleNamespace(open_session=lambda: chan)))
        job.wait(3)
        self.assertTrue(job.truncated)
        self.assertEqual(len(job.read(0, 8192)["output"]), 4096)


class McpSurfaceTests(unittest.TestCase):
    def test_retired_tools_removed_and_job_added(self):
        names = {t["name"] for t in mcp.TOOLS}
        self.assertNotIn("ssh_open", names)
        self.assertNotIn("ssh_unlock", names)
        self.assertIn("ssh_job", names)
        exec_tool = next(t for t in mcp.TOOLS if t["name"] == "ssh_exec")
        props = exec_tool["inputSchema"]["properties"]
        self.assertNotIn("force", props)
        self.assertIn("background", props)
        upload_tool = next(t for t in mcp.TOOLS if t["name"] == "ssh_upload")
        self.assertIn("recursive", upload_tool["inputSchema"]["properties"])


if __name__ == "__main__":
    unittest.main()
