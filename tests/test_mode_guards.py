"""Regression tests for daemon-level guards (mode 1 put, mode 2 paths, list)."""

import os
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

_TMP = tempfile.mkdtemp(prefix="rsh-guards-test-")
os.environ.setdefault("RSH_HOME", _TMP)

from agent_ssh.daemon import Daemon, RshError  # noqa: E402


class FakeSession:
    def __init__(self, mode, resolved=None):
        self.name = "fake"
        self.host = "test-device.invalid"
        self.port = 22
        self.user = "tester"
        self.mode = mode
        self.root = "/home/u/proj"
        self.cwd = "/home/u/proj"
        self.home = "/home/u"
        self.created_at = time.time()
        self.last_used = self.created_at
        self.resolve_result = resolved
        self.puts = []

    def resolve_paths(self, paths):
        return self.resolve_result

    def put(self, local_path, remote_path, mode=None):
        self.puts.append((local_path, remote_path, mode))
        return {"remote_path": remote_path, "bytes": os.path.getsize(local_path)}

    def put_tree(self, local_path, remote_dir, mode=None):
        self.puts.append((local_path, remote_dir, mode))
        return {"remote_path": remote_dir, "recursive": True, "count": 0, "bytes": 0, "files": []}

    def close(self):
        pass


class PutGuardTests(unittest.TestCase):
    def setUp(self):
        fd, self.local = tempfile.mkstemp(prefix="rsh-put-")
        os.write(fd, b"x")
        os.close(fd)

    def tearDown(self):
        try:
            os.unlink(self.local)
        except OSError:
            pass

    def _daemon(self, session):
        daemon = Daemon()
        daemon.sessions[session.name] = session
        daemon.specs[session.name] = {
            "session": session.name,
            "host": session.host,
            "port": session.port,
            "user": session.user,
            "mode": session.mode,
            "root": session.root,
            "created": "test",
        }
        daemon._set_meta(session.name, session)
        return daemon

    def _put(self, daemon, remote):
        return daemon.op_put({"session": "fake", "local_path": self.local, "remote_path": remote})

    def test_mode1_cannot_upload(self):
        session = FakeSession(1, resolved=[])
        daemon = self._daemon(session)
        with self.assertRaises(RshError) as ctx:
            self._put(daemon, "/home/u/.ssh/authorized_keys")
        self.assertEqual(ctx.exception.code, "POLICY_DENIED")
        self.assertEqual(session.puts, [])

    def test_mode2_rejects_outside_root(self):
        session = FakeSession(2, resolved=[])
        daemon = self._daemon(session)
        with self.assertRaises(RshError) as ctx:
            self._put(daemon, "/etc/pwned")
        self.assertEqual(ctx.exception.code, "POLICY_DENIED")
        self.assertEqual(session.puts, [])

    def test_mode2_rejects_symlink_escape(self):
        session = FakeSession(2, resolved=["/etc/pwned"])
        daemon = self._daemon(session)
        with self.assertRaises(RshError) as ctx:
            self._put(daemon, "/home/u/proj/link")
        self.assertEqual(ctx.exception.code, "POLICY_DENIED")
        self.assertEqual(session.puts, [])

    def test_mode2_fails_closed_without_readlink(self):
        session = FakeSession(2, resolved=None)
        daemon = self._daemon(session)
        with self.assertRaises(RshError) as ctx:
            self._put(daemon, "/home/u/proj/a.txt")
        self.assertEqual(ctx.exception.code, "PATH_CHECK_FAILED")
        self.assertEqual(session.puts, [])

    def test_mode2_allows_inside_root(self):
        session = FakeSession(2, resolved=["/home/u/proj/a.txt"])
        daemon = self._daemon(session)
        response = self._put(daemon, "/home/u/proj/a.txt")
        self.assertTrue(response["ok"])
        self.assertEqual(len(session.puts), 1)

    def test_mode3_and_4_can_upload(self):
        for mode in (3, 4):
            session = FakeSession(mode)
            daemon = self._daemon(session)
            response = self._put(daemon, "/etc/pwned")
            self.assertTrue(response["ok"])
            self.assertEqual(len(session.puts), 1)


class ListDoesNotBlockTests(unittest.TestCase):
    def test_list_reads_snapshot_while_exec_holds_lock(self):
        session = FakeSession(2, resolved=[])
        daemon = Daemon()
        daemon.sessions[session.name] = session
        daemon.specs[session.name] = {"mode": 2, "root": session.root, "created": "test"}
        daemon._set_meta(session.name, session)

        holding = threading.Event()
        release = threading.Event()

        def long_exec():
            with daemon.lock:
                holding.set()
                release.wait(timeout=2)

        worker = threading.Thread(target=long_exec)
        worker.start()
        self.assertTrue(holding.wait(timeout=1))
        try:
            started = time.time()
            response = daemon.op_list({})
            elapsed = time.time() - started
        finally:
            release.set()
            worker.join(timeout=2)
        self.assertLess(elapsed, 0.3)
        self.assertEqual(response["count"], 1)
        self.assertTrue(response["sessions"][0]["connected"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
