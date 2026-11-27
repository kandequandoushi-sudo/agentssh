# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line interface (stdlib only).

Every command prints one JSON object by default so an agent can parse the result
reliably; ``--human`` switches to a readable rendering for people.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

from . import __version__, util
from .client import RshError, call, daemon_running, ensure_daemon, shutdown_daemon


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _emit(payload: Dict[str, Any], human: bool = False, human_renderer=None) -> int:
    if human and human_renderer is not None:
        human_renderer(payload)
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return 0 if payload.get("ok") is not False else 0


def _emit_error(exc: RshError, human: bool = False) -> int:
    payload = {"ok": False, "error": exc.to_dict()}
    if human:
        sys.stderr.write("错误：%s" % exc.message)
        if exc.hint:
            sys.stderr.write("\n提示：%s" % exc.hint)
        sys.stderr.write("\n")
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return 1


def _read_password(args) -> Optional[str]:
    if getattr(args, "password", None):
        return args.password
    if getattr(args, "password_stdin", False):
        line = sys.stdin.readline()
        return line.rstrip("\r\n")
    if getattr(args, "ask_pass", False):
        prompt = "密码"
        if getattr(args, "host", None):
            prompt = "%s@%s 的密码" % (getattr(args, "user", "?"), args.host)
        return getpass.getpass(prompt + "：")
    return None


def _print_session_human(info: Dict[str, Any]) -> None:
    print("会话 %s  模式%d  %s@%s:%s" % (
        info.get("session"),
        int(info.get("mode") or 0),
        info.get("user"),
        info.get("host"),
        info.get("port"),
    ))
    print("  当前目录 : %s" % info.get("cwd"))
    print("  允许根   : %s" % info.get("root"))


def _render_exec(payload: Dict[str, Any]) -> None:
    if payload.get("ok") is False:
        error = payload.get("error") or {}
        sys.stdout.write(payload.get("output") or "")
        sys.stdout.write("\n[错误] %s\n" % error.get("message", "未知错误"))
        if error.get("hint"):
            sys.stdout.write("[提示] %s\n" % error["hint"])
        return
    output = payload.get("output") or ""
    sys.stdout.write(output)
    if output and not output.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.write(
        "[exit=%s cwd=%s %dms%s]\n"
        % (
            payload.get("exit_code"),
            payload.get("cwd"),
            int(payload.get("duration_ms") or 0),
            " TIMEOUT" if payload.get("timed_out") else "",
        )
    )


def _render_list(payload: Dict[str, Any]) -> None:
    sessions = payload.get("sessions") or []
    if not sessions:
        print("（没有会话）")
        return
    print("%-16s %-18s %-5s %-6s %-8s %s" % ("SESSION", "HOST", "MODE", "LIVE", "USER", "CWD"))
    for item in sessions:
        print(
            "%-16s %-18s %-5s %-6s %-8s %s"
            % (
                item.get("session"),
                "%s:%s" % (item.get("host"), item.get("port", 22)),
                item.get("mode"),
                "yes" if item.get("connected") else "no",
                item.get("user"),
                item.get("cwd") or "-",
            )
        )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_open(args) -> int:
    password = _read_password(args)
    payload: Dict[str, Any] = {
        "host": args.host,
        "user": args.user,
        "mode": args.mode,
        "port": args.port,
        "session": args.session,
        "root": args.root,
        "identity": args.identity,
        "remember": not args.no_remember,
    }
    if password:
        payload["password"] = password
    if args.sudo_password:
        payload["sudo_password"] = args.sudo_password
    if not password and not args.identity and not daemon_running():
        # No daemon yet and nothing supplied: pull it from the local vault
        # inside the daemon (it will report PASSWORD_REQUIRED if absent).
        pass
    response = call("open", payload=payload, timeout=120)
    if response.get("ok"):
        response.setdefault("next", "rsh exec --session %s \"命令\" --json" % response.get("session"))
    return _emit(response, args.human, _print_session_human)


def cmd_exec(args) -> int:
    command = " ".join(args.command or []).strip()
    if command.startswith("-- "):
        command = command[3:]
    payload: Dict[str, Any] = {
        "command": command,
        "timeout": args.timeout,
        "max_output": args.max_output,
        "force": args.force,
    }
    if args.session:
        payload["session"] = args.session
    response = call("exec", payload=payload, timeout=float(args.timeout) + 40)
    return _emit(response, args.human, _render_exec)


def cmd_unlock(args) -> int:
    password = _read_password(args)
    payload: Dict[str, Any] = {"session": args.session}
    if password:
        payload["password"] = password
    response = call("unlock", payload=payload, timeout=90)
    return _emit(response, args.human, lambda p: print("已解锁" if p.get("ok") else "unlock 失败", p.get("output") or ""))


def cmd_mode(args) -> int:
    response = call("set_mode", payload={"session": args.session, "mode": args.mode, "root": args.root}, timeout=120)
    return _emit(response, args.human, _print_session_human)


def cmd_list(args) -> int:
    response = call("list")
    return _emit(response, args.human, _render_list)


