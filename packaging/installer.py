"""rsh 图形安装程序（单文件 exe）。

打包时把已构建好的运行目录压进 ``payload/payload.zip``，运行时解压到
``%USERPROFILE%\\.rsh\\bin``，写启动批处理、加入用户 PATH、建桌面/开始菜单快捷方式。
同一个 exe 也负责检查已安装状态与卸载。
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import traceback
import zipfile
from tkinter import messagebox, scrolledtext, ttk
from typing import Any, Dict, List, Optional

APP_TITLE = "rsh 远程 SSH 工具"
HOME = os.path.join(os.path.expanduser("~"), ".rsh")
BIN = os.path.join(HOME, "bin")
CMD_FILES = {
    "rsh.cmd": '@echo off\r\n"%~dp0rsh.exe" %*\r\n',
    "rsh-gui.cmd": '@echo off\r\nstart "" "%~dp0rsh.exe" gui\r\n',
    "启动rsh.cmd": '@echo off\r\nstart "" "%~dp0rsh.exe" gui\r\n',
    "rsh-start.cmd": '@echo off\r\n"%~dp0rsh.exe" start --console\r\n',
    "rsh_mcp.cmd": '@echo off\r\n"%~dp0rsh.exe" mcp\r\n',
}
DATA_FILES = ("devices.json", "daemon.log", "daemon.log.1", "known_hosts",
              "vault.json", "sessions.json")
LEGACY_DIRS = ("app", "venv")

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
FONT = "Microsoft YaHei UI"
MONO = "Consolas"

BG = "#F2F4F8"
CARD = "#FFFFFF"
BORDER = "#E3E8EF"
TEXT = "#1F2937"
MUTED = "#6B7280"
ACCENT = "#2563EB"
ACCENT_DARK = "#1D4ED8"
ACCENT_SOFT = "#EFF4FF"


def _card(parent: tk.Widget) -> tk.Frame:
    return tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1, bd=0)


def _section(parent: tk.Widget, text: str) -> tk.Label:
    return tk.Label(parent, text=text, bg=CARD, fg=MUTED, font=(FONT, 9, "bold"), anchor="w")


def _check(parent: tk.Widget, text: str, variable: tk.BooleanVar) -> tk.Checkbutton:
    return tk.Checkbutton(parent, text=text, variable=variable, bg=CARD, fg=TEXT,
                          activebackground=CARD, activeforeground=TEXT,
                          selectcolor="#FFFFFF", bd=0, highlightthickness=0,
                          font=(FONT, 10), cursor="hand2", anchor="w")


def _flat_button(parent: tk.Widget, text: str, command, primary: bool = True) -> tk.Button:
    bg = ACCENT if primary else "#F1F4F9"
    fg = "#FFFFFF" if primary else TEXT
    return tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                     activebackground=ACCENT_DARK if primary else "#E5EAF2",
                     activeforeground="#FFFFFF" if primary else TEXT,
                     disabledforeground="#A6AEB9", relief="flat", bd=0,
                     padx=16, pady=7, font=(FONT, 10), cursor="hand2")



def payload_root() -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "payload")


def read_payload_version() -> str:
    try:
        with open(os.path.join(payload_root(), "version.txt"), "r", encoding="utf-8") as fh:
            return fh.read().strip() or "?"
    except OSError:
        return "?"


def installed_version() -> Optional[str]:
    path = os.path.join(HOME, "install.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("version")
    except (OSError, ValueError):
        return None


def run_hidden(args: List[str]) -> int:
    try:
        proc = subprocess.run(args, capture_output=True, text=True,
                              creationflags=CREATE_NO_WINDOW)
        return proc.returncode
    except OSError:
        return -1


def powershell(script: str) -> int:
    exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
    return run_hidden([exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script])


def powershell_encoded(script: str) -> int:
    """用 -EncodedCommand 执行，避免中文路径/引号在命令行上被吞掉。"""
    import base64

    exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
    payload = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return run_hidden([exe, "-NoProfile", "-ExecutionPolicy", "Bypass",
                       "-EncodedCommand", payload])


def user_path_entries() -> List[str]:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            value, _ = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value = ""
    return [part for part in (value or "").split(";") if part]


def set_user_path(entries: List[str]) -> None:
    import winreg

    value = ";".join(entries)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, value)
    powershell(
        "$sig='[DllImport(\"user32.dll\",SetLastError=true,CharSet=CharSet.Auto)]"
        "public static extern IntPtr SendMessageTimeout(IntPtr hWnd,uint Msg,UIntPtr wParam,"
        "string lParam,uint fuFlags,uint uTimeout,out UIntPtr lpdwResult);';"
        "$t=Add-Type -MemberDefinition $sig -Name NativeMethods -Namespace Win32 -PassThru;"
        "[UIntPtr]$r=[UIntPtr]::Zero;"
        "$t::SendMessageTimeout([IntPtr]0xffff,0x1A,[UIntPtr]::Zero,'Environment',2,3000,[ref]$r)|Out-Null"
    )


def make_shortcut(link_path: str, target: str, arguments: str, workdir: str) -> bool:
    script = (
        "$ErrorActionPreference='Stop';"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
        "$s.TargetPath='%s';$s.Arguments='%s';$s.WorkingDirectory='%s';"
        "$s.IconLocation='%s,0';"
        "$s.WindowStyle=7;$s.Description='rsh 远程 SSH 启动器';$s.Save()"
    ) % (link_path.replace("'", "''"), target.replace("'", "''"),
         arguments.replace("'", "''"), workdir.replace("'", "''"),
         target.replace("'", "''"))
    return powershell_encoded(script) == 0


def desktop_dir() -> str:
    """真实桌面目录（用户可能把桌面重定向到 D: 盘，不能假设 ~\\Desktop）。"""
    if os.name == "nt":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_DESKTOPDIRECTORY = 0x0010
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0:
                if buf.value:
                    return buf.value
        except Exception:
            pass
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _ = winreg.QueryValueEx(key, "Desktop")
            value = os.path.expandvars(value)
            if value:
                return value
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def start_menu_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs")


class Installer(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("rsh 安装程序  v%s" % read_payload_version())
        self.geometry("780x640")
        self.minsize(740, 600)
        self.configure(background=BG)
        self.payload_version = read_payload_version()
        self.busy = False

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=(FONT, 10), background=BG, foreground=TEXT)
        style.configure("TProgressbar", troughcolor="#E3E8EF", background=ACCENT,
                        bordercolor="#E3E8EF", lightcolor=ACCENT, darkcolor=ACCENT)

        self.var_desktop = tk.BooleanVar(value=True)
        self.var_path = tk.BooleanVar(value=True)
        self.var_clean_legacy = tk.BooleanVar(value=True)
        self.var_keep_data = tk.BooleanVar(value=True)
        self.var_status = tk.StringVar()
        self.q: "queue.Queue" = queue.Queue()

        self._build()
        self.refresh()
        self.after(80, self._pump)

    # -- UI ----------------------------------------------------------------
    def _build(self) -> None:
        self._build_header()

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=18, pady=(14, 0))

        # 安装位置
        target = _card(wrap)
        target.pack(fill="x")
        _section(target, "安装位置").pack(anchor="w", padx=16, pady=(12, 4))
        tk.Label(target, text=HOME, bg=CARD, fg=TEXT, font=(MONO, 10),
                 anchor="w").pack(fill="x", padx=16)
        self.status_label = tk.Label(target, textvariable=self.var_status, bg=CARD,
                                     fg=ACCENT, font=(FONT, 9), anchor="w")
        self.status_label.pack(fill="x", padx=16, pady=(4, 14))

        # 选项
        opts = _card(wrap)
        opts.pack(fill="x", pady=(12, 0))
        _section(opts, "安装选项").pack(anchor="w", padx=16, pady=(12, 6))
        for text, var in (
            ("在桌面创建「rsh 启动器」快捷方式", self.var_desktop),
            ("把安装目录加入用户 PATH（新开终端可直接运行 rsh）", self.var_path),
            ("清理旧的 Python 虚拟环境（升级时释放约 100 MB）", self.var_clean_legacy),
            ("卸载时保留已保存的设备与日志", self.var_keep_data),
        ):
            _check(opts, text, var).pack(anchor="w", padx=16)
        tk.Frame(opts, bg=CARD, height=12).pack(fill="x")

        # 操作栏
        bar = tk.Frame(wrap, bg=BG)
        bar.pack(fill="x", pady=(14, 0))
        self.btn_install = _flat_button(bar, "安装 / 升级", lambda: self.run(self.install))
        self.btn_install.pack(side="left")
        self.btn_uninstall = _flat_button(bar, "卸载", lambda: self.run(self.uninstall),
                                          primary=False)
        self.btn_uninstall.pack(side="left", padx=8)
        self.btn_open = _flat_button(bar, "打开启动器", self.open_launcher, primary=False)
        self.btn_open.pack(side="left")
        _flat_button(bar, "退出", self.destroy, primary=False).pack(side="right")

        self.progress = ttk.Progressbar(wrap, mode="indeterminate", length=200)
        self.progress.pack(fill="x", pady=(10, 0))

        # 日志
        log_card = _card(wrap)
        log_card.pack(fill="both", expand=True, pady=(12, 16))
        head = tk.Frame(log_card, bg=CARD)
        head.pack(fill="x", padx=16, pady=(10, 6))
        _section(head, "安装日志").pack(side="left")
        tk.Button(head, text="清空", command=self._clear_log, bg=CARD, fg=MUTED,
                  activebackground=CARD, activeforeground=ACCENT, relief="flat", bd=0,
                  font=(FONT, 9), cursor="hand2").pack(side="right")
        self.log = tk.Text(log_card, height=9, bg="#0F172A", fg="#CBD5E1",
                           insertbackground="#CBD5E1", relief="flat", bd=0,
                           font=(MONO, 9), padx=12, pady=10, wrap="word",
                           state="disabled")
        self.log.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.log.tag_configure("ok", foreground="#86EFAC")
        self.log.tag_configure("warn", foreground="#FCD34D")

    def _build_header(self) -> None:
        header = tk.Frame(self, bg=CARD)
        header.pack(fill="x")
        inner = tk.Frame(header, bg=CARD, padx=22, pady=14)
        inner.pack(fill="x")
        left = tk.Frame(inner, bg=CARD)
        left.pack(side="left")
        tk.Label(left, text=APP_TITLE, bg=CARD, fg=TEXT,
                 font=(FONT, 16, "bold")).pack(anchor="w")
        tk.Label(left, text="每次由你亲自拉起 · 智能体的每条命令实时可见 · 关窗即断开",
                 bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(3, 0))
        tk.Label(inner, text="安装包 v%s" % self.payload_version, bg=ACCENT_SOFT,
                 fg=ACCENT, font=(FONT, 9, "bold"), padx=10, pady=3).pack(side="right")
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def append(self, text: str) -> None:
        self.q.put(("log", text))

    def _append_now(self, text: str) -> None:
        tag = "ok" if text.startswith("——") else None
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh(self) -> None:
        version = installed_version()
        if os.path.exists(os.path.join(BIN, "rsh.exe")):
            self.var_status.set("已安装%s（安装包版本 v%s）" % (
                "，当前版本 %s" % version if version else "", self.payload_version))
            self.btn_install.configure(text="重新安装 / 升级")
            self.status_label.configure(fg="#15803D")
        else:
            self.var_status.set("尚未安装（安装包版本 v%s）" % self.payload_version)
            self.btn_install.configure(text="安装")
            self.status_label.configure(fg=ACCENT)

    # -- thread plumbing ---------------------------------------------------
    def run(self, action) -> None:
        if self.busy:
            return
        # Tk 变量只能在主线程读，先快照再交给后台线程
        self._opts = {
            "desktop": bool(self.var_desktop.get()),
            "path": bool(self.var_path.get()),
            "clean": bool(self.var_clean_legacy.get()),
            "keep": bool(self.var_keep_data.get()),
        }
        self.busy = True
        self.btn_install.configure(state="disabled")
        self.btn_uninstall.configure(state="disabled")
        self.progress.start(12)
        threading.Thread(target=self._worker, args=(action,), daemon=True).start()

    def _worker(self, action) -> None:
        try:
            action()
        except Exception as exc:  # pragma: no cover - defensive
            self.q.put(("log", "错误：%s\n%s" % (exc, traceback.format_exc())))
            self.q.put(("error", ("操作失败", str(exc))))
        finally:
            self.q.put(("done", None))

    def _pump(self) -> None:
        """主线程统一消费后台线程的消息（Tk 控件只能在主线程碰）。"""
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_now(payload)
                elif kind == "done":
                    self._done()
                elif kind == "info":
                    messagebox.showinfo(payload[0], payload[1])
                elif kind == "error":
                    messagebox.showerror(payload[0], payload[1])
        except queue.Empty:
            pass
        self.after(80, self._pump)

    def _done(self) -> None:
        self.busy = False
        self.progress.stop()
        self.btn_install.configure(state="normal")
        self.btn_uninstall.configure(state="normal")
        self.refresh()

    # -- install -----------------------------------------------------------
    def stop_running(self) -> None:
        """Stop the GUI/console host before replacing rsh.exe (Windows locks it)."""
        state = os.path.join(HOME, "daemon.json")
        try:
            with open(state, "r", encoding="utf-8") as fh:
                pid = int(json.load(fh).get("pid") or 0)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return
        if pid <= 0:
            return
        self.append("停止正在运行的 rsh（PID %s）…" % pid)
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        import time

        time.sleep(0.5)

    def install(self) -> None:
        self.append("—— 开始安装 %s v%s ——" % (APP_TITLE, self.payload_version))
        self.stop_running()
        os.makedirs(BIN, exist_ok=True)
        archive = os.path.join(payload_root(), "payload.zip")
        if not os.path.exists(archive):
            raise RuntimeError("安装包损坏：缺少 payload.zip")
        self.append("解压运行文件到 %s …" % HOME)
        os.makedirs(HOME, exist_ok=True)
        try:
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(HOME)
        except OSError as exc:
            raise RuntimeError(
                "写入 %s 失败：%s\n请先关闭 rsh 启动器和所有使用 rsh 的 MCP 客户端，再重新安装。"
                % (HOME, exc)
            )
        exe = os.path.join(BIN, "rsh.exe")
        if not os.path.exists(exe):
            raise RuntimeError("解压后没有找到 rsh.exe")

        self.append("写入启动脚本 …")
        for name, content in CMD_FILES.items():
            with open(os.path.join(BIN, name), "w", encoding="ascii", newline="") as fh:
                fh.write(content)

        self.append("复制说明文档 …")
        docs_dst = os.path.join(HOME, "docs")
        os.makedirs(docs_dst, exist_ok=True)
        docs_src = os.path.join(payload_root(), "docs")
        if os.path.isdir(docs_src):
            for name in os.listdir(docs_src):
                source = os.path.join(docs_src, name)
                if os.path.isfile(source):
                    shutil.copy2(source, os.path.join(docs_dst, name))

        if self._opts["path"]:
            entries = [e for e in user_path_entries() if os.path.normcase(e) != os.path.normcase(BIN)]
            entries.append(BIN)
            set_user_path(entries)
            self.append("已把 %s 加入用户 PATH（新开的终端生效）" % BIN)

        if self._opts["desktop"]:
            link = os.path.join(desktop_dir(), "rsh 启动器.lnk")
            if make_shortcut(link, exe, "gui", BIN):
                self.append("已创建桌面快捷方式：%s" % link)
            else:
                self.append("创建桌面快捷方式失败（可手动运行 %s）" % os.path.join(BIN, "启动rsh.cmd"))
            menu = os.path.join(start_menu_dir(), "rsh 远程 SSH")
            os.makedirs(menu, exist_ok=True)
            if make_shortcut(os.path.join(menu, "rsh 启动器.lnk"), exe, "gui", BIN):
                self.append("已创建开始菜单项：%s" % menu)

        if self._opts["clean"]:
            for name in LEGACY_DIRS:
                path = os.path.join(HOME, name)
                if os.path.isdir(path):
                    self.append("清理旧目录 %s …" % path)
                    shutil.rmtree(path, ignore_errors=True)

        with open(os.path.join(HOME, "install.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": self.payload_version, "installed_at": _now(),
                       "layout": "exe"}, fh, ensure_ascii=False, indent=2)

        self.append("自检：rsh.exe doctor")
        code = run_hidden([exe, "doctor", "--human"])
        self.append("doctor 退出码 %s" % code)
        self.append("—— 安装完成。双击桌面「rsh 启动器」即可使用 ——")
        self.q.put(("info", ("安装完成",
                             "rsh v%s 已安装到：\n%s\n\n双击桌面「rsh 启动器」（或 bin\\启动rsh.cmd）开始使用。"
                             % (self.payload_version, HOME))))

    # -- uninstall ---------------------------------------------------------
    def uninstall(self) -> None:
        if not messagebox.askyesno("卸载", "确定卸载 rsh 吗？\n将删除程序文件、快捷方式与 PATH 条目。\n"
                                           "（是否保留设备/日志由上面的选项决定）"):
            return
        self.append("—— 开始卸载 ——")
        self.stop_running()
        link = os.path.join(desktop_dir(), "rsh 启动器.lnk")
        for path in (link, os.path.join(start_menu_dir(), "rsh 远程 SSH")):
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            elif os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
        self.append("已删除快捷方式")

        entries = [e for e in user_path_entries() if os.path.normcase(e) != os.path.normcase(BIN)]
        set_user_path(entries)
        self.append("已从用户 PATH 移除安装目录")

        keep = self._opts["keep"]
        if os.path.isdir(HOME):
            for name in os.listdir(HOME):
                path = os.path.join(HOME, name)
                if keep and name in DATA_FILES:
                    continue
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    try:
                        os.remove(path)
                    except OSError as exc:
                        self.append("无法删除 %s：%s" % (path, exc))
        else:
            self.append("没有找到安装目录 %s（可能尚未安装）" % HOME)
        if keep:
            self.append("已保留：%s" % "、".join(DATA_FILES))
        try:
            os.rmdir(HOME)
        except OSError:
            pass
        self.append("—— 卸载完成 ——")
        self.q.put(("info", ("卸载完成", "rsh 已卸载。")))

    # -- misc --------------------------------------------------------------
    def open_launcher(self) -> None:
        exe = os.path.join(BIN, "rsh.exe")
        if not os.path.exists(exe):
            messagebox.showwarning("还没安装", "请先点击“安装 / 升级”。")
            return
        subprocess.Popen([exe, "gui"], cwd=BIN, close_fds=True)


def _now() -> str:
    import datetime

    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> int:
    app = Installer()
    app.append("安装包版本 v%s，目标目录 %s" % (read_payload_version(), HOME))
    if os.path.exists(os.path.join(BIN, "rsh.exe")):
        app.append("检测到已安装，可直接“重新安装 / 升级”。")
    else:
        app.append("点击“安装”开始。")
    app.mainloop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # pragma: no cover - windowed exe has no console
        try:
            with open(os.path.join(tempfile.gettempdir(), "rsh-installer-error.log"),
                      "a", encoding="utf-8") as fh:
                fh.write(traceback.format_exc() + "\n")
        finally:
            raise

