# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local daemon: owns the SSH sessions, enforces the policy, serves the CLI/MCP.

The daemon listens on ``127.0.0.1:<random port>`` (state in ``~/.rsh/daemon.json``,
0600) and speaks newline-delimited JSON.  It is started on demand by the CLI and
keeps interactive shells alive between agent calls.
"""

from __future__ import annotations

import hmac
import json
import os
import posixpath
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
from typing import Any, Dict, List, Optional

from . import __version__, util
from .policy import Decision, Policy, format_denied
from .ssh_session import ConnectError, ExecResult, SessionDead, SessionError, ShellSession
from .vault import Vault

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
        raise RshError("还没有任何会话", "SESSION_NOT_FOUND", "先执行 rsh open --host ... --user ... --mode N")
    raise RshError(
        "存在多个会话，请用 --session 指定：%s" % ", ".join(names),
        "SESSION_AMBIGUOUS",
    )


class Daemon:
    def __init__(self) -> None:
        self.vault = Vault()
        self.lock = threading.RLock()
        self.sessions: Dict[str, ShellSession] = {}
        self.specs: Dict[str, Dict[str, Any]] = self._load_specs()
        self.started = time.time()
        self.stop_event = threading.Event()
        self.port = 0
        self.token = secrets.token_hex(24)

    # -- persistent session specs -----------------------------------------
    def _load_specs(self) -> Dict[str, Dict[str, Any]]:
        data = util.read_json(util.sessions_path(), {}) or {}
        specs = data.get("sessions") if isinstance(data, dict) else None
        return dict(specs) if isinstance(specs, dict) else {}

    def _save_specs(self) -> None:
        util.write_json(util.sessions_path(), {"sessions": self.specs}, private=True)

    # -- session lifecycle -------------------------------------------------
    def _session_name(self, payload: Dict[str, Any]) -> str:
        with self.lock:
            return _resolve_session(payload, self.specs, self.sessions)

    def _open(self, payload: Dict[str, Any]) -> Dict[str, Any]:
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
        remember = payload.get("remember", True)

        if not password:
            password = self.vault.get(host, user, port)
        if not password and not identity:
            raise RshError(
                "没有可用密码：请用 --ask-pass 输入一次，或 rsh vault set 保存",
                "PASSWORD_REQUIRED",
                "首次连接：rsh open --host %s --user %s --mode %d --ask-pass" % (host, user, mode),
            )

        spec = {
            "session": name,
            "host": host,
            "port": port,
            "user": user,
            "mode": mode,
            "root": root,
            "identity": identity,
            "created": util.now_iso(),
        }

        with self.lock:
            existing = self.sessions.get(name)
            if existing is not None:
                old = self.specs.get(name) or {}
                same = all(old.get(k) == spec.get(k) for k in ("host", "port", "user", "mode", "root", "identity"))
                if same:
                    existing.last_used = time.time()
                    return self._session_info(existing)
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
            self._save_specs()
            if password and remember:
                try:
                    self.vault.set(host, user, password, port)
                except Exception:
                    pass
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
                "会话 %r 不存在" % name,
                "SESSION_NOT_FOUND",
                "先执行 rsh open（或 rsh list 查看已有会话）",
            )
        password = self.vault.get(spec["host"], spec["user"], int(spec.get("port") or 22))
        if not password and not spec.get("identity"):
            raise RshError(
                "会话 %r 已断开，且没有保存的密码，无法自动重连" % name,
                "PASSWORD_REQUIRED",
                "重新执行 rsh open ... --ask-pass",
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
            sudo_password=password,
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
        for path in resolved:
            if not util.is_within(path, real_root):
                return "路径 %s 解析后落在 %s 之外（符号链接逃逸），模式2已阻止" % (path, real_root)
        return None

    # -- operations --------------------------------------------------------
    def op_open(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return _ok(**self._open(payload))

    def op_exec(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        command = payload.get("command") or ""
        timeout = float(payload.get("timeout") or 30)
        max_output = int(payload.get("max_output") or 262144)
        force = bool(payload.get("force"))
        if not command.strip():
            raise RshError("command 不能为空", "BAD_REQUEST")

        with self.lock:
            session = self._ensure(name)
            policy = self._policy(session)
            decision = policy.check(command, force=force)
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

            sudo_password = None
            abort_on_prompt = True
            if session.mode == 4:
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
                            "hint": "请让用户在自己的终端执行：rsh unlock --session %s（15 分钟内有效）" % name,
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
            except SessionDead as exc:
                # Drop the dead session; the spec stays so the next call reconnects.
                self.sessions.pop(name, None)
                return {
                    "ok": False,
                    "session": name,
                    "error": {
                        "code": "SESSION_DEAD",
                        "message": str(exc),
                        "hint": "会话已断开，下一次调用会自动重连（cwd 会回到 %s）" % session.root,
                    },
                    "mode": session.mode,
                    "reconnected": False,
                }

            if result.sudo_wrong:
                return {
                    "ok": False,
                    "session": name,
                    "needs_sudo": True,
                    "output": result.output,
                    "error": {
                        "code": "SUDO_AUTH_FAILED",
                        "message": "sudo 密码错误",
                        "hint": "更新保存的密码：rsh vault set --host %s --user %s --ask-pass" % (session.host, session.user),
                    },
                    "mode": session.mode,
                    "cwd": result.cwd,
                }
            if result.needs_sudo:
                return {
                    "ok": False,
                    "session": name,
                    "needs_sudo": True,
                    "output": result.output,
                    "error": {
                        "code": "SUDO_PASSWORD_REQUIRED",
                        "message": "命令在等待 sudo 密码，已中断",
                        "hint": "请让用户执行：rsh unlock --session %s" % name,
                    },
                    "mode": session.mode,
                    "cwd": result.cwd,
                }

            return _ok(
                session=name,
                mode=session.mode,
                exit_code=result.code,
                output=result.output,
                cwd=result.cwd,
                duration_ms=result.duration_ms,
                truncated=result.truncated,
                timed_out=result.timed_out,
                root=session.root,
            )

    def op_unlock(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        password = payload.get("password") or None
        with self.lock:
            session = self._ensure(name)
            if session.mode not in (3, 4):
                raise RshError("当前模式 %d 不需要 unlock（模式1/2 完全禁止 sudo）" % session.mode, "WRONG_MODE")
            if not password:
                password = self.vault.get(session.host, session.user, session.port)
            if not password:
                raise RshError("没有密码可用于 unlock", "PASSWORD_REQUIRED")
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
                    "hint": "确认密码后重试 rsh unlock",
                },
            }

    def op_set_mode(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        mode = int(payload.get("mode") or 0)
        if mode not in (1, 2, 3, 4):
            raise RshError("mode 必须是 1/2/3/4", "BAD_REQUEST")
        with self.lock:
            spec = self.specs.get(name)
            if not spec:
                raise RshError("会话 %r 不存在" % name, "SESSION_NOT_FOUND")
            self._close_session(name)
            spec["mode"] = mode
            if payload.get("root") is not None:
                spec["root"] = payload.get("root") or None
            self.specs[name] = spec
            self._save_specs()
            return self.op_open({**spec, "session": name, "mode": mode, "root": spec.get("root")})

    def op_close(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        with self.lock:
            existed = self._close_session(name)
            self.specs.pop(name, None)
            self._save_specs()
        return _ok(session=name, closed=existed)

    def op_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            items = []
            for key, spec in self.specs.items():
                name = key
                live = self.sessions.get(name)
                if live is not None:
                    info = self._session_info(live)
                    info["connected"] = True
                else:
                    info = {
                        "session": name,
                        "host": spec.get("host"),
                        "port": spec.get("port", 22),
                        "user": spec.get("user"),
                        "mode": spec.get("mode"),
                        "root": spec.get("root"),
                        "cwd": None,
                        "connected": False,
                    }
                info["created"] = spec.get("created")
                items.append(info)
        return _ok(sessions=items, count=len(items))

    def op_put(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        local_path = payload.get("local_path") or ""
        remote_path = payload.get("remote_path") or ""
        if not local_path or not remote_path:
            raise RshError("put 需要 local_path 和 remote_path", "BAD_REQUEST")
        if not os.path.isfile(local_path):
            raise RshError("本地文件不存在：%s" % local_path, "LOCAL_FILE_MISSING")
        with self.lock:
            session = self._ensure(name)
            remote_abs = util.normalize_remote(remote_path, session.cwd, session.home)
            if session.mode == 2:
                resolved = session.resolve_paths([remote_abs])
                for path in resolved:
                    if not util.is_within(path, session.root):
                        raise RshError(
                            "远端路径 %s 超出模式2 允许目录 %s" % (path, session.root),
                            "POLICY_DENIED",
                        )
            info = session.put(local_path, remote_abs)
        return _ok(session=name, **info)

    def op_get(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = self._session_name(payload)
        remote_path = payload.get("remote_path") or ""
        local_path = payload.get("local_path") or ""
        if not local_path or not remote_path:
            raise RshError("get 需要 remote_path 和 local_path", "BAD_REQUEST")
        with self.lock:
            session = self._ensure(name)
            remote_abs = util.normalize_remote(remote_path, session.cwd, session.home)
            info = session.get(remote_abs, local_path)
        return _ok(session=name, **info)

    def op_status(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            sessions = list(self.sessions.keys())
        return _ok(
            version=__version__,
            pid=os.getpid(),
            port=self.port,
            started=self.started,
            uptime_s=int(time.time() - self.started),
            sessions=sessions,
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
        return handler(payload)

    # -- server ------------------------------------------------------------
    def serve(self) -> None:
        util.ensure_dir(util.app_home(), private=True)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        sock.listen(16)
        sock.settimeout(0.5)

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
        self._log("daemon %s listening on 127.0.0.1:%d pid=%d" % (__version__, self.port, os.getpid()))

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
            while len(raw) < MAX_REQUEST:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                raw += chunk
                if b"\n" in chunk:
                    break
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
            with open(util.log_path(), "a", encoding="utf-8") as fh:
                fh.write("[%s] %s\n" % (util.now_iso(), message))
        except OSError:
            pass


def _rotate_log() -> None:
    try:
        path = util.log_path()
        if os.path.exists(path) and os.path.getsize(path) > 2 * 1024 * 1024:
            os.replace(path, path + ".1")
    except OSError:
        pass


def main(argv: Optional[List[str]] = None) -> int:
    util.reconfigure_stdio()
    _rotate_log()
    daemon = Daemon()
    try:
        daemon.serve()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