def cmd_close(args) -> int:
    response = call("close", payload={"session": args.session})
    return _emit(response, args.human, lambda p: print("已关闭会话 %s" % p.get("session")))


def cmd_put(args) -> int:
    response = call("put", payload={"session": args.session, "local_path": args.local, "remote_path": args.remote}, timeout=600)
    return _emit(response, args.human, lambda p: print("已上传 %s -> %s（%s 字节）" % (args.local, p.get("remote_path"), p.get("bytes"))))


def cmd_get(args) -> int:
    response = call("get", payload={"session": args.session, "remote_path": args.remote, "local_path": args.local}, timeout=600)
    return _emit(response, args.human, lambda p: print("已下载 %s -> %s（%s 字节）" % (args.remote, p.get("local_path"), p.get("bytes"))))


def cmd_vault_set(args) -> int:
    from .vault import Vault

    password = _read_password(args)
    if not password:
        return _emit_error(RshError("需要 --password 或 --ask-pass", "PASSWORD_REQUIRED"), args.human)
    Vault().set(args.host, args.user, password, args.port)
    return _emit({"ok": True, "host": args.host, "user": args.user, "port": args.port, "saved": True}, args.human,
                 lambda p: print("已保存 %s@%s:%s 的密码" % (p["user"], p["host"], p["port"])))


def cmd_vault_list(args) -> int:
    from .vault import Vault

    entries = Vault().list()
    return _emit({"ok": True, "entries": entries, "count": len(entries)}, args.human,
                 lambda p: [print("%(user)s@%(host)s:%(port)s  %(scheme)s  %(updated)s" % item) for item in p["entries"]] or None)


def cmd_vault_rm(args) -> int:
    from .vault import Vault

    removed = Vault().remove(args.host, args.user, args.port)
    return _emit({"ok": True, "removed": removed}, args.human, lambda p: print("已删除" if p["removed"] else "未找到该条目"))


def cmd_daemon(args) -> int:
    if args.action == "start":
        state = ensure_daemon()
        return _emit({"ok": True, "running": True, "port": state.get("port"), "pid": state.get("pid")}, args.human,
                     lambda p: print("daemon 已在端口 %s 运行（pid %s）" % (p["port"], p["pid"])))
    if args.action == "stop":
        try:
            shutdown_daemon()
        except RshError:
            pass
        state = util.read_json(util.state_path(), {}) or {}
        pid = state.get("pid")
        if pid:
            try:
                os.kill(int(pid), 9)
            except OSError:
                pass
        try:
            os.unlink(util.state_path())
        except OSError:
            pass
        return _emit({"ok": True, "stopped": True}, args.human, lambda p: print("daemon 已停止"))
    if args.action in ("status", "restart"):
        if args.action == "restart":
            try:
                shutdown_daemon()
            except RshError:
                pass
            time.sleep(0.3)
            try:
                os.unlink(util.state_path())
            except OSError:
                pass
            ensure_daemon()
        running = daemon_running()
        state = util.read_json(util.state_path(), {}) or {}
        response = {"ok": True, "running": running}
        if running:
            response.update({k: state.get(k) for k in ("port", "pid", "version", "started")})
        return _emit(response, args.human,
                     lambda p: print("daemon 运行中：端口 %s pid %s" % (p.get("port"), p.get("pid")) if p["running"] else "daemon 未运行"))
    return _emit_error(RshError("未知 daemon 动作", "BAD_REQUEST"), args.human)


def cmd_doctor(args) -> int:
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("python", True, "%s (%s)" % (sys.version.split()[0], sys.executable))
    try:
        import paramiko

        add("paramiko", True, paramiko.__version__)
    except Exception as exc:
        add("paramiko", False, "未安装：%s（运行 install.ps1）" % exc)
    add("app_home", os.path.isdir(util.app_home()), util.app_home())
    from .vault import Vault

    entries = Vault().list()
    scheme = entries[0]["scheme"] if entries else "n/a"
    add("vault", True, "%d 条记录，加密方式 %s" % (len(entries), scheme))
    running = daemon_running()
    state = util.read_json(util.state_path(), {}) or {}
    add("daemon", running, ("端口 %s pid %s" % (state.get("port"), state.get("pid"))) if running else "未运行（首次调用会自动启动）")
    if args.host:
        import socket

        port = args.port or 22
        try:
            socket.create_connection((args.host, port), timeout=5).close()
            add("tcp:%s:%s" % (args.host, port), True, "端口可达")
        except OSError as exc:
            add("tcp:%s:%s" % (args.host, port), False, str(exc))
    ok = all(item["ok"] for item in checks if item["name"] != "daemon")
    payload = {"ok": ok, "checks": checks}
    if args.human:
        for item in checks:
            print("[%s] %-10s %s" % ("OK" if item["ok"] else "!!", item["name"], item["detail"]))
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return 0 if ok else 1


