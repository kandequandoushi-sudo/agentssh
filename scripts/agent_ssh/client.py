"""Thin stdlib-only client for the local agentssh daemon.

The daemon is **never auto-started** here: it must be launched by the user
(double-click ``启动rsh.cmd`` or run ``rsh start``), who types the device IP /
password and picks the permission mode.  When no daemon is running, every call
fails with ``DAEMON_NOT_RUNNING`` and a hint telling the agent to ask the user
to launch it.
"""

from __future__ import annotations

import json
import socket
from typing import Any, Dict, Optional

from . import __version__, util

LAUNCH_HINT = (
    "请用户双击「启动rsh.cmd」（或在自己的终端运行 rsh start），"
    "输入设备 IP/密码并选择权限模式后再试。智能体不能自行拉起守护进程或创建会话。"
)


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
        response = json.loads(bytes(chunks).split(b"\n", 1)[0].decode("utf-8"))
        # Last line of defence: never leak raw ANSI escapes into JSON output.
        if isinstance(response, dict) and isinstance(response.get("output"), str):
            response["output"] = util.strip_ansi(response["output"])
        return response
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


def require_daemon() -> Dict[str, Any]:
    """Return the live daemon state, or raise DAEMON_NOT_RUNNING.

    No spawning, no restarting: starting the daemon is the user's job.
    """
    state = _state()
    if state is not None:
        response = _ping(state, timeout=2.0)
        if response is not None:
            if response.get("version") == __version__:
                return state
            raise RshError(
                "守护进程版本（%s）与当前 rsh（%s）不一致" % (response.get("version"), __version__),
                "DAEMON_VERSION_MISMATCH",
                "请用户关闭启动器窗口后重新双击「启动rsh.cmd」。",
            )
    raise RshError("rsh 守护进程未运行（需要用户先拉起）", "DAEMON_NOT_RUNNING", LAUNCH_HINT)


def call(op: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 30.0, retry: bool = True) -> Dict[str, Any]:
    body: Dict[str, Any] = dict(payload or {})
    body["op"] = op
    state = require_daemon()
    try:
        return _roundtrip(state, body, timeout=timeout)
    except (ConnectionError, OSError) as exc:
        # The daemon died or the launcher window was closed.  Do not respawn.
        raise RshError(
            "与守护进程通信失败（可能启动器窗口已关闭）：%s" % exc,
            "DAEMON_NOT_RUNNING",
            LAUNCH_HINT,
        )


def open_session(**payload: Any) -> Dict[str, Any]:
    return call("open", payload=payload)


def exec_command(**payload: Any) -> Dict[str, Any]:
    # Allow time for the user's dangerous-command approval dialog (<=180s).
    timeout = float(payload.get("timeout") or 120) + 210.0
    return call("exec", payload=payload, timeout=timeout)


def job(action: str, **payload: Any) -> Dict[str, Any]:
    body = dict(payload)
    body["action"] = action
    return call("job", payload=body, timeout=min(3700.0, float(body.get("timeout") or 60) + 30.0))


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


def put_file(
    session: str,
    local_path: str,
    remote_path: str,
    recursive: bool = False,
    mode: Optional[int] = None,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "session": session,
        "local_path": local_path,
        "remote_path": remote_path,
        "recursive": recursive,
    }
    if mode is not None:
        payload["mode"] = mode
    if cwd:
        payload["cwd"] = cwd
    return call("put", payload=payload, timeout=300)


def get_file(session: str, remote_path: str, local_path: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"session": session, "remote_path": remote_path, "local_path": local_path}
    if cwd:
        payload["cwd"] = cwd
    return call("get", payload=payload, timeout=300)


def daemon_running() -> bool:
    state = _state()
    return bool(state and _ping(state, timeout=1.0))