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
import stat
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import util

try:  # imported lazily by callers that need a clear error message
    import paramiko
except Exception:  # pragma: no cover - reported by doctor/daemon
    paramiko = None  # type: ignore[assignment]


# Prompts are matched only when the text ENDS at the prompt: \Z (not $, which
# also matches before a trailing newline) plus [ \t] only.  A line such as
# "Password:\r\n" is ordinary program output, never a prompt.
SUDO_PROMPT = re.compile(
    r"(?i)(?:\[sudo\]\s*)?password for [^\n:]*:[ \t]*\Z"
    r"|密码[ \t]*[：:][ \t]*\Z"
    r"|(?:^|\n)[ \t]*password:[ \t]*\Z"
)
# Without the "for <user>" prefix, "Password:" is only trusted for su/passwd;
# any other program printing it must not receive the user's SSH password.
SUDO_PROMPT_STRICT = re.compile(
    r"(?i)(?:\[sudo\]\s*)?password for [^\n:]*:[ \t]*\Z"
    r"|密码[ \t]*[：:][ \t]*\Z"
)
SU_SU_LIKE = re.compile(r"^\s*(?:sudo\s+(?:-\S+\s+)*)?(?:su|passwd)(?:\s|$)")
SUDO_WRONG = re.compile(r"(?i)Sorry, try again|incorrect password|密码.*错误|对不起")
# A prompt must stay on screen this long before we type a password, so text
# split across two reads ("Password" + ":") or a transient match cannot leak it.
PROMPT_DEBOUNCE = 0.15
MAX_EXEC_OUTPUT = 4 * 1024 * 1024
READY_PREFIX = "__RSH_READY__"


def host_key_name(host: str, port: int) -> str:
    """The name paramiko uses in known_hosts for this endpoint."""
    return host if int(port or 22) == 22 else "[%s]:%d" % (host, int(port))


def load_host_keys_strict(path: str):
    """Load ``known_hosts`` and fail loudly if an entry is corrupt.

    ``paramiko.HostKeys.load`` silently skips malformed lines.  That would
    turn a tampered/edited key into "host unknown" and make us happily accept
    it again, defeating the whole point of persisting host keys.  Parse each
    line ourselves so corruption maps to ``HOST_KEY_MISMATCH``.
    """
    if paramiko is None:
        raise SessionError("缺少 paramiko 依赖，无法校验主机密钥", "DEPENDENCY_MISSING")
    keys = paramiko.HostKeys()
    try:
        size = os.path.getsize(path)
    except OSError:
        return keys
    if size <= 0:
        return keys
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                entry = paramiko.hostkeys.HostKeyEntry.from_line(line, lineno)
            except Exception as exc:
                raise SessionError(
                    "known_hosts 第 %d 行无法解析（文件可能被手工改动）：%s" % (lineno, exc),
                    "HOST_KEY_MISMATCH",
                    "确认设备重装过系统后，删除 %s 中对应条目再重连" % path,
                )
            if entry is None or not entry.hostnames or entry.key is None:
                raise SessionError(
                    "known_hosts 第 %d 行不是有效的主机密钥记录" % lineno,
                    "HOST_KEY_MISMATCH",
                    "确认设备重装过系统后，删除 %s 中对应条目再重连" % path,
                )
            for hostname in entry.hostnames:
                keys.add(hostname, entry.key.get_name(), entry.key)
    return keys