def cmd_mcp(args) -> int:
    from .mcp import main as mcp_main

    return mcp_main()


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rsh",
        description="给智能体用的持久 SSH 会话工具（4 种权限模式）",
    )
    parser.add_argument("--version", action="version", version="rsh %s" % __version__)
    sub = parser.add_subparsers(dest="cmd")

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="输出 JSON（默认）")
        p.add_argument("--human", action="store_true", help="输出人类可读文本")

    p = sub.add_parser("open", help="建立/复用持久 SSH 会话")
    p.add_argument("--host", required=True)
    p.add_argument("--user", required=True)
    p.add_argument("--mode", type=int, choices=[1, 2, 3, 4], required=True,
                   help="1=只读 2=工作目录内修改 3=全部但 sudo 需用户输入 4=完全权限")
    p.add_argument("--port", type=int, default=22)
    p.add_argument("--root", default=None, help="模式2 的工作目录（默认远端 HOME）")
    p.add_argument("--session", default=None, help="会话名（默认由 host 生成）")
    p.add_argument("--identity", default=None, help="SSH 私钥路径（可选，优先于密码）")
    p.add_argument("--password", default=None, help="SSH 密码（注意会出现在命令历史里）")
    p.add_argument("--password-stdin", action="store_true", help="从 stdin 读取密码")
    p.add_argument("--ask-pass", action="store_true", help="交互式输入密码")
    p.add_argument("--sudo-password", default=None, help="模式4 单独指定 sudo 密码（默认同 SSH 密码）")
    p.add_argument("--no-remember", action="store_true", help="不把密码写入本地保险库")
    p.add_argument("--timeout", type=float, default=30)
    add_common(p)
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("exec", help="在会话中执行命令（保持 cwd/env）")
    p.add_argument("--session", default=None)
    p.add_argument("--timeout", type=float, default=30)
    p.add_argument("--max-output", type=int, default=262144)
    p.add_argument("--force", action="store_true", help="模式3 下强制执行高危命令")
    p.add_argument("--json", action="store_true")
    p.add_argument("--human", action="store_true")
    p.add_argument("command", nargs=argparse.REMAINDER, help="要执行的命令（建议整体加引号）")
    p.set_defaults(func=cmd_exec)

    p = sub.add_parser("unlock", help="模式3：让用户手动输入 sudo 密码（15 分钟）")
    p.add_argument("--session", default=None)
    p.add_argument("--password", default=None)
    p.add_argument("--password-stdin", action="store_true")
    p.add_argument("--ask-pass", action="store_true")
    add_common(p)
    p.set_defaults(func=cmd_unlock)

    p = sub.add_parser("mode", aliases=["set-mode"], help="切换会话权限模式")
    p.add_argument("mode", type=int, choices=[1, 2, 3, 4])
    p.add_argument("--session", default=None)
    p.add_argument("--root", default=None)
    add_common(p)
    p.set_defaults(func=cmd_mode)

    p = sub.add_parser("list", aliases=["sessions"], help="列出会话")
    add_common(p)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("close", help="关闭会话")
    p.add_argument("--session", default=None)
    add_common(p)
    p.set_defaults(func=cmd_close)

    p = sub.add_parser("put", help="上传本地文件到远端（SFTP）")
    p.add_argument("local")
    p.add_argument("remote")
    p.add_argument("--session", default=None)
    add_common(p)
    p.set_defaults(func=cmd_put)

    p = sub.add_parser("get", help="下载远端文件到本地（SFTP）")
    p.add_argument("remote")
    p.add_argument("local")
    p.add_argument("--session", default=None)
    add_common(p)
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("vault", help="管理本地保存的 SSH 密码")
    vsub = p.add_subparsers(dest="vault_cmd")
    vp = vsub.add_parser("set", help="保存密码")
    vp.add_argument("--host", required=True)
    vp.add_argument("--user", required=True)
    vp.add_argument("--port", type=int, default=22)
    vp.add_argument("--password", default=None)
    vp.add_argument("--password-stdin", action="store_true")
    vp.add_argument("--ask-pass", action="store_true")
    add_common(vp)
    vp.set_defaults(func=cmd_vault_set)
    vp = vsub.add_parser("list", help="列出已保存条目")
    add_common(vp)
    vp.set_defaults(func=cmd_vault_list)
    vp = vsub.add_parser("rm", help="删除条目")
    vp.add_argument("--host", required=True)
    vp.add_argument("--user", required=True)
    vp.add_argument("--port", type=int, default=22)
    add_common(vp)
    vp.set_defaults(func=cmd_vault_rm)

    p = sub.add_parser("daemon", help="管理本地守护进程")
    p.add_argument("action", choices=["start", "stop", "status", "restart"])
    add_common(p)
    p.set_defaults(func=cmd_daemon)

    p = sub.add_parser("doctor", help="自检运行环境")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=22)
    add_common(p)
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("mcp", help="启动 MCP stdio 服务器（供支持 MCP 的客户端调用）")
    p.set_defaults(func=cmd_mcp)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    util.reconfigure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except RshError as exc:
        return _emit_error(exc, getattr(args, "human", False))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
