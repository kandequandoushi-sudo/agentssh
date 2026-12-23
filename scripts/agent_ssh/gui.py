"""Graphical launcher (Tkinter) for agentssh — card-style UI.

Double-click ``启动rsh.cmd`` → this window.  Pick a saved device on the left
(or fill in IP / user / password) and press **连接**; the daemon then runs in a
background thread of this process and every agent request is printed live in
the audit panel.  Closing the window disconnects SSH and stops the daemon.

The console launcher (``rsh start --console``) is kept as a fallback.
"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from . import __version__, client, devices, util
from .daemon import Daemon
from .form import parse_form
from .ssh_session import SessionError

# -- palette -----------------------------------------------------------------
BG = "#F2F4F8"
CARD = "#FFFFFF"
BORDER = "#E3E8EF"
TEXT = "#1F2937"
MUTED = "#6B7280"
ACCENT = "#2563EB"
ACCENT_DARK = "#1D4ED8"
ACCENT_SOFT = "#EFF4FF"
OK = "#15803D"
WARN = "#B45309"
ERR = "#B91C1C"

FONT = "Microsoft YaHei UI"
MONO = "Consolas"

MODE_SHORT = {1: "1 只读", 2: "2 工作目录", 3: "3 受控", 4: "4 完全"}
MODE_DESC = {
    1: "只读：只能查看（ls / cat / grep / ps / df …），不能修改文件、不能上传、不能 sudo。适合“帮我看看这台机器”。",
    2: "工作目录：命令随便跑，但写操作只能落在你指定的目录里，不能 cd 出去、不能 sudo。适合改某个项目。",
    3: "受控：所有命令都能跑，唯独 sudo 需要你在自己的终端执行 rsh unlock 手动输密码。日常运维推荐。",
    4: "完全：所有命令都能跑，sudo 密码由程序自动输入（仅当命令包含 sudo 段时，每条命令最多输入一次）。只建议用在测试机 / 虚拟机。",
}


# -- small widgets -----------------------------------------------------------
def card(parent: tk.Widget, **kwargs: Any) -> tk.Frame:
    frame = tk.Frame(parent, bg=CARD, highlightbackground=BORDER,
                     highlightthickness=1, bd=0, **kwargs)
    return frame


def section_title(parent: tk.Widget, text: str) -> tk.Label:
    return tk.Label(parent, text=text, bg=CARD, fg=MUTED, font=(FONT, 9, "bold"), anchor="w")


def flat_button(parent: tk.Widget, text: str, command, primary: bool = True,
                width: int = 0) -> tk.Button:
    bg = ACCENT if primary else "#F1F4F9"
    fg = "#FFFFFF" if primary else TEXT
    active_bg = ACCENT_DARK if primary else "#E5EAF2"
    active_fg = "#FFFFFF" if primary else TEXT
    return tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg,
        activebackground=active_bg, activeforeground=active_fg,
        disabledforeground="#A6AEB9", relief="flat", bd=0,
        padx=16, pady=7, width=width, cursor="hand2",
        font=(FONT, 10, "bold" if primary else "normal"),
    )


class LauncherApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.devices: List[Dict[str, Any]] = devices.load()
        self.current_index: Optional[int] = None
        self.daemon: Optional[Daemon] = None
        self.worker: Optional[threading.Thread] = None
        self.connected = False
        self.closing = False
        self.pending_spec: Optional[Dict[str, Any]] = None
        self.pending_remember = False
        self.pending_save_password = True
        self.pending_name = ""

        root.title("rsh 远程 SSH 启动器  v%s" % __version__)
        root.geometry("1060x780")
        root.minsize(940, 700)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._init_style()
        self._build()
        self.refresh_devices()
        self.root.after(120, self._pump)

    # -- theme -------------------------------------------------------------
    def _init_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=(FONT, 10), background=CARD, foreground=TEXT)
        style.configure("TEntry", fieldbackground="#FBFCFE", bordercolor=BORDER,
                        lightcolor=BORDER, darkcolor=BORDER, padding=5,
                        relief="flat")
        style.map("TEntry", bordercolor=[("focus", ACCENT)])
        style.configure("Treeview", background=CARD, fieldbackground=CARD,
                        foreground=TEXT, rowheight=30, borderwidth=0,
                        font=(FONT, 10))
        style.configure("Treeview.Heading", background="#F7F9FC", foreground=MUTED,
                        relief="flat", font=(FONT, 9, "bold"), padding=(6, 6))
        style.map("Treeview.Heading", background=[("active", "#F7F9FC")])
        style.map("Treeview", background=[("selected", "#E3EDFF")],
                  foreground=[("selected", ACCENT_DARK)])
        style.configure("TScrollbar", background="#DDE3EC", troughcolor=CARD,
                        bordercolor=CARD, arrowcolor=MUTED, relief="flat")
        style.configure("TCheckbutton", background=CARD, foreground=TEXT)
        style.map("TCheckbutton", background=[("active", CARD)])

    # -- layout ------------------------------------------------------------
    def _build(self) -> None:
        self.var_name = tk.StringVar()
        self.var_host = tk.StringVar()
        self.var_port = tk.StringVar(value="22")
        self.var_user = tk.StringVar()
        self.var_pass = tk.StringVar()
        self.var_root = tk.StringVar()
        self.var_mode = tk.IntVar(value=3)
        self.var_mode_desc = tk.StringVar(value=MODE_DESC[3])
        # Opt-in: neither "remember device" nor "save password" is pre-checked.
        self.var_remember = tk.BooleanVar(value=False)
        self.var_save_pass = tk.BooleanVar(value=False)

        self._build_header()

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(14, 0))
        body.columnconfigure(0, weight=0, minsize=392)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        self._build_device_panel(body)
        self._build_form_panel(body)
        self._build_log_panel()

        self.root.bind("<Return>", lambda _e: self.on_connect())

    def _build_header(self) -> None:
        header = tk.Frame(self.root, bg=CARD)
        header.pack(fill="x")
        inner = tk.Frame(header, bg=CARD, padx=22, pady=14)
        inner.pack(fill="x")
        left = tk.Frame(inner, bg=CARD)
        left.pack(side="left")
        tk.Label(left, text="rsh 远程 SSH 启动器", bg=CARD, fg=TEXT,
                 font=(FONT, 16, "bold")).pack(anchor="w")
        tk.Label(left, text="每次由你亲自连接 · 智能体的每条命令实时可见 · 关窗即断开",
                 bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(3, 0))
        tk.Label(inner, text="v%s" % __version__, bg=ACCENT_SOFT, fg=ACCENT,
                 font=(FONT, 9, "bold"), padx=10, pady=3).pack(side="right")
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")

    def _build_device_panel(self, parent: tk.Widget) -> None:
        panel = card(parent)
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        panel.rowconfigure(1, weight=1)
        panel.columnconfigure(0, weight=1)
        mine = tk.Frame(panel, bg=CARD, padx=14, pady=12)
        mine.grid(row=0, column=0, sticky="ew")
        tk.Label(mine, text="已保存设备", bg=CARD, fg=TEXT,
                 font=(FONT, 11, "bold")).pack(side="left")

        tree_wrap = tk.Frame(panel, bg=CARD, padx=14, pady=2)
        tree_wrap.grid(row=1, column=0, sticky="nsew")
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(tree_wrap, columns=("name", "target", "mode"),
                                 show="headings", style="Treeview", height=10)
        self.tree.heading("name", text="名称", anchor="w")
        self.tree.heading("target", text="地址", anchor="w")
        self.tree.heading("mode", text="模式", anchor="w")
        self.tree.column("name", width=104, anchor="w", stretch=True)
        self.tree.column("target", width=186, anchor="w", stretch=True)
        self.tree.column("mode", width=60, anchor="w", stretch=False)
        bar = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", self.on_select_device)
        self.tree.bind("<Double-1>", lambda _e: self.on_connect())

        foot = tk.Frame(panel, bg=CARD, padx=14, pady=12)
        foot.grid(row=2, column=0, sticky="ew")
        flat_button(foot, "＋ 新建", self.on_new, primary=False).pack(side="left")
        flat_button(foot, "删除", self.on_delete, primary=False).pack(side="left", padx=8)
        hint = tk.Label(panel, text="双击设备可直接连接；勾选“保存密码”后无需再输。",
                        bg=CARD, fg=MUTED, font=(FONT, 8), wraplength=300, justify="left")
        hint.grid(row=3, column=0, sticky="w", padx=14, pady=(0, 12))

    def _build_form_panel(self, parent: tk.Widget) -> None:
        panel = card(parent)
        panel.grid(row=0, column=1, sticky="nsew")
        panel.columnconfigure(0, weight=1)

        form = tk.Frame(panel, bg=CARD, padx=18, pady=14)
        form.grid(row=0, column=0, sticky="nsew")
        form.columnconfigure(0, weight=1)

        # 设备
        section_title(form, "设备").grid(row=0, column=0, sticky="w")
        fields = tk.Frame(form, bg=CARD)
        fields.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        fields.columnconfigure(1, weight=1)
        fields.columnconfigure(3, weight=0)
        self._field(fields, 0, 0, "名称（可选）", self.var_name)
        self._field(fields, 0, 2, "SSH 端口", self.var_port, narrow=True)
        self._field(fields, 1, 0, "设备 IP / 主机名", self.var_host, span=3)
        self._field(fields, 2, 0, "登录用户名", self.var_user, span=3)

        # 认证
        section_title(form, "认证").grid(row=2, column=0, sticky="w", pady=(14, 0))
        auth = tk.Frame(form, bg=CARD)
        auth.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        auth.columnconfigure(1, weight=1)
        tk.Label(auth, text="密码", bg=CARD, fg=TEXT, font=(FONT, 10), anchor="w",
                 width=13).grid(row=0, column=0, sticky="w")
        self.entry_pass = ttk.Entry(auth, textvariable=self.var_pass, show="*")
        self.entry_pass.grid(row=0, column=1, sticky="ew", padx=(4, 14))
        self._check(auth, "保存密码到本机（加密）", self.var_save_pass).grid(
            row=0, column=2, sticky="e")

        # 模式
        section_title(form, "权限模式（智能体本次的权限上限）").grid(row=4, column=0, sticky="w", pady=(14, 0))
        modes = tk.Frame(form, bg=CARD)
        modes.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        for index, value in enumerate((1, 2, 3, 4)):
            tk.Radiobutton(
                modes, text=MODE_SHORT[value], value=value, variable=self.var_mode,
                command=self.on_mode_change, bg=CARD, fg=TEXT, selectcolor="#FFFFFF",
                activebackground=CARD, activeforeground=ACCENT_DARK, bd=0,
                font=(FONT, 10), padx=2, cursor="hand2",
            ).grid(row=0, column=index, sticky="w", padx=(0, 18))
        tk.Label(form, textvariable=self.var_mode_desc, bg=CARD, fg=MUTED,
                 font=(FONT, 9), wraplength=520, justify="left").grid(
            row=6, column=0, sticky="w", pady=(4, 0))

        root_row = tk.Frame(form, bg=CARD)
        root_row.grid(row=7, column=0, sticky="ew", pady=(8, 0))
        root_row.columnconfigure(1, weight=1)
        tk.Label(root_row, text="模式2 工作目录", bg=CARD, fg=TEXT,
                 font=(FONT, 10), width=13, anchor="w").grid(row=0, column=0, sticky="w")
        self.entry_root = ttk.Entry(root_row, textvariable=self.var_root)
        self.entry_root.grid(row=0, column=1, sticky="ew")

        self._check(form, "记住这台设备（下次从左侧直接选）", self.var_remember).grid(
            row=8, column=0, sticky="w", pady=(10, 0))

        # action bar
        tk.Frame(panel, bg=BORDER, height=1).grid(row=1, column=0, sticky="ew")
        bar = tk.Frame(panel, bg=CARD, padx=18, pady=12)
        bar.grid(row=2, column=0, sticky="ew")
        self.btn_connect = flat_button(bar, "连接", self.on_connect, primary=True)
        self.btn_connect.pack(side="left")
        self.btn_stop = flat_button(bar, "断开并停止", self.on_disconnect, primary=False)
        self.btn_stop.configure(state="disabled")
        self.btn_stop.pack(side="left", padx=10)
        self.status = tk.StringVar(value="未连接：选择左侧设备，或填写信息后点“连接”")
        self.status_label = tk.Label(bar, textvariable=self.status, bg=CARD, fg=MUTED,
                                     font=(FONT, 9), anchor="w", justify="left")
        self.status_label.pack(side="left", padx=(14, 0), fill="x", expand=True)

        self.on_mode_change()

    def _field(self, parent: tk.Widget, row: int, column: int, label: str,
               variable: tk.StringVar, narrow: bool = False, span: int = 1) -> None:
        tk.Label(parent, text=label, bg=CARD, fg=TEXT, font=(FONT, 10),
                 anchor="w", width=13).grid(row=row, column=column, sticky="w", pady=4)
        entry = ttk.Entry(parent, textvariable=variable, width=10 if narrow else 24)
        if span > 1:
            entry.grid(row=row, column=column + 1, columnspan=span, sticky="ew",
                       padx=(4, 0), pady=4)
        else:
            entry.grid(row=row, column=column + 1, sticky="w" if narrow else "ew",
                       padx=(4, 16 if narrow else 0), pady=4)

    def _check(self, parent: tk.Widget, text: str, variable: tk.BooleanVar) -> tk.Checkbutton:
        return tk.Checkbutton(parent, text=text, variable=variable, bg=CARD, fg=TEXT,
                              activebackground=CARD, activeforeground=TEXT,
                              selectcolor="#FFFFFF", bd=0, highlightthickness=0,
                              font=(FONT, 10), cursor="hand2", anchor="w")

    def _build_log_panel(self) -> None:
        wrap = card(self.root)
        wrap.pack(fill="both", expand=True, padx=18, pady=(14, 16))
        head = tk.Frame(wrap, bg=CARD, padx=14, pady=10)
        head.pack(fill="x")
        tk.Label(head, text="智能体活动", bg=CARD, fg=TEXT,
                 font=(FONT, 11, "bold")).pack(side="left")
        tk.Label(head, text="实时审计 · 同时写入 %s" % util.log_path(), bg=CARD, fg=MUTED,
                 font=(FONT, 8)).pack(side="left", padx=10)
        tk.Button(head, text="清空", command=self.clear_log, bg=CARD, fg=MUTED,
                  activebackground=CARD, relief="flat", bd=0, cursor="hand2",
                  font=(FONT, 9)).pack(side="right")

        holder = tk.Frame(wrap, bg="#0F172A")
        holder.pack(fill="both", expand=True)
        self.log = tk.Text(holder, height=11, bg="#0F172A", fg="#DCE5F1",
                           insertbackground="#DCE5F1", relief="flat", bd=0,
                           font=(MONO, 9), padx=12, pady=10, wrap="word",
                           state="disabled")
        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.log.tag_configure("info", foreground="#93A4BC")
        self.log.tag_configure("ok", foreground="#7EE2A8")
        self.log.tag_configure("warn", foreground="#F5C26B")
        self.log.tag_configure("err", foreground="#FF9B9B")
        self.log.tag_configure("muted", foreground="#64748B")

        self.append_log("就绪。连接成功后，智能体的 exec / put / get 等操作会实时显示在这里。", "muted")

    # -- devices -----------------------------------------------------------
    def refresh_devices(self) -> None:
        self.devices = devices.load()
        for item in self.tree.get_children():
            self.tree.delete(item)
        for index, entry in enumerate(self.devices):
            name = entry.get("name") or "%s@%s" % (entry.get("user"), entry.get("host"))
            self.tree.insert("", "end", iid=str(index), values=(
                name, "%s@%s:%s" % (entry.get("user"), entry.get("host"),
                                    entry.get("port") or 22),
                "模式%s" % (entry.get("mode") or "-")))
        if not self.devices:
            self.tree.insert("", "end", iid="empty", values=("还没有保存的设备", "—", ""))

    def on_select_device(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        if not iid.isdigit() or int(iid) >= len(self.devices):
            return
        entry = self.devices[int(iid)]
        self.current_index = int(iid)
        self.var_name.set(entry.get("name") or "")
        self.var_host.set(entry.get("host") or "")
        self.var_port.set(str(entry.get("port") or 22))
        self.var_user.set(entry.get("user") or "")
        self.var_root.set(entry.get("root") or "")
        self.var_mode.set(int(entry.get("mode") or 4))
        has_secret = bool(devices.password_of(entry))
        self.var_pass.set("")
        self.var_save_pass.set(False)
        self.set_status("已选择 %s%s" % (
            entry.get("name") or entry.get("host"),
            "（密码已保存，留空即沿用）" if has_secret else "（需要输入密码）"), "info")
        self.on_mode_change()

    def on_new(self) -> None:
        self.current_index = None
        for item in self.tree.selection():
            self.tree.selection_remove(item)
        for var in (self.var_name, self.var_host, self.var_user, self.var_pass, self.var_root):
            var.set("")
        self.var_port.set("22")
        self.var_mode.set(3)
        self.var_remember.set(False)
        self.var_save_pass.set(False)
        self.set_status("新建连接：填写 IP / 用户名 / 密码后点“连接”", "info")
        self.on_mode_change()

    def on_delete(self) -> None:
        selection = self.tree.selection()
        if not selection or not selection[0].isdigit():
            messagebox.showinfo("删除设备", "先在左侧选中一台已保存的设备。")
            return
        index = int(selection[0])
        if index >= len(self.devices):
            return
        entry = self.devices[index]
        if not messagebox.askyesno("删除设备", "确定删除“%s”？\n（只删除本机保存的记录，不影响设备本身）"
                                   % (entry.get("name") or entry.get("host"))):
            return
        devices.remove_at(index)
        self.on_new()
        self.refresh_devices()
        self.set_status("已删除该设备记录。", "info")

    def on_mode_change(self) -> None:
        mode = int(self.var_mode.get())
        self.var_mode_desc.set(MODE_DESC.get(mode, ""))
        self.entry_root.configure(state="normal" if mode == 2 else "disabled")

    # -- logging -----------------------------------------------------------
    def _tag_for(self, text: str) -> str:
        if any(word in text for word in ("失败", "拒绝", "error", "错误", "失败")):
            return "err"
        if "退出码 0" in text or "成功" in text or "已连接" in text:
            return "ok"
        if any(word in text for word in ("超时", "截断", "已断开", "已删除")):
            return "warn"
        return "info"

    def append_log(self, text: str, tag: Optional[str] = None) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", tag or self._tag_for(text))
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def audit(self, line: str) -> None:
        self.queue.put(("log", line))
        try:
            util.rotate_log()
            with open(util.log_path(), "a", encoding="utf-8") as fh:
                fh.write(line.replace("\n           ", " | ") + "\n")
        except OSError:
            pass

    def set_status(self, text: str, level: str = "info") -> None:
        colors = {"info": MUTED, "ok": OK, "warn": WARN, "err": ERR}
        self.status.set(text)
        self.status_label.configure(fg=colors.get(level, MUTED))

    # -- connect / stop ----------------------------------------------------
    def on_connect(self) -> None:
        if self.connected or self.worker is not None:
            return
        values = {
            "host": self.var_host.get(), "port": self.var_port.get(),
            "user": self.var_user.get(), "password": self.var_pass.get(),
            "mode": self.var_mode.get(), "root": self.var_root.get(),
        }
        saved_secret = None
        if self.current_index is not None and 0 <= self.current_index < len(self.devices):
            entry = self.devices[self.current_index]
            # Only reuse the stored password while the form still points at
            # the very same target; editing host/user/port must not send the
            # old device's password to a different machine.
            try:
                form_port = int(values["port"] or 22)
            except (TypeError, ValueError):
                form_port = None
            same_target = (
                str(entry.get("host") or "").strip().lower() == values["host"].strip().lower()
                and str(entry.get("user") or "") == values["user"].strip()
                and (form_port is None or int(entry.get("port") or 22) == form_port)
            )
            if same_target:
                saved_secret = devices.password_of(entry)
        if not values["password"] and saved_secret:
            values["password"] = saved_secret
        try:
            spec = parse_form(values)
        except ValueError as exc:
            self.set_status(str(exc), "err")
            messagebox.showwarning("还不能连接", str(exc))
            return

        if client.daemon_running():
            if not messagebox.askyesno(
                    "已有实例在运行",
                    "检测到另一个 rsh 实例正在运行（可能是别的启动器窗口）。\n"
                    "要停止它并继续本次连接吗？"):
                return
            try:
                client.shutdown_daemon()
            except Exception:
                pass

        self.pending_spec = spec
        self.pending_remember = bool(self.var_remember.get())
        self.pending_save_password = bool(self.var_save_pass.get())
        self.pending_name = self.var_name.get().strip()

        self.set_status("正在连接 %s@%s:%s（模式%d）…" % (
            spec["user"], spec["host"], spec["port"], spec["mode"]), "info")
        self.btn_connect.configure(state="disabled")
        self.append_log("—— 正在连接 %s@%s:%s（模式%d）——" % (
            spec["user"], spec["host"], spec["port"], spec["mode"]), "warn")
        self.worker = threading.Thread(target=self._connect_worker, args=(spec,), daemon=True)
        self.worker.start()

    def _connect_worker(self, spec: Dict[str, Any]) -> None:
        daemon = Daemon()
        daemon.on_event = self.audit
        # Publish the handle before the (slow) SSH connect so closing the window
        # mid-connect still stops the daemon instead of orphaning it.
        self.daemon = daemon
        try:
            info = daemon._open(spec)
        except Exception as exc:  # RshError / SessionError / paramiko errors
            self.daemon = None
            self.queue.put(("error", exc))
            return
        if self.closing:
            daemon.stop_event.set()
        self.queue.put(("opened", info))
        try:
            daemon.serve()
        except OSError as exc:
            self.queue.put(("error", exc))
        finally:
            self.daemon = None
            self.queue.put(("stopped", None))

    def on_disconnect(self) -> None:
        if not self.connected:
            return
        self.set_status("正在断开…", "warn")
        self.btn_stop.configure(state="disabled")
        if self.daemon is not None:
            self.daemon.stop_event.set()

    def on_close(self) -> None:
        self.closing = True
        if self.daemon is not None:
            self.daemon.stop_event.set()
        if self.worker is not None:
            self.worker.join(timeout=5)
        self.root.destroy()

    # -- event pump --------------------------------------------------------
    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self.append_log(payload)
                elif kind == "opened":
                    self._on_opened(payload)
                elif kind == "error":
                    self._on_error(payload)
                elif kind == "stopped":
                    self._on_stopped()
        except queue.Empty:
            pass
        self.root.after(120, self._pump)

    def _on_opened(self, info: Dict[str, Any]) -> None:
        self.connected = True
        self.btn_connect.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.set_status("已连接 %s@%s:%s · 模式%s · 关闭窗口即断开" % (
            info.get("user"), info.get("host"), info.get("port"), info.get("mode")), "ok")
        self.append_log("已连接 %s@%s:%s · 模式%s · 会话 %s" % (
            info.get("user"), info.get("host"), info.get("port"),
            info.get("mode"), info.get("session")), "ok")
        self.append_log("智能体可执行：rsh exec \"命令\" / rsh list / rsh put / rsh get", "info")
        self._remember_device()

    def _remember_device(self) -> None:
        spec = self.pending_spec
        if not spec or not self.pending_remember:
            return
        payload: Dict[str, Any] = {
            "host": spec["host"], "port": spec["port"], "user": spec["user"],
            "mode": spec["mode"], "root": spec.get("root"),
        }
        if self.pending_name:
            payload["name"] = self.pending_name
        if self.pending_save_password:
            try:
                payload["secret"] = util.seal_secret(spec["password"])
            except OSError as exc:
                self.append_log("密码未保存：%s" % exc, "warn")
                self.pending_save_password = False
        try:
            devices.upsert(payload)
            self.refresh_devices()
            self.append_log("已记住设备 %s%s" % (
                payload.get("name") or "%s@%s" % (spec["user"], spec["host"]),
                "，密码已加密保存" if self.pending_save_password else "，未保存密码"), "info")
        except OSError as exc:
            self.append_log("保存设备失败：%s（本次连接不受影响）" % exc, "warn")
        spec["password"] = ""

    def _on_error(self, exc: BaseException) -> None:
        self.connected = False
        self.worker = None
        self.daemon = None
        hint = getattr(exc, "hint", "") or ""
        self.append_log("连接失败：%s" % exc, "err")
        if hint:
            self.append_log("提示：%s" % hint, "warn")
        self.set_status("连接失败：%s" % exc, "err")
        self.btn_connect.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        messagebox.showerror("连接失败", "连接失败：%s" % exc + (("\n\n" + hint) if hint else ""))

    def _on_stopped(self) -> None:
        was_connected = self.connected
        self.connected = False
        self.worker = None
        self.daemon = None
        self.btn_connect.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.set_status("未连接：SSH 已断开，守护进程已停止", "warn")
        if was_connected:
            self.append_log("已断开：SSH 连接关闭，守护进程停止", "warn")


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def main() -> int:
    util.reconfigure_stdio()
    _enable_dpi_awareness()
    try:
        root = tk.Tk()
    except Exception as exc:  # no Tk at all → fall back to the console launcher
        try:
            print("无法启动图形界面（%s），改用命令行启动器。" % exc)
        except Exception:
            pass
        if os.name == "nt":
            try:
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                get_hwnd = kernel32.GetConsoleWindow
                get_hwnd.argtypes = []
                get_hwnd.restype = wintypes.HWND
                show = user32.ShowWindow
                show.argtypes = [wintypes.HWND, ctypes.c_int]
                show.restype = wintypes.BOOL
                hwnd = get_hwnd()
                if hwnd:
                    show(hwnd, 5)  # SW_SHOW
            except Exception:
                pass
        from .launcher import main as console_main

        return console_main()
    LauncherApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    try:
        sys.exit(main())
    except Exception:  # pragma: no cover - launched with pythonw.exe
        try:
            with open(util.app_path("gui_error.log"), "a", encoding="utf-8") as fh:
                fh.write(traceback.format_exc() + "\n")
        finally:
            raise
