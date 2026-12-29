"""Interactive user launcher — the only way to start the rsh daemon.

Double-click ``启动rsh.cmd`` (or run ``rsh start`` in a terminal).  The user
picks a remembered device (or types the IP / port / username / password) and
chooses the permission mode; the daemon then runs **in the foreground of this
window** and prints every agent request as it happens.  Closing the window (or
Ctrl+C) disconnects SSH and stops the daemon.

Remembering a device is opt-in: after a successful connection the launcher asks
whether to save it, and the password is sealed with the Windows DPAPI in
``~/.rsh/devices.json``.  Declining keeps the original behaviour — credentials
live only in this process's memory and are never written to disk.
"""

from __future__ import annotations

import getpass
import os
import sys
import time
from typing import Any, Dict, List, Optional

from . import __version__, devices, redact, util
from . import client
from .daemon import Daemon
from .ssh_session import SessionError

MODE_MENU = """\
请选择权限模式（本次连接智能体的权限上限）：
  1 只读      只能查看（ls/cat/grep/ps/df/systemctl status...），不能修改、不能 sudo
  2 工作目录  命令随便跑，但写操作只能落在指定目录内，不能 cd 出去、不能 sudo
  3 受控      全部可做，但 sudo 需要你在自己的终端 rsh unlock 手动输密码
  4 完全      全部可做，sudo 密码自动输入（仅建议不重要的测试机）"""


def _prompt(label: str, default: Optional[str] = None, required: bool = True) -> str:
    suffix = " [%s]" % default if default else ""
    while True:
        try:
            value = input("%s%s：" % (label, suffix)).strip()
        except EOFError:
            value = ""
        if not value and default is not None:
            return default
        if value or not required:
            return value
        print("  这一项必填，请重新输入。")


def _prompt_password(saved_ok: bool = False) -> str:
    label = "密码（输入不回显%s）：" % ("，直接回车使用已保存密码" if saved_ok else "")
    while True:
        try:
            value = getpass.getpass(label)
        except EOFError:
            value = ""
        if value or saved_ok:
            return value
        print("  密码不能为空，请重新输入。")


def _prompt_mode(default: Optional[int] = None) -> int:
    print(MODE_MENU)
    while True:
        value = _prompt("权限模式 [1-4]", str(default) if default else None)
        if value in ("1", "2", "3", "4"):
            return int(value)
        print("  请输入 1、2、3 或 4。")


def _handle_existing_instance() -> bool:
    """Return True if it is OK to proceed (no instance, or user replaced it)."""
    if not client.daemon_running():
        return True
    try:
        status = client.daemon_status()
    except Exception:
        status = {}
    print("检测到已有 rsh 实例在运行（端口 %s，会话 %s）。" % (
        status.get("port"), ", ".join(status.get("sessions") or []) or "无"))
    choice = _prompt("输入 r 停止旧实例并重新启动，直接回车退出本窗口", default="", required=False)
    if choice.lower() != "r":
        return False
    try:
        client.shutdown_daemon()
    except Exception:
        pass
    for _ in range(50):
        if not client.daemon_running():
            break
        time.sleep(0.1)
    if client.daemon_running():
        state = util.read_json(util.state_path(), {}) or {}
        pid = state.get("pid")
        # Hard-kill only the pid that still answers the token-authenticated
        # ping with the same pid; a stale pid could belong to another program.
        live = client._ping(state, timeout=1.0) if state else None
        if live and pid and live.get("pid") == pid:
            try:
                os.kill(int(pid), 9)
            except OSError:
                pass
            time.sleep(0.3)
    if client.daemon_running():
        print("旧实例未能在请求后停止；请手动关闭旧的 rsh 启动器窗口后重试。")
        return False
    print("旧实例已停止。")
    return True


# -- saved devices ----------------------------------------------------------
def _print_saved(entries: List[Dict[str, Any]]) -> None:
    print("已保存的设备（密码用 Windows 凭据保护加密，只存在本机）：")
    for index, entry in enumerate(entries, 1):
        print("  %d) %s" % (index, devices.describe(entry)))


