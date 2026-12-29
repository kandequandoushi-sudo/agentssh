"""Local daemon: owns the SSH session, enforces the policy, serves the CLI/MCP.

The daemon listens on ``127.0.0.1:<random port>`` (state in ``~/.rsh/daemon.json``,
0600) and speaks newline-delimited JSON.

**It is launched in the foreground by the user's launcher** (double-click
``启动rsh.cmd`` or ``rsh start``), which interactively collects the device IP /
password and the permission mode and creates the single session via :meth:`_open`.
Credentials live only in memory: nothing is written to a vault or ``sessions.json``.
Closing the launcher window stops the daemon and drops the SSH connection.

Agents may exec / list / put / get / unlock / close, but may **not** open new
sessions or change the mode over RPC — those are user actions in the launcher.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from typing import Any, Callable, Dict, List, Optional

from . import __version__, util
from .client import LAUNCH_HINT
from .policy import Decision, Policy
from .redact import redact_command
from .ssh_session import SessionDead, SessionError, ShellSession

MAX_REQUEST = 16 * 1024 * 1024


class RshError(Exception):
    def __init__(self, message: str, code: str = "ERROR", hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def _error(message: str, code: str, hint: str = "") -> Dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, "hint": hint}}


def _ok(**data: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"ok": True}
    payload.update(data)
    return payload


def _local_abs(payload: Dict[str, Any], value: str) -> str:
    """Resolve a local path against the CLI caller's cwd (not the daemon's)."""
    return util.local_path(value, payload.get("cwd") or None)


def _file_mode(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, int):
        mode = value
    else:
        text = str(value).strip().lower()
        if text.startswith("0o"):
            text = text[2:]
        try:
            mode = int(text, 8)
        except ValueError:
            raise RshError("--mode 需要八进制权限，例如 755 或 0644", "BAD_REQUEST")
    if mode < 0 or mode > 0o7777:
        raise RshError("--mode 超出范围（0..07777）", "BAD_REQUEST")
    return mode


def session_name_for(host: str, explicit: Optional[str] = None) -> str:
    if explicit:
        return util.sanitize_session_name(explicit)
    return util.sanitize_session_name(host or "default")


def _resolve_session(payload: Dict[str, Any], specs: Dict[str, Dict[str, Any]], sessions: Dict[str, ShellSession]) -> str:
    explicit = (payload.get("session") or "").strip()
    if explicit:
        return util.sanitize_session_name(explicit)
    names = list(specs.keys()) or list(sessions.keys())
    if len(names) == 1:
        return names[0]
    if not names:
        raise RshError("还没有任何会话", "SESSION_NOT_FOUND", LAUNCH_HINT)
    raise RshError(
        "存在多个会话，请用 --session 指定：%s" % ", ".join(names),
        "SESSION_AMBIGUOUS",
    )


class Daemon:
    """A user-launched, single-session daemon.  All state is in memory only."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.sessions: Dict[str, ShellSession] = {}
        # In-memory session specs (include the password for reconnects).  These
        # are NEVER persisted: closing the launcher window forgets everything.
        self.specs: Dict[str, Dict[str, Any]] = {}
        # Lightweight, lock-free-for-readers snapshot used by list/status so a
        # long-running exec never makes status calls time out.
        self.meta_lock = threading.Lock()
        self.meta: Dict[str, Dict[str, Any]] = {}
        self.started = time.time()
        self.stop_event = threading.Event()
        self.port = 0
        self.token = secrets.token_hex(24)
        # Optional live-audit callback supplied by the launcher: it receives one
        # human-readable line per agent request so the user can watch exactly
        # what the agent runs.  None when the daemon is hosted head-less.
        self.on_event: Optional[Callable[[str], None]] = None
        # Optional synchronous human-approval callback for dangerous commands.
        # Must be supplied by the launcher; when absent, dangerous commands are
        # refused (agents can never approve their own commands).
        self.on_approval: Optional[Callable[[str, str], bool]] = None
        # Optional structured audit sink (JSONL export in the launcher).
        self.on_audit: Optional[Callable[[Dict[str, Any]], None]] = None
        self.busy = False
        self.jobs: Dict[str, Any] = {}
        self.job_seq = 0

    @contextmanager
    def _busy_guard(self):
        self.busy = True
        try:
            yield
        finally:
            self.busy = False

    def _request_approval(self, command: str, reason: str) -> bool:
        """Ask the human in the launcher to approve one dangerous command."""
        callback = self.on_approval
        if callback is None:
            return False
        try:
            return bool(callback(command, reason))
        except Exception:
            return False

    # -- session lifecycle -------------------------------------------------
    def _set_meta(self, name: str, session: ShellSession) -> None:
        entry = self._session_info(session)
        entry["connected"] = True
        entry["created"] = self.specs.get(name, {}).get("created")
        with self.meta_lock:
            self.meta[name] = entry

    def _update_meta_cwd(self, name: str, cwd: Optional[str]) -> None:
        with self.meta_lock:
            entry = self.meta.get(name)
            if entry is None:
                return
            entry["cwd"] = cwd
            entry["connected"] = cwd is not None
            entry["last_used"] = time.time()

    def _drop_meta(self, name: str) -> None:
        with self.meta_lock:
            self.meta.pop(name, None)

    def _session_name(self, payload: Dict[str, Any]) -> str:
        with self.lock:
            return _resolve_session(payload, self.specs, self.sessions)

    def _open(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Create the session.  Called **only by the launcher** (in-process).

        The password is supplied by the user at launch and kept in memory; it
        is never read from or written to disk.
        """
        host = (payload.get("host") or "").strip()
        user = (payload.get("user") or "").strip()
        if not host or not user:
            raise RshError("open 需要 host 和 user", "BAD_REQUEST")
        mode = int(payload.get("mode") or 0)
        if mode not in (1, 2, 3, 4):
            raise RshError("mode 必须是 1/2/3/4", "BAD_REQUEST")
        port = int(payload.get("port") or 22)
        name = session_name_for(host, payload.get("session"))
        root = payload.get("root") or None
        identity = payload.get("identity") or None
        password = payload.get("password") or None
        sudo_password = payload.get("sudo_password") or None

        if not password and not identity:
            raise RshError(
                "缺少密码：请在启动器窗口中输入设备密码",
                "PASSWORD_REQUIRED",
                LAUNCH_HINT,
            )

        spec = {
            "session": name,
            "host": host,
            "port": port,
            "user": user,
            "mode": mode,
            "root": root,
            "identity": identity,
            "password": password,
            "sudo_password": sudo_password or password,
            "created": util.now_iso(),
        }

        with self.lock:
            self._close_session(name)
            session = ShellSession(
                name=name,
                host=host,
                user=user,
                password=password,
                port=port,
                mode=mode,
                root=root,
                identity=identity,
                sudo_password=sudo_password or password,
            )
            session.connect()
            try:
                session.open_shell()
                if mode == 2:
                    session.enter_root(root)
                else:
                    session.root = session.home
            except Exception:
                session.close()
                raise

            self.sessions[name] = session
            self.specs[name] = spec
            self._set_meta(name, session)
            info = self._session_info(session)
            info["fingerprint"] = session.fingerprint
            return info

    def _session_info(self, session: ShellSession) -> Dict[str, Any]:
        return {
            "session": session.name,
            "host": session.host,
            "port": session.port,
            "user": session.user,
            "mode": session.mode,
            "root": session.root,
            "cwd": session.cwd,
            "home": session.home,
            "created_at": session.created_at,
            "last_used": session.last_used,
        }

    def _close_session(self, name: str) -> bool:
        session = self.sessions.pop(name, None)
        self._drop_meta(name)
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        return session is not None

    def _ensure(self, name: str) -> ShellSession:
        session = self.sessions.get(name)
        if session is not None:
            return session
        spec = self.specs.get(name)
        if not spec:
            raise RshError(
                "会话 %r 不存在（可能已被 close，或启动器已退出）" % name,
                "SESSION_NOT_FOUND",
                LAUNCH_HINT,
            )
        password = spec.get("password")
        if not password and not spec.get("identity"):
            raise RshError(
                "会话 %r 已断开，且内存中没有密码，无法重连" % name,
                "PASSWORD_REQUIRED",
                LAUNCH_HINT,
            )
        session = ShellSession(
            name=name,
            host=spec["host"],
            user=spec["user"],
            password=password,
            port=int(spec.get("port") or 22),
            mode=int(spec.get("mode") or 4),
            root=spec.get("root"),
            identity=spec.get("identity"),
            sudo_password=spec.get("sudo_password") or password,
        )
        session.connect()
        try:
            session.open_shell()
            if session.mode == 2:
                session.enter_root(spec.get("root"))
            else:
                session.root = session.home
        except Exception:
            session.close()
            raise
        self.sessions[name] = session
        self._set_meta(name, session)
        return session

    # -- policy helpers ----------------------------------------------------
    def _policy(self, session: ShellSession) -> Policy:
        return Policy(session.mode, session.root, session.cwd, session.home)

    def _verify_mode2_paths(self, session: ShellSession, decision: Decision) -> Optional[str]:
        """Return a reason to deny, or None.  A cwd escape is repaired silently."""
        if session.mode != 2:
            return None
        real_root = session.root
        real_cwd = session.real_path(session.cwd)
        if not util.is_within(real_cwd, real_root):
            session.enter_root(real_root)
        if not decision.write_paths:
            return None
        resolved = session.resolve_paths(decision.write_paths)
        if resolved is None:
            return "远端没有可用的 readlink -f，无法校验符号链接；模式2 已拒绝写入"
        for path in resolved:
            if not util.is_within(path, real_root):
                return "路径 %s 解析后落在 %s 之外（符号链接逃逸），模式2已阻止" % (path, real_root)
        return None

    # -- operations --------------------------------------------------------
    def op_open(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise RshError(
            "会话只能由用户在启动器中创建，智能体不能自行 open",
            "USER_LAUNCH_REQUIRED",
            LAUNCH_HINT,
        )

    def op_exec(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        command = payload.get("command") or ""
        timeout = float(payload.get("timeout") or 120)
        try:
            max_output = int(payload.get("max_output") or 262144)
        except (TypeError, ValueError):
            max_output = 262144
        max_output = max(4096, min(max_output, 4 * 1024 * 1024))
        if not command.strip():
            raise RshError("command 不能为空", "BAD_REQUEST")

        with self.lock, self._busy_guard():
            session = self._ensure(name)
            policy = self._policy(session)
            # Client-supplied "force" is deliberately ignored: only a human
            # approval in the launcher can release a dangerous command.
            decision = policy.check(command, force=False)
            if decision.code == "DANGEROUS_COMMAND":
                if not self._request_approval(command, decision.message or "高危命令"):
                    return {
                        "ok": False,
                        "session": name,
                        "error": {
                            "code": "DANGEROUS_DENIED",
                            "message": "高危命令未获用户批准，已拒绝执行",
                            "hint": "请在启动器窗口手动批准，或让用户自己执行；智能体不能自行用 --force 绕过",
                        },
                        "mode": session.mode,
                        "cwd": session.cwd,
                    }
                decision = policy.check(command, force=True)
            if not decision.allowed:
                return {
                    "ok": False,
                    "session": name,
                    "error": {
                        "code": decision.code or "POLICY_DENIED",
                        "message": decision.message,
                        "hint": decision.hint,
                    },
                    "mode": session.mode,
                    "cwd": session.cwd,
                }

            try:
                problem = self._verify_mode2_paths(session, decision)
            except SessionDead:
                problem = None
            if problem:
                return {
                    "ok": False,
                    "session": name,
                    "error": {"code": "POLICY_DENIED", "message": problem, "hint": "模式2 只能操作 %s" % session.root},
                    "mode": session.mode,
                    "cwd": session.cwd,
                }

            if payload.get("background"):
                if decision.needs_sudo:
                    return {
                        "ok": False,
                        "session": name,
                        "error": {
                            "code": "SUDO_BACKGROUND_UNSUPPORTED",
                            "message": "后台任务无法自动输入 sudo 密码",
                            "hint": "需要 sudo 的命令请前台执行，或让用户先在模式3 下 unlock",
                        },
                        "mode": session.mode,
                        "cwd": session.cwd,
                    }
                self.job_seq += 1
                job_id = "job-%d" % self.job_seq
                job = session.start_background(job_id, command, session.cwd, max_output)
                self.jobs[job_id] = job
                if len(self.jobs) > 100:
                    old = [k for k, v in self.jobs.items() if v.info().get("done")][:len(self.jobs) - 100]
                    for key in old:
                        self.jobs.pop(key, None)
                return _ok(
                    job_id=job_id,
                    status="running",
                    session=name,
                    mode=session.mode,
                    cwd=session.cwd,
                    command=redact_command(command, max_chars=160),
                    hint="用 rsh job status/log/wait/kill %s 查询或控制" % job_id,
                )

            sudo_password = None
            abort_on_prompt = True
            if session.mode == 4 and decision.needs_sudo:
                # Only feed the stored password when this command actually starts
                # a sudo segment.  Nested prompts (ssh/docker/other tools) are
                # never answered with the SSH password.
                sudo_password = session.sudo_password
                abort_on_prompt = False
            elif session.mode == 3 and decision.needs_sudo:
                cached = session.sudo_unlocked_until > time.time()
                if not cached:
                    try:
                        cached = session.check_sudo_cached()
                    except SessionDead:
                        raise
                if not cached:
                    return {
                        "ok": False,
                        "session": name,
                        "needs_sudo": True,
                        "error": {
                            "code": "SUDO_PASSWORD_REQUIRED",
                            "message": "这条命令需要 sudo，但模式3 要求用户手动输入密码",
                            "hint": "请让用户在自己的终端执行：rsh unlock --session %s --ask-pass（15 分钟内有效）" % name,
                        },
                        "mode": session.mode,
                        "cwd": session.cwd,
                    }

            try:
                result = session.exec(
                    command,
                    timeout=timeout,
                    max_output=max_output,
                    sudo_password=sudo_password,
                    abort_on_sudo_prompt=abort_on_prompt,
                )
                self._update_meta_cwd(name, result.cwd)
            except SessionDead as exc:
                # Drop the dead session; the in-memory spec stays so the next
                # call reconnects with the password typed at launch.
                self.sessions.pop(name, None)
                self._update_meta_cwd(name, None)
                code = exc.code or "SESSION_DEAD"
                return {
                    "ok": False,
                    "session": name,
                    "exit_code": 1,
                    "output": util.strip_ansi(getattr(exc, "output", "") or ""),
                    "error": {
                        "code": code,
                        "message": str(exc),
                        "hint": "会话已断开，下一次调用会用启动时输入的密码自动重连（cwd 回到 %s；需保持启动器窗口打开）" % session.root,
                    },
                    "mode": session.mode,
                    "reconnected": False,
                }

            if result.sudo_wrong:
                return {
                    "ok": False,
                    "session": name,
                    "needs_sudo": True,
                    "output": util.strip_ansi(result.output),
                    "error": {
                        "code": "SUDO_AUTH_FAILED",
                        "message": "sudo 密码错误",
                        "hint": "请用户核对密码后关闭启动器窗口，重新双击「启动rsh.cmd」输入正确密码",
                    },
                    "mode": session.mode,
                    "cwd": result.cwd,
                }
            if result.needs_sudo:
                return {
                    "ok": False,
                    "session": name,
                    "needs_sudo": True,
                    "output": util.strip_ansi(result.output),
                    "error": {
                        "code": "SUDO_PASSWORD_REQUIRED",
                        "message": "命令在等待 sudo 密码，已中断",
                        "hint": "请让用户在自己的终端执行：rsh unlock --session %s --ask-pass" % name,
                    },
                    "mode": session.mode,
                    "cwd": result.cwd,
                }

            return _ok(
                session=name,
                mode=session.mode,
                exit_code=result.code,
                output=util.strip_ansi(result.output),
                cwd=result.cwd,
                duration_ms=result.duration_ms,
                truncated=result.truncated,
                timed_out=result.timed_out,
                complete=result.complete,
                root=session.root,
            )

    def op_job(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        action = str(payload.get("action") or "list")
        job_id = str(payload.get("job_id") or "")
        with self.lock:
            if action == "list":
                return _ok(jobs=[v.info() for v in self.jobs.values()])
            job = self.jobs.get(job_id)
            if job is None:
                raise RshError("找不到后台任务 %s" % job_id, "JOB_NOT_FOUND")
            if action == "status":
                return _ok(**job.info())
            if action == "log":
                return _ok(**job.read(payload.get("offset", 0), payload.get("limit", 262144)))
            if action == "wait":
                return _ok(**job.wait(payload.get("timeout", 60)))
            if action == "kill":
                info = job.kill()
                info.pop("error", None)
                return _ok(killed=True, **info)
            raise RshError("未知 job 操作 %r" % action, "BAD_REQUEST")

    def op_unlock(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        password = payload.get("password") or None
        with self.lock:
            session = self._ensure(name)
            if session.mode not in (3, 4):
                raise RshError("当前模式 %d 不需要 unlock（模式1/2 完全禁止 sudo）" % session.mode, "WRONG_MODE")
            if not password:
                # Mode 3's whole point: a human types the sudo password.  Never
                # fall back to a stored/in-memory secret here.
                raise RshError(
                    "unlock 需要用户亲自输入 sudo 密码",
                    "PASSWORD_REQUIRED",
                    "请用户在自己的终端执行：rsh unlock --session %s --ask-pass" % name,
                )
            ok, output = session.unlock_sudo(password)
            if session.mode == 4:
                session.sudo_password = password
            return {
                "ok": ok,
                "session": name,
                "mode": session.mode,
                "unlocked_until": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(session.sudo_unlocked_until))
                if session.sudo_unlocked_until
                else None,
                "output": output if not ok else "",
                "error": None
                if ok
                else {
                    "code": "SUDO_AUTH_FAILED",
                    "message": "sudo 密码不正确，或该用户没有 sudo 权限",
                    "hint": "确认密码后重试 rsh unlock --ask-pass",
                },
            }

    def op_set_mode(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise RshError(
            "权限模式由用户在启动器中选择，智能体不能自行切换",
            "USER_LAUNCH_REQUIRED",
            "如需更换模式，请用户关闭启动器窗口，重新双击「启动rsh.cmd」并选择新模式。",
        )

    def op_close(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        with self.lock:
            was_live = name in self.sessions
            existed = self._close_session(name)
            had_spec = name in self.specs
            self.specs.pop(name, None)
        closed = existed or had_spec
        if closed:
            message = "会话已关闭；如需再次使用，请用户重新双击「启动rsh.cmd」拉起"
        else:
            message = "没有找到该会话（可能已经关闭，或启动器未拉起）"
        return _ok(session=name, closed=closed, was_live=was_live, message=message)

    def op_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        # Read the snapshot instead of self.lock: a long-running exec must not
        # make status/list calls time out.
        with self.meta_lock:
            items = [dict(entry) for entry in self.meta.values()]
        return _ok(sessions=items, count=len(items))

    def op_put(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        local_path = _local_abs(payload, payload.get("local_path") or "")
        remote_path = payload.get("remote_path") or ""
        recursive = bool(payload.get("recursive"))
        mode = _file_mode(payload.get("mode"))
        if not local_path or not remote_path:
            raise RshError("put 需要 local_path 和 remote_path", "BAD_REQUEST")
        is_dir = os.path.isdir(local_path)
        if not is_dir and not os.path.isfile(local_path):
            raise RshError("本地路径不存在：%s" % local_path, "LOCAL_FILE_MISSING")
        if is_dir and not recursive:
            raise RshError(
                "本地路径是目录：%s（上传整个目录请加 --recursive）" % local_path,
                "LOCAL_PATH_IS_DIR",
                "rsh put <目录> <远端目录> --recursive --session ...",
            )
        with self.lock:
            session = self._ensure(name)
            remote_abs = util.normalize_remote(remote_path, session.cwd, session.home)
            if session.mode == 1:
                raise RshError(
                    "模式1 为只读模式，不能上传文件（put）",
                    "POLICY_DENIED",
                    "需要上传请让用户切换到模式2/3/4；模式1 只能读取和下载",
                )
            if session.mode == 2:
                if not util.is_within(remote_abs, session.root):
                    raise RshError(
                        "远端路径 %s 超出模式2 允许目录 %s" % (remote_abs, session.root),
                        "POLICY_DENIED",
                        "模式2 只能写入 %s 及其子目录" % session.root,
                    )
                resolved = session.resolve_paths([remote_abs])
                if resolved is None:
                    raise RshError(
                        "远端没有可用的 readlink -f，无法校验目标路径",
                        "PATH_CHECK_FAILED",
                        "模式2 需要远端支持 readlink -f 才能安全写入",
                    )
                for path in resolved:
                    if not util.is_within(path, session.root):
                        raise RshError(
                            "远端路径 %s 解析后落在 %s 之外（符号链接逃逸）" % (path, session.root),
                            "POLICY_DENIED",
                        )
            if is_dir:
                info = session.put_tree(local_path, remote_abs, mode=mode, no_symlinks=(session.mode == 2))
            else:
                info = session.put(local_path, remote_abs, mode=mode)
        return _ok(session=name, local_path=local_path, **info)

    def op_get(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        remote_path = payload.get("remote_path") or ""
        local_path = _local_abs(payload, payload.get("local_path") or "")
        if not local_path or not remote_path:
            raise RshError("get 需要 remote_path 和 local_path", "BAD_REQUEST")
        with self.lock:
            session = self._ensure(name)
            remote_abs = util.normalize_remote(remote_path, session.cwd, session.home)
            info = session.get(remote_abs, local_path)
        return _ok(session=name, **info)

    def op_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.meta_lock:
            sessions = list(self.meta.keys())
        return _ok(
            version=__version__,
            pid=os.getpid(),
            port=self.port,
            started=self.started,
            uptime_s=int(time.time() - self.started),
            sessions=sessions,
            launch="user",
            app_home=util.app_home(),
            python=sys.executable,
        )

    def op_shutdown(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.stop_event.set()
        return _ok(shutdown=True)

    # -- dispatch ----------------------------------------------------------
    def dispatch(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        op = payload.get("op") or ""
        handlers = {
            "ping": lambda p: _ok(pong=True, version=__version__, pid=os.getpid(), port=self.port),
            "open": self.op_open,
            "exec": self.op_exec,
            "job": self.op_job,
            "unlock": self.op_unlock,
            "set_mode": self.op_set_mode,
            "close": self.op_close,
            "list": self.op_list,
            "put": self.op_put,
            "get": self.op_get,
            "status": self.op_status,
            "shutdown": self.op_shutdown,
        }
        handler = handlers.get(op)
        if handler is None:
            raise RshError("未知操作 %r" % op, "UNKNOWN_OP")
        started = time.time()
        try:
            response = handler(payload)
        except Exception as exc:
            self._audit(op, payload, None, started, exc)
            raise
        self._audit(op, payload, response, started, None)
        return response

    # -- live audit (shown in the launcher window) -------------------------
    def _audit(self, op: str, payload: Dict[str, Any], response: Optional[Dict[str, Any]],
               started: float, exc: Optional[BaseException]) -> None:
        if self.on_event is None or op in ("ping", "list", "status"):
            return
        elapsed = time.time() - started
        stamp = time.strftime("%H:%M:%S")
        if op == "exec":
            summary = redact_command(payload.get("command") or "", max_chars=140)
            if payload.get("background"):
                summary = "[后台] " + summary
        elif op == "job":
            summary = "%s %s" % (payload.get("action") or "list", payload.get("job_id") or "")
        elif op == "put":
            summary = "%s -> %s%s" % (
                payload.get("local_path"), payload.get("remote_path"),
                " (递归)" if payload.get("recursive") else "")
        elif op == "get":
            summary = "%s -> %s" % (payload.get("remote_path"), payload.get("local_path"))
        elif op == "unlock":
            summary = ""
        elif op == "close":
            summary = str(payload.get("session") or "")
        else:
            summary = ""
        summary = redact_command(summary, max_chars=200)

        if exc is not None:
            state = "失败 %s" % (getattr(exc, "code", "") or exc.__class__.__name__)
        elif response is None:
            state = "失败"
        elif response.get("ok") is False:
            code = (response.get("error") or {}).get("code") or "错误"
            state = "拒绝/失败 %s" % code
        elif op == "exec":
            exit_code = response.get("exit_code")
            state = "退出码 %s" % exit_code
            if response.get("timed_out"):
                state += " · 超时"
            if response.get("truncated"):
                state += " · 已截断"
        else:
            state = "成功"

        line = "[%s] 智能体 %s · %s · %.2fs" % (stamp, op, state, elapsed)
        if summary:
            line += "\n           %s" % summary
        self._emit(line)
        sink = self.on_audit
        if sink is not None:
            try:
                sink({
                    "time": util.now_iso(),
                    "op": op,
                    "state": state,
                    "duration_ms": int(elapsed * 1000),
                    "summary": summary,
                    "session": payload.get("session") or "",
                })
            except Exception:
                pass

    def _emit(self, text: str) -> None:
        callback = self.on_event
        if callback is None:
            return
        try:
            callback(text)
        except Exception:
            pass


    # -- server ------------------------------------------------------------
    def serve(self) -> None:
        util.ensure_dir(util.app_home(), private=True)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        sock.listen(16)
        sock.settimeout(0.15)

        util.write_json(
            util.state_path(),
            {
                "port": self.port,
                "token": self.token,
                "pid": os.getpid(),
                "version": __version__,
                "python": sys.executable,
                "started": util.now_iso(),
            },
            private=True,
        )
        self._log("daemon %s listening on 127.0.0.1:%d pid=%d (user-launched)" % (__version__, self.port, os.getpid()))

        try:
            while not self.stop_event.is_set():
                try:
                    conn, _addr = sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()
        finally:
            try:
                sock.close()
            except OSError:
                pass
            with self.lock:
                for name in list(self.sessions):
                    self._close_session(name)
                self.specs.clear()
            state = util.read_json(util.state_path(), {}) or {}
            if state.get("pid") == os.getpid():
                try:
                    os.unlink(util.state_path())
                except OSError:
                    pass
            self._log("daemon stopped")

    def _handle_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(30)
            raw = bytearray()
            too_large = False
            while True:
                if len(raw) >= MAX_REQUEST:
                    too_large = True
                    break
                chunk = conn.recv(65536)
                if not chunk:
                    break
                raw += chunk
                if b"\n" in chunk:
                    break
            if too_large or (b"\n" not in raw and len(raw) >= MAX_REQUEST):
                response = _error("请求超过 %d 字节上限" % MAX_REQUEST, "REQUEST_TOO_LARGE")
                conn.sendall((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
                return
            line = bytes(raw).split(b"\n", 1)[0]
            if not line.strip():
                return
            payload = json.loads(line.decode("utf-8"))
            token = payload.pop("_token", "")
            if not isinstance(token, str) or not hmac.compare_digest(token, self.token):
                response = _error("daemon token 不匹配", "UNAUTHORIZED")
            else:
                try:
                    response = self.dispatch(payload)
                except RshError as exc:
                    response = _error(exc.message, exc.code, exc.hint)
                except SessionError as exc:
                    response = _error(str(exc), exc.code, exc.hint)
                except Exception as exc:  # pragma: no cover - defensive
                    self._log("dispatch error: %s\n%s" % (exc, traceback.format_exc()))
                    response = _error("内部错误：%s" % exc, "INTERNAL_ERROR")
            conn.sendall((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception as exc:  # pragma: no cover - defensive
            self._log("connection error: %s" % exc)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _log(message: str) -> None:
        try:
            util.rotate_log()
            with open(util.log_path(), "a", encoding="utf-8") as fh:
                fh.write("[%s] %s\n" % (util.now_iso(), message))
        except OSError:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    """Bare ``python -m agent_ssh.daemon`` is intentionally disabled.

    A daemon without a user-created session is useless (open is rejected), so
    point the caller at the launcher instead of serving an empty daemon.
    """
    util.reconfigure_stdio()
    sys.stderr.write(
        "rsh 守护进程必须由用户拉起：请双击「启动rsh.cmd」或运行 rsh start，\n"
        "在窗口中输入设备 IP/密码并选择权限模式。\n"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())