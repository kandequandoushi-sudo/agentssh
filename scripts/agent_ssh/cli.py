"""Command line interface (stdlib only).

Every command prints one JSON object by default so an agent can parse the result
reliably; ``--human`` switches to a readable rendering for people.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
import sys
import time
from typing import Any, Dict, List, Optional

from . import __version__, util
from .client import LAUNCH_HINT, RshError, _ping, call, daemon_running, shutdown_daemon


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _emit(payload: Dict[str, Any], human: bool = False, human_renderer=None) -> int:
    if human and human_renderer is not None:
        human_renderer(payload)
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    if payload.get("ok") is False:
        return 1
    exit_code = payload.get("exit_code")
    if isinstance(exit_code, int) and exit_code != 0:
        return 1
    return 0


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


def cmd_start(args) -> int:
    """Launcher.  GUI by default (double-click 启动rsh.cmd); --console for terminals."""
    if getattr(args, "console", False):
        from .launcher import main as launcher_main

        return launcher_main()
    from .gui import main as gui_main

    return gui_main()


def cmd_devices(args) -> int:
    """List / delete remembered devices (passwords stay DPAPI-encrypted)."""
    from . import devices

    if getattr(args, "delete", None) is not None:
        target = args.delete
        entries = devices.load()
        if str(target).isdigit() and 1 <= int(target) <= len(entries):
            removed = devices.remove_at(int(target) - 1)
            if removed:
                print("已删除：%s" % devices.describe(removed))
            return 0
        print("序号无效：%s（用 rsh devices 查看序号）" % target)
        return 2
    if getattr(args, "forget_all", False):
        count = devices.remove_all()
        print("已清空 %d 台设备的保存记录。" % count)
        return 0
    entries = devices.load()
    if not entries:
        print("没有已保存的设备。双击「启动rsh.cmd」连接成功后可选择保存。")
        return 0
    for index, entry in enumerate(entries, 1):
        print("%d) %s  (更新于 %s)" % (index, devices.describe(entry), entry.get("updated") or "-"))
    return 0


def cmd_open(args) -> int:
    # Sessions are created only by the user's launcher now.
    raise RshError(
        "会话只能由用户在启动器中创建，智能体不能自行 open",
        "USER_LAUNCH_REQUIRED",
        LAUNCH_HINT,
    )


def _read_text_source(path: str) -> str:
    try:
        with open(os.path.abspath(os.path.expanduser(path)), "rb") as fh:
            text = fh.read().decode("utf-8-sig")
    except OSError as exc:
        raise RshError("读取命令文件失败：%s" % exc, "LOCAL_FILE_MISSING")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_stdin_source() -> str:
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is not None:
        raw = buffer.read()
        return raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return sys.stdin.read().replace("\r\n", "\n").replace("\r", "\n")


def cmd_exec(args) -> int:
    if args.command_file and args.stdin_source:
        raise RshError("--file 与 --stdin 只能用一个", "BAD_REQUEST")
    parts = list(args.command or [])
    if args.command_file:
        if parts:
            raise RshError("使用 --file 时不要再在命令行传命令", "BAD_REQUEST")
        command = _read_text_source(args.command_file)
    elif args.stdin_source:
        if parts:
            raise RshError("使用 --stdin 时不要再在命令行传命令", "BAD_REQUEST")
        command = _read_stdin_source()
    else:
        if not parts:
            raise RshError("command 不能为空（或 --file/--stdin 内容为空）", "BAD_REQUEST")
        # One argument is treated as a complete shell line (quote it as a whole
        # to keep pipes/redirects).  Multiple arguments are re-quoted so each
        # argv element survives the remote shell unchanged.
        command = parts[0] if len(parts) == 1 else shlex.join(parts)
        command = command.strip()
        if command.startswith("-- "):
            command = command[3:]
    if not command.strip():
        raise RshError("command 不能为空（或 --file/--stdin 内容为空）", "BAD_REQUEST")
    if getattr(args, "force", False):
        raise RshError(
            "--force 已停用：高危命令必须由用户在启动器弹窗中批准",
            "APPROVAL_REQUIRED",
            "请让用户在启动器窗口确认，或让用户自己执行；智能体不能自行放行",
        )
    payload: Dict[str, Any] = {
        "command": command,
        "timeout": args.timeout,
        "max_output": args.max_output,
        "background": bool(getattr(args, "background", False)),
    }
    if args.session:
        payload["session"] = args.session
    response = call("exec", payload=payload, timeout=float(args.timeout) + 210)
    return _emit(response, args.human, _render_exec)


def _render_job(payload: Dict[str, Any]) -> None:
    if payload.get("ok") is False:
        print("后台任务失败：%s" % (payload.get("error") or {}).get("message"))
        return
    if "jobs" in payload:
        for item in payload["jobs"]:
            print("%s  %-9s  exit=%s  %s" % (
                item.get("job_id"), item.get("status"),
                item.get("exit_code"), item.get("command")))
    elif "output" in payload:
        print(payload["output"], end="")
    else:
        print("%s  %s  exit=%s  output=%sB" % (
            payload.get("job_id"), payload.get("status"),
            payload.get("exit_code"), payload.get("output_bytes")))


def cmd_job(args) -> int:
    payload: Dict[str, Any] = {"job_id": args.job_id}
    if args.action == "log":
        payload["offset"] = args.offset
        payload["limit"] = args.limit
    elif args.action == "wait":
        payload["timeout"] = args.timeout
    response = client.job(args.action, **payload)
    return _emit(response, args.human, _render_job)


def cmd_unlock(args) -> int:
    password = _read_password(args)
    payload: Dict[str, Any] = {"session": args.session}
    if password:
        payload["password"] = password
    response = call("unlock", payload=payload, timeout=90)
    return _emit(response, args.human, lambda p: print("已解锁" if p.get("ok") else "unlock 失败", p.get("output") or ""))


def cmd_mode(args) -> int:
    raise RshError(
        "权限模式由用户在启动器中选择，智能体不能自行切换",
        "USER_LAUNCH_REQUIRED",
        "如需更换模式，请用户关闭启动器窗口，重新双击「启动rsh.cmd」并选择新模式。",
    )


def cmd_list(args) -> int:
    response = call("list")
    return _emit(response, args.human, _render_list)


def cmd_close(args) -> int:
    response = call("close", payload={"session": args.session})
    return _emit(response, args.human, lambda p: print("已关闭会话 %s" % p.get("session")))


def _parse_file_mode(value) -> Optional[int]:
    if value is None or value == "":
        return None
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


def cmd_put(args) -> int:
    payload: Dict[str, Any] = {
        "session": args.session,
        "local_path": args.local,
        "remote_path": args.remote,
        "cwd": os.getcwd(),
        "recursive": bool(args.recursive),
    }
    mode = _parse_file_mode(args.mode)
    if mode is not None:
        payload["mode"] = mode
    response = call("put", payload=payload, timeout=600)

    def render(p: Dict[str, Any]) -> None:
        if p.get("recursive"):
            print("已上传目录 %s -> %s（%s 个文件，%s 字节）" % (
                args.local, p.get("remote_path"), p.get("count"), p.get("bytes")))
        else:
            print("已上传 %s -> %s（%s 字节）" % (args.local, p.get("remote_path"), p.get("bytes")))

    return _emit(response, args.human, render)


def cmd_get(args) -> int:
    payload = {
        "session": args.session,
        "remote_path": args.remote,
        "local_path": args.local,
        "cwd": os.getcwd(),
    }
    response = call("get", payload=payload, timeout=600)
    return _emit(response, args.human, lambda p: print("已下载 %s -> %s（%s 字节）" % (args.remote, p.get("local_path"), p.get("bytes"))))


def cmd_daemon(args) -> int:
    if args.action in ("start", "restart"):
        return _emit_error(
            RshError("守护进程只能由用户拉起，不能用 daemon %s 启动" % args.action,
                     "USER_LAUNCH_REQUIRED", LAUNCH_HINT),
            args.human,
        )
    if args.action == "stop":
        def still_running() -> bool:
            deadline = time.time() + 5.0
            while time.time() < deadline:
                if not daemon_running():
                    return False
                time.sleep(0.15)
            return daemon_running()

        state = util.read_json(util.state_path(), {}) or {}
        if daemon_running():
            try:
                shutdown_daemon()
            except RshError:
                pass
            if still_running():
                # Graceful shutdown failed.  Only force-kill a pid that still
                # answers our token-authenticated ping with the same pid, so a
                # stale/recycled pid in daemon.json can never kill an unrelated
                # process.
                live = _ping(state, timeout=1.0) if state else None
                pid = state.get("pid")
                if live and pid and live.get("pid") == pid:
                    try:
                        os.kill(int(pid), 9)
                    except OSError:
                        pass
                    deadline = time.time() + 2.0
                    while time.time() < deadline and daemon_running():
                        time.sleep(0.1)
        if daemon_running():
            return _emit({"ok": False, "stopped": False,
                          "error": "守护进程未响应优雅停止，且无法确认 pid 身份，未强行结束"},
                         args.human, lambda p: print("未能停止 daemon（未强行结束身份不明的进程）"))
        try:
            os.unlink(util.state_path())
        except OSError:
            pass
        return _emit({"ok": True, "stopped": True}, args.human, lambda p: print("daemon 已停止"))
    if args.action == "status":
        running = daemon_running()
        state = util.read_json(util.state_path(), {}) or {}
        response = {"ok": True, "running": running}
        if running:
            response.update({k: state.get(k) for k in ("port", "pid", "version", "started")})
        return _emit(response, args.human,
                     lambda p: print("daemon 运行中：端口 %s pid %s" % (p.get("port"), p.get("pid")) if p["running"]
                                   else "daemon 未运行（请用户双击「启动rsh.cmd」拉起）"))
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
        add("paramiko", False, "未安装：%s（运行 setup\\install.ps1）" % exc)
    add("app_home", os.path.isdir(util.app_home()), util.app_home())
    running = daemon_running()
    state = util.read_json(util.state_path(), {}) or {}
    add("daemon", running, ("端口 %s pid %s" % (state.get("port"), state.get("pid"))) if running
        else "未运行（请用户双击「启动rsh.cmd」或运行 rsh start 拉起）")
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
        description="给智能体用的持久 SSH 会话工具（4 种权限模式；守护进程须由用户双击启动器拉起）",
    )
    parser.add_argument("--version", action="version", version="rsh %s" % __version__)
    sub = parser.add_subparsers(dest="cmd")

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="输出 JSON（默认）")
        p.add_argument("--human", action="store_true", help="输出人类可读文本")

    p = sub.add_parser("start", help="【用户入口】打开启动器窗口：选设备/输 IP 密码/选权限模式")
    p.add_argument("--console", action="store_true", help="不用图形界面，在当前终端里交互拉起")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("devices", help="查看/删除启动器里保存过的设备（密码加密保存）")
    p.add_argument("--delete", default=None, metavar="序号", help="删除指定序号的设备记录")
    p.add_argument("--forget-all", action="store_true", help="清空全部设备记录")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("open", help="（已停用）会话改由用户启动器创建；此命令只会返回引导提示")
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
    p.add_argument("--timeout", type=float, default=30)
    add_common(p)
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("exec", help="在会话中执行命令（保持 cwd/env）")
    p.add_argument("--session", default=None)
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--max-output", type=int, default=262144)
    p.add_argument("--force", action="store_true", help="（已停用）高危命令必须由用户在启动器弹窗批准")
    p.add_argument("--background", action="store_true",
                   help="后台执行长命令，立即返回 job_id（用 rsh job status/log/wait/kill 查询）")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--file", dest="command_file", default=None, metavar="PATH",
                        help="从本地脚本文件读取命令（避免多层引号转义；CRLF 自动转 LF）")
    source.add_argument("--stdin", dest="stdin_source", action="store_true",
                        help="从标准输入读取命令")
    p.add_argument("--json", action="store_true")
    p.add_argument("--human", action="store_true")
    p.add_argument("command", nargs=argparse.REMAINDER, help="要执行的命令（建议整体加引号）")
    p.set_defaults(func=cmd_exec)

    p = sub.add_parser("unlock", help="模式3：用户在自己终端手动输入 sudo 密码（--ask-pass，15 分钟）")
    p.add_argument("--session", default=None)
    p.add_argument("--password", default=None)
    p.add_argument("--password-stdin", action="store_true")
    p.add_argument("--ask-pass", action="store_true")
    add_common(p)
    p.set_defaults(func=cmd_unlock)

    p = sub.add_parser("mode", aliases=["set-mode"], help="（已停用）模式由用户在启动器中选择；此命令只会返回引导提示")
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

    p = sub.add_parser("put", help="上传本地文件/目录到远端（SFTP）")
    p.add_argument("local")
    p.add_argument("remote")
    p.add_argument("--session", default=None)
    p.add_argument("-r", "--recursive", action="store_true", help="递归上传目录并保持相对结构")
    p.add_argument("--mode", default=None, help="远端文件权限（八进制，如 755）")
    add_common(p)
    p.set_defaults(func=cmd_put)

    p = sub.add_parser("get", help="下载远端文件到本地（SFTP）")
    p.add_argument("remote")
    p.add_argument("local")
    p.add_argument("--session", default=None)
    add_common(p)
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("job", help="后台任务管理：list / status / log / wait / kill")
    p.add_argument("action", choices=["list", "status", "log", "wait", "kill"])
    p.add_argument("job_id", nargs="?", default="", help="任务 ID（list 时省略）")
    p.add_argument("--offset", type=int, default=0, help="log 起始字节偏移")
    p.add_argument("--limit", type=int, default=262144, help="log 最大字节数")
    p.add_argument("--timeout", type=float, default=60, help="wait 等待秒数")
    add_common(p)
    p.set_defaults(func=cmd_job)

    p = sub.add_parser("daemon", help="查看/停止守护进程（启动请用 rsh start 或双击启动器）")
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
