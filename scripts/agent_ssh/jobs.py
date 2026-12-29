"""Background jobs running on a separate SSH channel (no persistent pty lock)."""

from __future__ import annotations

import datetime
import shlex
import threading
import time
from typing import Any, Dict, Optional

from .redact import redact_command


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


class BackgroundJob:
    """Collects output from a detached paramiko exec channel."""

    def __init__(self, job_id: str, command: str, cwd: str, max_output: int = 4 * 1024 * 1024) -> None:
        self.job_id = job_id
        self.command = command
        self.cwd = cwd
        self.max_output = min(max(4096, int(max_output)), 4 * 1024 * 1024)
        self.created_at = time.time()
        self.finished_at: Optional[float] = None
        self.exit_code: Optional[int] = None
        self.killed = False
        self.truncated = False
        self.error: Optional[str] = None
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._chan: Any = None

    def start(self, client: Any) -> None:
        transport = client.get_transport()
        if transport is None:
            raise RuntimeError("SSH transport 不可用")
        chan = transport.open_session()
        chan.settimeout(0.5)
        chan.set_combine_stderr(True)
        script = "cd -- %s && { %s\n}" % (shlex.quote(self.cwd or "~"), self.command)
        chan.exec_command(script)
        self._chan = chan
        worker = threading.Thread(target=self._collect, daemon=True)
        worker.start()

    def _collect(self) -> None:
        chan = self._chan
        try:
            while True:
                got = False
                while chan.recv_ready():
                    chunk = chan.recv(65536)
                    if not chunk:
                        break
                    got = True
                    with self._lock:
                        room = self.max_output - len(self._buf)
                        if room > 0:
                            self._buf.extend(chunk[:room])
                        if len(chunk) > room or (room == 0 and chunk):
                            self.truncated = True
                if chan.exit_status_ready() and not chan.recv_ready():
                    break
                if not got:
                    time.sleep(0.05)
            if not self.killed:
                self.exit_code = chan.recv_exit_status()
        except Exception as exc:
            self.error = str(exc)
            if self.exit_code is None:
                self.exit_code = -1
        finally:
            self.finished_at = time.time()
            try:
                chan.close()
            except Exception:
                pass
            self._done.set()

    @property
    def status(self) -> str:
        if not self._done.is_set():
            return "running"
        if self.killed:
            return "killed"
        if self.error:
            return "failed"
        return "exited" if self.exit_code == 0 else "finished"

    def info(self) -> Dict[str, Any]:
        with self._lock:
            size = len(self._buf)
        return {
            "job_id": self.job_id,
            "status": self.status,
            "exit_code": self.exit_code,
            "output_bytes": size,
            "truncated": self.truncated,
            "created_at": _iso(self.created_at),
            "finished_at": _iso(self.finished_at),
            "command": redact_command(self.command, max_chars=160),
            "cwd": self.cwd,
            "error": self.error,
            "done": self._done.is_set(),
        }

    def read(self, offset: int = 0, limit: int = 262144) -> Dict[str, Any]:
        offset = max(0, int(offset or 0))
        limit = max(1024, min(int(limit or 262144), 4 * 1024 * 1024))
        with self._lock:
            total = len(self._buf)
            chunk = bytes(self._buf[offset:offset + limit])
        return {
            "job_id": self.job_id,
            "output": chunk.decode("utf-8", "replace"),
            "offset": offset,
            "next_offset": offset + len(chunk),
            "total": total,
            "done": self._done.is_set(),
            "truncated": self.truncated,
        }

    def wait(self, timeout: float = 60.0) -> Dict[str, Any]:
        self._done.wait(timeout=max(0.0, min(float(timeout or 60), 3600)))
        return self.info()

    def kill(self) -> Dict[str, Any]:
        self.killed = True
        if self._chan is not None:
            try:
                self._chan.close()
            except Exception:
                pass
        self._done.wait(timeout=3)
        return self.info()
