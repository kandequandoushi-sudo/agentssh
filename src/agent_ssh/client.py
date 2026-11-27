# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Thin stdlib-only client for the local agentssh daemon (auto-start included)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from typing import Any, Dict, Optional

from . import __version__, util


class RshError(Exception):
    def __init__(self, message: str, code: str = "ERROR", hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self) -> Dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


def _state() -> Optional[Dict[str, Any]]:
    data = util.read_json(util.state_path(), None)
    if isinstance(data, dict) and data.get("port") and data.get("token"):
        return data
    return None


def _roundtrip(state: Dict[str, Any], payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    port = int(state["port"])
    payload = dict(payload)
    payload["_token"] = state.get("token", "")
    body = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    sock = socket.create_connection(("127.0.0.1", port), timeout=min(5.0, timeout))
    try:
        sock.settimeout(timeout)
        sock.sendall(body)
        chunks = bytearray()
        while b"\n" not in chunks:
            block = sock.recv(65536)
            if not block:
                break
            chunks += block
        if not chunks:
            raise ConnectionError("daemon 没有返回数据")
        return json.loads(bytes(chunks).split(b"\n", 1)[0].decode("utf-8"))
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _ping(state: Dict[str, Any], timeout: float = 2.0) -> Optional[Dict[str, Any]]:
    try:
        response = _roundtrip(state, {"op": "ping"}, timeout)
    except (OSError, ValueError, ConnectionError):
        return None
    return response if response.get("ok") else None


def _tail_log(lines: int = 15) -> str:
    try:
        with open(util.log_path(), "r", encoding="utf-8", errors="replace") as fh:
            content = fh.readlines()
        return "".join(content[-lines:]).strip()
    except OSError:
        return ""


def _spawn() -> None:
    try:
        import paramiko  # noqa: F401
    except Exception:
        raise RshError(
            "当前 Python 缺少 paramiko，无法启动 SSH 守护进程",
            "DEPENDENCY_MISSING",
            "运行安装脚本 install.ps1，或执行 pip install paramiko（离线 wheels 在 dist/wheels）",
        )

    package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ.copy()
    env["PYTHONPATH"] = package_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONUTF8"] = "1"
    util.ensure_dir(util.app_home(), private=True)
    log = open(util.log_path(), "ab")
    kwargs: Dict[str, Any] = dict(
        cwd=util.app_home(),
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
        env=env,
        close_fds=True,
    )
    if os.name == "nt":
        DETACHED_PROCESS = 0x00000008
        CREATE_NO_WINDOW = 0x08000000
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([sys.executable, "-m", "agent_ssh.daemon"], **kwargs)
    finally:
        log.close()


def ensure_daemon(timeout: float = 20.0) -> Dict[str, Any]:
    state = _state()
    if state is not None:
        response = _ping(state, timeout=2.0)
        if response is not None:
            if response.get("version") == __version__:
                return state
            # Version mismatch: ask the old daemon to leave, then start a new one.
            try:
                _roundtrip(state, {"op": "shutdown"}, timeout=2.0)
            except Exception:
                pass
            for _ in range(20):
                if _ping(state, timeout=0.5) is None:
                    break
                time.sleep(0.1)

    _spawn()
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = _state()
        if state is not None:
            response = _ping(state, timeout=1.0)
            if response is not None and response.get("version") == __version__:
                return state
        time.sleep(0.1)
    detail = _tail_log()
    raise RshError(
        "SSH 守护进程启动失败" + ("：\n" + detail if detail else ""),
        "DAEMON_START_FAILED",
        "查看日志 %s；确认当前 Python 能 import paramiko" % util.log_path(),
    )


def call(op: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 30.0, retry: bool = True) -> Dict[str, Any]:
    body: Dict[str, Any] = dict(payload or {})
    body["op"] = op
    state = ensure_daemon()
    try:
        response = _roundtrip(state, body, timeout=timeout)
    except (ConnectionError, OSError) as exc:
        if not retry:
            raise RshError("与守护进程通信失败：%s" % exc, "DAEMON_CONNECTION_FAILED")
        # The daemon died (or was restarted); bring it back and try once more.
        try:
            os.unlink(util.state_path())
        except OSError:
            pass
        state = ensure_daemon()
        try:
            response = _roundtrip(state, body, timeout=timeout)
        except (ConnectionError, OSError) as exc2:
            raise RshError("与守护进程通信失败：%s" % exc2, "DAEMON_CONNECTION_FAILED")
    return response


def open_session(**payload: Any) -> Dict[str, Any]:
    return call("open", payload=payload)


def exec_command(**payload: Any) -> Dict[str, Any]:
    timeout = float(payload.get("timeout") or 30) + 30.0
    return call("exec", payload=payload, timeout=timeout)


def list_sessions() -> Dict[str, Any]:
    return call("list")


def close_session(session: str) -> Dict[str, Any]:
    return call("close", payload={"session": session})


def set_mode(session: str, mode: int, root: Optional[str] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"session": session, "mode": mode}
    if root is not None:
        payload["root"] = root
    return call("set_mode", payload=payload)


def unlock(session: str, password: Optional[str] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"session": session}
    if password is not None:
        payload["password"] = password
    return call("unlock", payload=payload, timeout=60)


def daemon_status() -> Dict[str, Any]:
    return call("status")


def shutdown_daemon() -> Dict[str, Any]:
    return call("shutdown", timeout=10)


def put_file(session: str, local_path: str, remote_path: str) -> Dict[str, Any]:
    return call("put", payload={"session": session, "local_path": local_path, "remote_path": remote_path}, timeout=300)


def get_file(session: str, remote_path: str, local_path: str) -> Dict[str, Any]:
    return call("get", payload={"session": session, "remote_path": remote_path, "local_path": local_path}, timeout=300)


def daemon_running() -> bool:
    state = _state()
    return bool(state and _ping(state, timeout=1.0))