def _choose_saved(entries: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not entries:
        return None
    _print_saved(entries)
    while True:
        choice = _prompt(
            "输入序号连接已保存设备 / n 新建连接 / d 删除 / 直接回车=新建",
            default="", required=False,
        ).lower()
        if not choice or choice == "n":
            return None
        if choice == "d":
            target = _prompt("要删除的序号（直接回车取消）", default="", required=False)
            if target.isdigit() and 1 <= int(target) <= len(entries):
                removed = devices.remove_at(int(target) - 1)
                if removed:
                    print("已删除：%s" % devices.describe(removed))
                entries = devices.load()
                if not entries:
                    print("没有已保存的设备了。")
                    return None
                _print_saved(entries)
            elif target:
                print("  序号无效。")
            continue
        if choice.isdigit() and 1 <= int(choice) <= len(entries):
            return entries[int(choice) - 1]
        print("  请输入序号、n 或 d。")


def _collect(entry: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Collect connection details, reusing *entry* when the user picked one."""
    if entry:
        print("\n>> %s" % devices.describe(entry))
    defaults: Dict[str, str] = {
        "host": entry.get("host") if entry else "",
        "port": str(entry.get("port") or 22) if entry else "22",
        "user": entry.get("user") if entry else "",
    }
    saved_password = devices.password_of(entry) if entry else None
    if entry and not saved_password:
        print("  （这台设备的保存密码无法解密，请重新输入）")
    while True:
        if entry:
            print("  直接回车沿用：%s@%s:%s" % (defaults["user"], defaults["host"], defaults["port"]))
        host = _prompt("设备 IP / 主机名", defaults["host"])
        port_text = _prompt("SSH 端口", defaults["port"])
        try:
            port = int(port_text)
        except ValueError:
            print("  端口必须是数字，请重新输入。")
            continue
        user = _prompt("登录用户名", defaults["user"])
        password = _prompt_password(saved_ok=bool(saved_password))
        if not password and saved_password:
            password = saved_password
        if not password:
            print("  没有可用密码，请重新输入。")
            continue
        mode = _prompt_mode(entry.get("mode") if entry else None)
        root = None
        if mode == 2:
            root = _prompt(
                "模式2 工作目录（远端绝对路径，直接回车=远端 HOME）",
                default=(entry.get("root") or "") if entry else "", required=False,
            ) or None
        break
    return {"host": host, "port": port, "user": user, "password": password,
            "mode": mode, "root": root}


def _remember(entry: Optional[Dict[str, Any]], spec: Dict[str, Any]) -> None:
    """Persist (or refresh) the device record — only with the user's consent."""
    payload = {
        "host": spec["host"],
        "port": spec["port"],
        "user": spec["user"],
        "mode": spec["mode"],
        "root": spec.get("root"),
    }
    sealed = None
    has_password = bool(spec.get("password"))
    if has_password:
        try:
            sealed = util.seal_secret(spec["password"])
        except OSError as exc:
            print("警告：%s" % exc)
    if sealed is not None:
        payload["secret"] = sealed
    elif entry and entry.get("secret"):
        # DPAPI failed: keep the previously stored ciphertext instead of
        # wiping it with a plain-text fallback.
        payload["secret"] = entry.get("secret")
    if entry:
        payload["name"] = entry.get("name")
        devices.upsert(payload)
        print("已更新已保存设备：%s%s" % (devices.describe(payload),
                                     "" if sealed is not None or not has_password else "（密码未保存）"))
        return
    answer = _prompt("把这台设备保存下来，下次直接选序号？(y/N)", default="N", required=False)
    if answer.lower() not in ("y", "yes"):
        return
    name = _prompt("给这台设备起个名字", default="%s@%s" % (spec["user"], spec["host"]),
                   required=False) or None
    if name:
        payload["name"] = name
    devices.upsert(payload)
    print("已保存：%s%s" % (devices.describe(payload),
                       "（密码已用 Windows 凭据保护加密）" if sealed is not None else "（未保存密码）"))


# -- live audit -------------------------------------------------------------
def _console_approval(command: str, reason: str) -> bool:
    """Human approval for dangerous commands in the console launcher."""
    print("\n[高危命令审批] %s" % (reason or "该命令命中高危模式"))
    print(redact.redact_command(command, max_chars=1200))
    try:
        answer = input("允许执行本次？(y/N) ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("y", "yes")


def _make_reporter() -> Any:
    def report(line: str) -> None:
        print(line, flush=True)
        try:
            with open(util.log_path(), "a", encoding="utf-8") as fh:
                fh.write(line.replace("\n           ", " | ") + "\n")
        except OSError:
            pass

    return report


def _print_ready(info: Dict[str, Any]) -> None:
    print("=" * 60)
    print(" 已连接：%s@%s:%s" % (info.get("user"), info.get("host"), info.get("port")))
    print(" 会话名：%s    权限模式：%s" % (info.get("session"), info.get("mode")))
    print(" 工作根目录：%s" % (info.get("root") or info.get("home")))
    print("-" * 60)
    print(" 智能体现在可以执行：rsh exec \"命令\"  /  rsh list  /  rsh put  /  rsh get")
    print(" ★ 请保持本窗口打开：关闭窗口或按 Ctrl+C 会立即断开 SSH 并停止服务。")
    print(" ★ 下面会实时打印智能体的每一条命令；想追查可看 %s" % util.log_path())
    print(" ★ 密码只在本窗口内存里使用；只有你选了“保存设备”才会加密存到本机。")
    print("=" * 60)
    print("（服务运行中……等待智能体调用）")


def main() -> int:
    util.reconfigure_stdio()
    print("=" * 60)
    print(" rsh 远程 SSH 启动器  v%s" % __version__)
    print(" 本窗口打开期间，智能体才能使用 rsh；关闭窗口即断开并退出。")
    print("=" * 60)

    if not sys.stdin.isatty():
        print("错误：启动器必须在真实终端窗口中运行（请双击「启动rsh.cmd」）。")
        return 1

    try:
        if not _handle_existing_instance():
            return 0
    except KeyboardInterrupt:
        return 130

    saved = devices.load()
    try:
        entry = _choose_saved(saved)
    except KeyboardInterrupt:
        print("\n已取消。")
        return 130

    while True:
        try:
            spec = _collect(entry)
        except KeyboardInterrupt:
            print("\n已取消。")
            return 130

        print("\n正在连接 %s@%s:%s（模式%d）……" % (spec["user"], spec["host"], spec["port"], spec["mode"]))
        daemon = Daemon()
        daemon.on_event = _make_reporter()
        daemon.on_approval = _console_approval
        try:
            info = daemon._open(spec)
        except (client.RshError, SessionError) as exc:
            print("连接失败：%s" % exc)
            hint = getattr(exc, "hint", "")
            if hint:
                print("提示：%s" % hint)
            retry = _prompt("是否重新输入并重试？(Y/n)", default="Y", required=False)
            if retry.lower() in ("n", "no"):
                return 1
            continue
        except KeyboardInterrupt:
            print("\n已取消连接。")
            return 130
        except Exception as exc:  # pragma: no cover - defensive
            print("连接时发生未预期错误：%s" % exc)
            retry = _prompt("是否重试？(Y/n)", default="Y", required=False)
            if retry.lower() in ("n", "no"):
                return 1
            continue
        break

    # Ask whether to remember this device (an existing record is refreshed).
    try:
        _remember(entry, spec)
    except (OSError, KeyboardInterrupt) as exc:
        print("（保存设备信息失败：%s，本次连接不受影响）" % exc)
    spec["password"] = ""

    _print_ready(info)
    try:
        daemon.serve()
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在断开……")
    except OSError as exc:
        print("服务监听失败：%s" % exc)
        return 1
    print("已退出：SSH 已断开，守护进程已停止。下次使用请重新双击「启动rsh.cmd」。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
