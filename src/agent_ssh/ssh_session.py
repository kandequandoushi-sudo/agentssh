# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent SSH shell session (paramiko).

One :class:`ShellSession` keeps a single interactive login shell alive for the
lifetime of the daemon session.  Commands are executed inside that shell and
delimited with random end markers, so ``cd``/``export``/``alias`` state and
background jobs survive between agent calls (a real "interactive shell").

This module is only imported by the daemon; the CLI/MCP side stays stdlib-only.
"""

from __future__ import annotations

import os
import posixpath
import re
import secrets
import shlex
import socket
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import util

try:  # imported lazily by callers that need a clear error message
    import paramiko
except Exception:  # pragma: no cover - reported by doctor/daemon
    paramiko = None  # type: ignore[assignment]


SUDO_PROMPT = re.compile(
    r"(?i)(?:\[sudo\]\s*)?password for [^\n:]*:\s*$"
    r"|密码\s*[：:]\s*$"
    r"|(?:^|\n)\s*Password:\s*$"
)
SUDO_WRONG = re.compile(r"(?i)Sorry, try again|incorrect password|密码.*错误|对不起")
READY_PREFIX = "__RSH_READY__"


class SessionError(Exception):
    code = "SESSION_ERROR"
    hint = ""

    def __init__(self, message: str, code: Optional[str] = None, hint: str = "") -> None:
        super().__init__(message)
        if code:
            self.code = code
        if hint:
            self.hint = hint


class SessionDead(SessionError):
    code = "SESSION_DEAD"


class ConnectError(SessionError):
    code = "CONNECTION_FAILED"


@dataclass
class ExecResult:
    code: int = 0
    output: str = ""
    cwd: str = ""
    truncated: int = 0
    timed_out: bool = False
    duration_ms: int = 0
    needs_sudo: bool = False
    sudo_wrong: bool = False
    reconnected: bool = False


class _Collector:
    """Keeps the head and tail of potentially huge terminal output."""

    def __init__(self, limit: int) -> None:
        self.limit = max(4096, int(limit or 0)) if limit else 0
        self.head = bytearray()
        self.tail = bytearray()
        self.recent = bytearray()
        self.total = 0
        self.omitted = 0

    def add(self, chunk: bytes) -> None:
        self.total += len(chunk)
        self.recent += chunk
        if len(self.recent) > 16384:
            del self.recent[:-8192]
        if not self.limit:
            self.head += chunk
            return
        head_limit = int(self.limit * 0.6)
        tail_limit = self.limit - head_limit
        if len(self.head) < head_limit:
            take = min(head_limit - len(self.head), len(chunk))
            self.head += chunk[:take]
            chunk = chunk[take:]
        if chunk:
            self.tail += chunk
            if len(self.tail) > tail_limit:
                drop = len(self.tail) - tail_limit
                del self.tail[:drop]
                self.omitted += drop

    def bytes(self) -> bytes:
        if not self.limit:
            return bytes(self.head)
        omitted = max(self.omitted, self.total - len(self.head) - len(self.tail))
        if omitted <= 0:
            return bytes(self.head) + bytes(self.tail)
        return bytes(self.head) + ("\n[... %d bytes omitted ...]\n" % omitted).encode() + bytes(self.tail)


class ShellSession:
    def __init__(
        self,
        name: str,
        host: str,
        user: str,
        password: Optional[str] = None,
        port: int = 22,
        mode: int = 4,
        root: Optional[str] = None,
        identity: Optional[str] = None,
        sudo_password: Optional[str] = None,
    ) -> None:
        if paramiko is None:
            raise SessionError(
                "缺少 paramiko 依赖，无法建立 SSH 会话",
                "DEPENDENCY_MISSING",
                "运行安装脚本 install.ps1（离线 wheels 已附带），或 pip install paramiko",
            )
        self.name = name
        self.host = host
        self.user = user
        self.port = int(port or 22)
        self.mode = int(mode)
        self.password = password
        self.sudo_password = sudo_password if sudo_password is not None else password
        self.identity = identity
        self.root = posixpath.normpath(root) if root else ""
        self.home = "/"
        self.cwd = "/"
        self.client = None  # type: ignore[assignment]
        self.chan = None  # type: ignore[assignment]
        self.sftp = None  # type: ignore[assignment]
        self.sudo_unlocked_until = 0.0
        self.created_at = time.time()
        self.last_used = time.time()
        self.fingerprint = ""

    # -- connection --------------------------------------------------------
    def connect(self) -> None:
        assert paramiko is not None
        client = paramiko.SSHClient()
        known_hosts = util.known_hosts_path()
        if not os.path.exists(known_hosts):
            util.atomic_write(known_hosts, b"", private=True)
        try:
            client.load_system_host_keys()
        except Exception:
            pass
        try:
            client.load_host_keys(known_hosts)
        except Exception:
            pass
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        kwargs = dict(
            hostname=self.host,
            port=self.port,
            username=self.user,
            timeout=15,
            banner_timeout=25,
            auth_timeout=20,
            allow_agent=False,
            look_for_keys=False,
        )
        if self.password:
            kwargs["password"] = self.password
        if self.identity:
            kwargs["key_filename"] = self.identity

        try:
            client.connect(**kwargs)
        except paramiko.BadHostKeyException as exc:
            raise SessionError(
                "主机密钥与记录不一致，可能存在中间人风险：%s" % exc,
                "HOST_KEY_MISMATCH",
                "确认设备重装过系统后，删除 %s 中对应条目再重连" % known_hosts,
            )
        except paramiko.AuthenticationException:
            raise SessionError(
                "SSH 认证失败（用户名或密码/密钥不对）",
                "AUTH_FAILED",
                "用 rsh vault set 更新密码，或检查 --user",
            )
        except (socket.timeout, TimeoutError):
            raise ConnectError("连接 %s:%d 超时" % (self.host, self.port), "TIMEOUT")
        except paramiko.SSHException as exc:
            raise ConnectError("SSH 连接失败：%s" % exc)
        except OSError as exc:
            raise ConnectError("无法连接 %s:%d：%s" % (self.host, self.port, exc))

        transport = client.get_transport()
        if transport:
            transport.set_keepalive(30)
            try:
                key = transport.get_remote_server_key()
                self.fingerprint = "%s %s" % (key.get_name(), key.get_fingerprint().hex())
            except Exception:
                self.fingerprint = ""
        self.client = client
        try:
            client.save_host_keys(known_hosts)
        except Exception:
            pass

    def open_shell(self) -> None:
        assert self.client is not None
        chan = self.client.invoke_shell(term="xterm-256color", width=220, height=50)
        chan.settimeout(0.2)
        self.chan = chan
        # Turn echo off before sending the marker: the echoed command line must
        # not contain the ready marker itself.
        self._send("stty -echo -echoctl -onlcr 2>/dev/null\n")
        self._read_for(0.4)
        init = (
            "[ -n \"$BASH_VERSION\" ] && bind 'set enable-bracketed-paste off' 2>/dev/null; "
            "[ -n \"$BASH_VERSION\" ] && unset PROMPT_COMMAND; "
            "PS1=''; PS2=''; "
            "export LANG=C.UTF-8 LC_ALL=C.UTF-8 TERM=xterm-256color; "
            "HISTFILE=/dev/null; "
        )
        init += "cd ~ 2>/dev/null; "
        # Split the marker so a shell that still echoes cannot confuse us.
        init += "printf '%s%s:%s:%s:%s\\n' '__RSH' '_READY__' \"$SHELL\" \"$HOME\" \"$PWD\"\n"
        self._send(init)
        raw = self._read_until(READY_PREFIX.encode(), timeout=20)
        if raw is None:
            raise ConnectError("远端 shell 初始化超时（可能 shell 不兼容）", "SHELL_INIT_FAILED")
        text = raw.decode("utf-8", "replace")
        index = text.rfind(READY_PREFIX + ":")
        line = text[index:].split("\n", 1)[0][len(READY_PREFIX) + 1 :]
        parts = line.split(":", 2)
        shell = parts[0] if parts else ""
        home = parts[1] if len(parts) > 1 else "/"
        cwd = parts[2] if len(parts) > 2 else "/"
        self.home = home or "/"
        self.cwd = cwd or self.home
        self.last_used = time.time()
        if shell and posixpath.basename(shell) not in ("bash", "sh", "zsh", "dash", "ksh", "ash"):
            raise SessionError(
                "远端默认 shell 是 %s，当前只支持 POSIX 系 shell" % shell,
                "UNSUPPORTED_SHELL",
                "把用户默认 shell 改成 bash 后重试",
            )
        if not self.root:
            self.root = self.home

    def enter_root(self, root: Optional[str]) -> str:
        """Change into the session root (mode 2 workspace) and remember it."""
        if not root or root in ("~", "/~"):
            target = self.home
        elif root.startswith("~/"):
            target = posixpath.join(self.home, root[2:])
        else:
            target = root
        result = self.exec("cd -- %s && pwd" % shlex.quote(target), timeout=15, max_output=32768)
        if result.code != 0:
            raise SessionError(
                "进入工作目录 %s 失败：%s" % (target, result.output.strip()[:300]),
                "ROOT_UNAVAILABLE",
                "检查 --root 是否存在、是否有权限",
            )
        resolved = self.real_path(result.cwd)
        self.root = resolved
        self.cwd = result.cwd
        return resolved


    # -- low level ---------------------------------------------------------
    def _send(self, text: str) -> None:
        if self.chan is None:
            raise SessionDead("SSH 会话已断开")
        self.chan.sendall(text.encode("utf-8"))

    def _read_for(self, seconds: float) -> bytes:
        assert self.chan is not None
        data = bytearray()
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                chunk = self.chan.recv(65536)
            except socket.timeout:
                continue
            except EOFError:
                raise SessionDead("SSH 通道已被对端关闭")
            if not chunk:
                raise SessionDead("SSH 通道已被对端关闭")
            data += chunk
        return bytes(data)

    def _read_until(self, marker: bytes, timeout: float) -> Optional[bytes]:
        assert self.chan is not None
        data = bytearray()
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                chunk = self.chan.recv(65536)
            except socket.timeout:
                continue
            except EOFError:
                raise SessionDead("SSH 通道已被对端关闭")
            if not chunk:
                raise SessionDead("SSH 通道已被对端关闭")
            data += chunk
            if marker in data:
                return bytes(data)
        return None

    def _build_payload(self, command: str, marker: str) -> str:
        # A newline before ``}`` keeps trailing ``#`` comments and heredocs valid.
        return "{ %s\n}; printf '\\n%s:%%s:%%s:%s\\n' \"$?\" \"$PWD\"\n" % (command, marker, marker)

    # -- command execution -------------------------------------------------
    def exec(
        self,
        command: str,
        timeout: float = 30.0,
        max_output: int = 262144,
        sudo_password: Optional[str] = None,
        abort_on_sudo_prompt: bool = False,
    ) -> ExecResult:
        if self.chan is None:
            raise SessionDead("SSH 会话不存在")
        token = secrets.token_hex(6)
        marker = "__RSH_END_%s__" % token
        payload = self._build_payload(command, marker)
        sync_marker = "__RSH_SYNC_%s__" % secrets.token_hex(6)
        sync_bytes = ("\n" + sync_marker + ":").encode()
        collector = _Collector(max_output)
        started = time.time()
        timeout = float(timeout or 0)
        deadline = started + timeout if timeout > 0 else 0.0
        prompt_re = SUDO_PROMPT
        fed = 0
        wrong = False
        timed_out = False
        prompt_abort = False
        grace_deadline = 0.0
        tail_text = ""
        marker_bytes = ("\n" + marker + ":").encode()
        self.last_used = started

        def abort_and_sync() -> None:
            """Ctrl-C twice, then ask the shell for a fresh marker.

            Ctrl-C also interrupts the wrapper that would have printed the
            original marker, so a second marker command is required.
            """
            nonlocal grace_deadline
            self._send("\x03")
            time.sleep(0.15)
            self._send("\x03")
            time.sleep(0.1)
            sync_cmd = "printf '\\n" + sync_marker + ":124:%s:%s\\n' \"$PWD\" \"" + sync_marker + "\"\n"
            self._send(sync_cmd)
            grace_deadline = time.time() + 6.0

        def find_line(buffer: bytearray, needle: bytes) -> int:
            pos = buffer.find(needle)
            if pos >= 0 and b"\n" in buffer[pos:]:
                return pos
            return -1

        self._send(payload)
        while True:
            now = time.time()
            if deadline and now > deadline and not timed_out and not prompt_abort:
                timed_out = True
                abort_and_sync()
            elif (timed_out or prompt_abort) and grace_deadline and now > grace_deadline:
                raise SessionDead("命令在中断后仍未返回，会话需要重置")
            try:
                chunk = self.chan.recv(65536)
            except socket.timeout:
                continue
            except EOFError:
                raise SessionDead("SSH 通道已被对端关闭（命令可能杀掉了 shell）")
            if not chunk:
                raise SessionDead("SSH 通道已被对端关闭（命令可能杀掉了 shell）")
            collector.add(chunk)
            if find_line(collector.recent, marker_bytes) >= 0:
                break
            if find_line(collector.recent, sync_bytes) >= 0:
                break

            decoded_tail = (tail_text + chunk.decode("utf-8", "replace"))[-600:]
            tail_text = decoded_tail[-600:]
            if not timed_out:
                if prompt_re.search(decoded_tail):
                    if sudo_password and fed < 2:
                        self._send(sudo_password + "\n")
                        fed += 1
                        tail_text = ""
                    elif not prompt_abort:
                        prompt_abort = True
                        if fed:
                            wrong = True
                        abort_and_sync()
                elif fed and SUDO_WRONG.search(decoded_tail):
                    wrong = True
                    timed_out = True
                    abort_and_sync()

        duration = int((time.time() - started) * 1000)
        data = collector.bytes()
        code = 1
        text = ""
        original_at = data.rfind(marker_bytes)
        sync_at = data.rfind(sync_bytes)
        if original_at >= 0:
            text = data[:original_at].decode("utf-8", "replace")
            tail = data[original_at + len(marker_bytes) :].decode("utf-8", "replace")
            parts = tail.split("\n", 1)[0].split(":")
            try:
                code = int(parts[0])
            except (ValueError, IndexError):
                code = 1
            cwd = ":".join(parts[1:-1]) if len(parts) >= 3 else self.cwd
            if cwd:
                self.cwd = cwd
        elif sync_at >= 0:
            text = data[:sync_at].decode("utf-8", "replace")
            tail = data[sync_at + len(sync_bytes) :].decode("utf-8", "replace")
            parts = tail.split("\n", 1)[0].split(":")
            cwd = ":".join(parts[1:-1]) if len(parts) >= 3 else self.cwd
            if cwd:
                self.cwd = cwd
            code = 130 if prompt_abort else 124
        else:  # pragma: no cover - a marker should always be present
            text = data.decode("utf-8", "replace")
        self.last_used = time.time()
        return ExecResult(
            code=code,
            output=text,
            cwd=self.cwd,
            truncated=collector.omitted,
            timed_out=timed_out,
            duration_ms=duration,
            needs_sudo=prompt_abort,
            sudo_wrong=wrong,
        )


    # -- helpers -----------------------------------------------------------
    def run_simple(self, command: str, timeout: float = 15.0) -> ExecResult:
        return self.exec(command, timeout=timeout, max_output=65536)

    def check_sudo_cached(self) -> bool:
        try:
            return self.run_simple("sudo -n true 2>/dev/null", timeout=10).code == 0
        except SessionError:
            raise
        except Exception:
            return False

    def unlock_sudo(self, password: str) -> Tuple[bool, str]:
        result = self.exec(
            "sudo -v",
            timeout=20,
            max_output=32768,
            sudo_password=password,
            abort_on_sudo_prompt=False,
        )
        if result.code == 0 and not result.sudo_wrong:
            self.sudo_unlocked_until = time.time() + 900
            return True, result.output
        self.sudo_unlocked_until = 0.0
        return False, result.output

    def resolve_paths(self, paths: List[str]) -> List[str]:
        """Resolve remote paths (following symlinks) with ``readlink -m``."""
        if not paths:
            return []
        quoted = " ".join(shlex.quote(p) for p in paths)
        try:
            result = self.run_simple("readlink -m -- %s" % quoted, timeout=10)
        except SessionError:
            raise
        if result.code != 0 and result.code != 1:
            # readlink missing/unsupported: callers fall back to lexical checks
            return []
        resolved: List[str] = []
        for line in result.output.splitlines():
            line = line.strip()
            if line.startswith("/"):
                resolved.append(posixpath.normpath(line))
        return resolved

    def real_path(self, path: str) -> str:
        resolved = self.resolve_paths([path])
        return resolved[0] if resolved else posixpath.normpath(path)

    # -- file transfer -----------------------------------------------------
    def _sftp(self):
        if self.sftp is None:
            assert self.client is not None
            self.sftp = self.client.open_sftp()
        return self.sftp

    def put(self, local_path: str, remote_path: str) -> Dict[str, object]:
        sftp = self._sftp()
        sftp.put(local_path, remote_path)
        size = os.path.getsize(local_path)
        return {"remote_path": remote_path, "bytes": size}

    def get(self, remote_path: str, local_path: str) -> Dict[str, object]:
        sftp = self._sftp()
        parent = os.path.dirname(os.path.abspath(local_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        sftp.get(remote_path, local_path)
        return {"local_path": local_path, "bytes": os.path.getsize(local_path)}

    def stat(self, remote_path: str) -> Dict[str, object]:
        sftp = self._sftp()
        info = sftp.stat(remote_path)
        return {"size": info.st_size, "mtime": info.st_mtime, "mode": info.st_mode}

    # -- teardown ----------------------------------------------------------
    def close(self) -> None:
        try:
            if self.chan is not None:
                try:
                    self.chan.sendall(b"exit\n")
                except Exception:
                    pass
                time.sleep(0.05)
                self.chan.close()
        finally:
            self.chan = None
            try:
                if self.sftp is not None:
                    self.sftp.close()
            except Exception:
                pass
            self.sftp = None
            try:
                if self.client is not None:
                    self.client.close()
            except Exception:
                pass
            self.client = None