class SessionError(Exception):
    code = "SESSION_ERROR"
    hint = ""

    def __init__(self, message: str, code: Optional[str] = None, hint: str = "", output: str = "") -> None:
        super().__init__(message)
        if code:
            self.code = code
        if hint:
            self.hint = hint
        # Partial output collected before the failure (surfaced by the daemon
        # so the caller can see where a command stopped).
        self.output = output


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
    complete: bool = True
    protocol_error: str = ""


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
                "运行安装脚本 setup\\install.ps1（离线 wheels 已附带），或 pip install paramiko",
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
        # Our own known_hosts is authoritative (do not merge ~/.ssh and other
        # clients' files): first connection = accept-new, later = strict.
        try:
            load_host_keys_strict(known_hosts)
            client.load_host_keys(known_hosts)
        except SessionError:
            raise
        except Exception as exc:
            raise SessionError(
                "known_hosts 无法读取：%s" % exc,
                "HOST_KEY_MISMATCH",
                "确认设备重装过系统后，删除 %s 中对应条目再重连" % known_hosts,
            )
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
                "请核对用户名/密码后，在启动器窗口重新输入（关闭后重新双击「启动rsh.cmd」）",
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
                key = None
                self.fingerprint = ""
            # Persist the *negotiated* key even when it came from a system
            # known_hosts / agent: previously only AutoAddPolicy saved, so a
            # key already known elsewhere left our file empty forever.
            try:
                if key is not None:
                    client.get_host_keys().add(host_key_name(self.host, self.port), key.get_name(), key)
                client.save_host_keys(known_hosts)
                try:
                    os.chmod(known_hosts, 0o600)
                except OSError:
                    pass
                util.harden_file(known_hosts)
            except Exception as exc:
                try:
                    client.close()
                except Exception:
                    pass
                raise SessionError(
                    "主机密钥写入 %s 失败：%s" % (known_hosts, exc),
                    "KNOWN_HOSTS_WRITE_FAILED",
                    "检查 %s 的文件权限（应为当前用户独占）" % known_hosts,
                )
        self.client = client

    def open_shell(self) -> None:
        assert self.client is not None
        chan = self.client.invoke_shell(term="dumb", width=220, height=50)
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
            "export LANG=C.UTF-8 LC_ALL=C.UTF-8 TERM=dumb NO_COLOR=1 "
            "CLICOLOR=0 CLICOLOR_FORCE=0 LS_COLORS= GREP_COLORS= COLORTERM=; "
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
        # -P / pwd -P: keep the logical cwd (with symlinks) out of the picture;
        # otherwise a workspace reached through a symlink would compare paths
        # under two different spellings and mode 2 would reject every write.
        result = self.exec("cd -P -- %s && pwd -P" % shlex.quote(target), timeout=15, max_output=32768)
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
        try:
            max_output = int(max_output or 0)
        except (TypeError, ValueError):
            max_output = 262144
        if max_output <= 0 or max_output > MAX_EXEC_OUTPUT:
            max_output = MAX_EXEC_OUTPUT
        token = secrets.token_hex(6)
        marker = "__RSH_END_%s__" % token
        payload = self._build_payload(command, marker)
        sync_marker = "__RSH_SYNC_%s__" % secrets.token_hex(6)
        sync_bytes = ("\n" + sync_marker + ":").encode()
        collector = _Collector(max_output)
        started = time.time()
        timeout = float(timeout or 0)
        deadline = started + timeout if timeout > 0 else 0.0
        prompt_re = SUDO_PROMPT if SU_SU_LIKE.match(command or "") else SUDO_PROMPT_STRICT
        fed = 0
        wrong = False
        timed_out = False
        prompt_abort = False
        prompt_since = 0.0
        grace_deadline = 0.0
        tail_text = ""
        marker_bytes = ("\n" + marker + ":").encode()
        marker_re = re.compile(
            rb"\n" + re.escape(marker.encode("ascii")) + rb":(-?\d+):(.*?):" + re.escape(marker.encode("ascii")) + rb"\n"
        )
        sync_re = re.compile(
            rb"\n" + re.escape(sync_marker.encode("ascii")) + rb":(-?\d+):(.*?):" + re.escape(sync_marker.encode("ascii")) + rb"\n"
        )
        self.last_used = started

        def partial_text() -> str:
            return collector.bytes().decode("utf-8", "replace")

        def dead(message: str, code: str = "SESSION_DEAD") -> None:
            raise SessionDead(message, code=code, output=partial_text())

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

        def settle_prompt(now: float) -> None:
            """A prompt has been pending since ``prompt_since``; act once stable."""
            nonlocal prompt_since, fed, prompt_abort, tail_text
            if not prompt_since or now - prompt_since < PROMPT_DEBOUNCE:
                return
            prompt_since = 0.0
            # Feed the stored password at most once per command: whether the
            # prompt came from sudo, or from su/passwd when the command is one
            # of those.  Anything after that is reported, never answered.
            if sudo_password and not abort_on_sudo_prompt and fed < 1 and not wrong:
                self._send(sudo_password + "\n")
                fed += 1
                tail_text = ""
            elif not prompt_abort:
                prompt_abort = True
                abort_and_sync()

        marker_match = None  # type: Optional[re.Match]
        sync_match = None  # type: Optional[re.Match]
        try:
            self._send(payload)
            while True:
                now = time.time()
                if deadline and now > deadline and not timed_out and not prompt_abort:
                    timed_out = True
                    abort_and_sync()
                elif (timed_out or prompt_abort) and grace_deadline and now > grace_deadline:
                    dead("命令中断后仍未收到结束标记，已收到部分输出，会话需要重置")

                try:
                    chunk = self.chan.recv(65536)
                except socket.timeout:
                    if prompt_since and not timed_out and not prompt_abort:
                        settle_prompt(time.time())
                    continue
                except EOFError:
                    dead("SSH 通道已被对端关闭（命令可能杀掉了 shell），已收到部分输出")
                if not chunk:
                    dead("SSH 通道已被对端关闭（命令可能杀掉了 shell），已收到部分输出")

                collector.add(chunk)
                recent = bytes(collector.recent)
                marker_match = marker_re.search(recent)
                if marker_match is not None:
                    break
                sync_match = sync_re.search(recent)
                if sync_match is not None:
                    break

                decoded_tail = (tail_text + chunk.decode("utf-8", "replace"))[-600:]
                tail_text = decoded_tail[-600:]
                if not timed_out and not prompt_abort:
                    if prompt_re.search(decoded_tail):
                        if not prompt_since:
                            prompt_since = time.time()
                    else:
                        prompt_since = 0.0
                    if fed and SUDO_WRONG.search(decoded_tail):
                        wrong = True
                        prompt_abort = True
                        abort_and_sync()
        except SessionError as exc:
            if not exc.output:
                exc.output = partial_text()
            raise

        duration = int((time.time() - started) * 1000)
        data = collector.bytes()
        complete = False
        text = ""
        code = 1
        if marker_match is not None:
            original_at = data.rfind(marker_bytes)
            if original_at < 0:
                dead("收到结束标记但输出已被截断，无法确定命令结果", code="PROTOCOL_ERROR")
            text = data[:original_at].decode("utf-8", "replace")
            try:
                code = int(marker_match.group(1))
            except (TypeError, ValueError):
                dead("命令结束标记格式错误（缺少退出码）", code="PROTOCOL_ERROR")
            cwd = marker_match.group(2).decode("utf-8", "replace")
            if cwd:
                self.cwd = cwd
            complete = True
        elif sync_match is not None:
            sync_at = data.rfind(sync_bytes)
            if sync_at < 0:
                dead("收到恢复标记但输出已被截断，无法确定命令结果", code="PROTOCOL_ERROR")
            text = data[:sync_at].decode("utf-8", "replace")
            cwd = sync_match.group(2).decode("utf-8", "replace")
            if cwd:
                self.cwd = cwd
            code = 130 if prompt_abort else 124
        else:  # pragma: no cover - the loop only exits with one of the markers
            dead("没有收到命令结束标记，命令结果未知", code="PROTOCOL_ERROR")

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
            complete=complete,
        )


    # -- helpers -----------------------------------------------------------
    def start_background(self, job_id: str, command: str, cwd: str,
                         max_output: int = 4 * 1024 * 1024):
        """Start a long-running command on a detached SSH channel."""
        from .jobs import BackgroundJob

        if self.client is None:
            raise SessionDead("SSH 会话未连接", "SESSION_DEAD")
        job = BackgroundJob(job_id, command, cwd, max_output)
        job.start(self.client)
        self.last_used = time.time()
        return job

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

    def resolve_paths(self, paths: List[str]) -> Optional[List[str]]:
        """Resolve remote paths (following symlinks), failing closed.

        Uses ``readlink -f`` on the path itself when it exists, otherwise on its
        parent directory (so creating a new file still resolves parent symlinks).
        Returns ``None`` when the remote lacks ``readlink -f``; callers must then
        refuse the operation instead of silently skipping the symlink check.
        """
        if not paths:
            return []
        quoted = " ".join(shlex.quote(p) for p in paths)
        script = (
            "command -v readlink >/dev/null 2>&1 || exit 3; "
            "readlink -f / >/dev/null 2>&1 || exit 4; "
            "for p in %s; do "
            'if [ -e "$p" ] || [ -L "$p" ]; then readlink -f "$p" 2>/dev/null; '
            'else d=$(dirname "$p"); b=$(basename "$p"); '
            'r=$(readlink -f "$d" 2>/dev/null) || r="$d"; '
            "printf '%%s/%%s\\n' \"${r%%/}\" \"$b\"; fi; done"
        ) % quoted
        result = self.run_simple(script, timeout=10)
        if result.code != 0:
            return None
        lines = [line.strip() for line in result.output.splitlines() if line.strip()]
        if len(lines) != len(paths):
            return None
        resolved: List[str] = []
        for line in lines:
            if not line.startswith("/"):
                return None
            resolved.append(posixpath.normpath(line))
        return resolved

    def real_path(self, path: str) -> str:
        resolved = self.resolve_paths([path])
        if not resolved:
            return posixpath.normpath(path)
        return resolved[0]

    # -- file transfer -----------------------------------------------------
    def _sftp(self):
        if self.sftp is None:
            assert self.client is not None
            self.sftp = self.client.open_sftp()
        return self.sftp

    def _sftp_makedirs(self, remote_dir: str, no_symlinks: bool = False) -> None:
        sftp = self._sftp()
        remote_dir = posixpath.normpath(remote_dir or ".")
        if remote_dir in ("/", ".", ""):
            return
        absolute = remote_dir.startswith("/")
        current = "/" if absolute else ""
        for part in [p for p in remote_dir.split("/") if p and p != "."]:
            current = posixpath.join(current, part)
            try:
                info = sftp.lstat(current)
                if stat.S_ISLNK(info.st_mode) and no_symlinks:
                    raise SessionError(
                        "远端目录 %s 是符号链接，模式2 拒绝穿过它写入" % current,
                        "POLICY_DENIED",
                        "换一个普通目录，或让用户切到模式3/4",
                    )
                if info.st_mode & 0o170000 == 0o040000:
                    continue
            except IOError:
                pass
            try:
                sftp.mkdir(current)
            except IOError:
                # Another upload may have created it in the meantime.
                try:
                    sftp.stat(current)
                except IOError:
                    raise

    def put(self, local_path: str, remote_path: str, mode: Optional[int] = None) -> Dict[str, object]:
        sftp = self._sftp()
        self._sftp_makedirs(posixpath.dirname(remote_path))
        sftp.put(local_path, remote_path)
        if mode is not None:
            sftp.chmod(remote_path, int(mode))
        size = os.path.getsize(local_path)
        result = {"remote_path": remote_path, "bytes": size}  # type: Dict[str, object]
        if mode is not None:
            result["mode"] = "0o%o" % int(mode)
        return result

    def put_tree(
        self,
        local_dir: str,
        remote_dir: str,
        mode: Optional[int] = None,
        no_symlinks: bool = False,
    ) -> Dict[str, object]:
        """Upload a directory, keeping its relative structure and creating parents.

        With ``no_symlinks`` (mode 2) every existing remote directory and file
        that would be written through is checked with ``lstat`` and refused if
        it is a symlink, so a pre-planted link cannot redirect the upload
        outside the workspace.
        """
        sftp = self._sftp()
        self._sftp_makedirs(remote_dir, no_symlinks=no_symlinks)
        if mode is not None and not no_symlinks:
            sftp.chmod(remote_dir, int(mode))
        uploaded = []  # type: List[Dict[str, object]]
        total = 0
        for root, _dirs, files in os.walk(local_dir):
            rel = os.path.relpath(root, local_dir)
            remote_root = remote_dir if rel == "." else posixpath.join(remote_dir, rel.replace(os.sep, "/"))
            self._sftp_makedirs(remote_root, no_symlinks=no_symlinks)
            if mode is not None and not no_symlinks:
                sftp.chmod(remote_root, int(mode))
            for filename in files:
                local_file = os.path.join(root, filename)
                remote_file = posixpath.join(remote_root, filename)
                if no_symlinks:
                    try:
                        info = sftp.lstat(remote_file)
                        if stat.S_ISLNK(info.st_mode):
                            raise SessionError(
                                "远端文件 %s 是符号链接，模式2 拒绝覆盖它" % remote_file,
                                "POLICY_DENIED",
                                "换一个目标路径，或让用户切到模式3/4",
                            )
                    except IOError:
                        pass
                sftp.put(local_file, remote_file)
                size = os.path.getsize(local_file)
                if mode is not None and not no_symlinks:
                    sftp.chmod(remote_file, int(mode))
                uploaded.append({"local_path": local_file, "remote_path": remote_file, "bytes": size})
                total += size
        result = {
            "remote_path": remote_dir,
            "recursive": True,
            "count": len(uploaded),
            "bytes": total,
            "files": uploaded,
        }  # type: Dict[str, object]
        if mode is not None:
            result["mode"] = "0o%o" % int(mode)
        return result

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
