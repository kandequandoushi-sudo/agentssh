"""Graphical launcher (Tkinter) for agentssh — glass-style UI.

Double-click ``启动rsh.cmd`` → this window.  Pick a saved device on the left
(or fill in IP / user / password) and press **连接**; the daemon then runs in a
background thread of this process and every agent request is printed live in
the audit panel.  Closing the window asks on first use whether to hide to the
system tray (keeping the daemon and SSH session alive) or quit and disconnect;
the choice is remembered and can be changed in the "⚙ 设置" page.

The window paints the wallpaper with a frosted-glass layout; the default
wallpaper is bundled in ``agent_ssh/assets`` and the "⚙ 设置" page lets the user
change it (stored in ``%USERPROFILE%\\.rsh\\ui.json`` + wallpapers/) and copy
the ready-to-use prompt for an agent, alongside a short usage guide.

The console launcher (``rsh start --console``) is kept as a fallback.
"""

from __future__ import annotations

import ctypes
import gc
import json
import os
import queue
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import traceback
from tkinter import filedialog, messagebox
from typing import Any, Dict, List, Optional, Tuple

try:  # Pillow is bundled in the packaged executables; optional for source runs
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk

    _PIL_OK = True
except Exception:  # pragma: no cover - exercised only on Pillow-less installs
    _PIL_OK = False

from . import __version__, client, devices, redact, util
try:  # tray is Windows-only (ctypes.wintypes); keep GUI importable elsewhere
    from . import tray
except Exception:  # pragma: no cover
    tray = None
from .daemon import Daemon
from .form import (
    DEFAULT_LEFT_RATIO, DEFAULT_RIGHT_RATIO,
    adjust_panel_ratio, compute_layout, parse_form,
)
from .ssh_session import SessionError  # noqa: F401  (kept for callers)

# -- palette -----------------------------------------------------------------
INK = "#173B38"
MUTED = "#5C7C76"
ACCENT = "#168779"
ACCENT_DARK = "#0E6B60"
ACCENT_SOFT = "#E4F5EF"
GOLD = "#C9A15B"
OK = "#16845F"
WARN = "#B37628"
ERR = "#B8484C"

FONT = "Microsoft YaHei UI"
MONO = "Consolas"

MODE_SHORT = {1: "1 只读", 2: "2 工作目录", 3: "3 受控", 4: "4 完全"}
MODE_DESC = {
    1: "只读：只能查看（ls / cat / grep / ps / df …），不能修改文件、不能上传、不能 sudo。适合“帮我看看这台机器”。",
    2: "工作目录：命令随便跑，但写操作只能落在你指定的目录里，不能 cd 出去、不能 sudo。适合改某个项目。",
    3: "受控：所有命令都能跑，唯独 sudo 需要你在自己的终端执行 rsh unlock 手动输密码。日常运维推荐。",
    4: "完全：所有命令都能跑，sudo 密码由程序自动输入（仅当命令包含 sudo 段时，每条命令最多输入一次）。只建议用在测试机 / 虚拟机。",
}
MODE_BADGE = {
    1: ("#E8F2FC", "#2C6BA8"),
    2: ("#FBF2E4", "#9A641C"),
    3: ("#E2F5EF", "#117A69"),
    4: ("#FCEBEC", "#AE444B"),
}

CLOSE_ASK = "ask"
CLOSE_TRAY = "tray"
CLOSE_QUIT = "quit"
CLOSE_BEHAVIORS = (CLOSE_ASK, CLOSE_TRAY, CLOSE_QUIT)
CLOSE_LABELS = {
    CLOSE_ASK: "每次询问",
    CLOSE_TRAY: "挂到托盘",
    CLOSE_QUIT: "直接退出",
}

def _rsh_command_hint() -> str:
    """Full path of rsh.cmd for the current install location (for the agent prompt)."""
    candidates: List[str] = []
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(base, "rsh.cmd"))
        candidates.append(os.path.join(base, "rsh.exe"))
    try:
        candidates.append(util.app_path("bin", "rsh.cmd"))
    except Exception:
        pass
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return r"C:\Program Files\rsh\rsh.cmd"


def build_agent_prompt() -> str:
    cmd_hint = _rsh_command_hint()
    return (
        "本机已安装 rsh（远程 SSH 执行器），请直接使用，不要重新安装。\n"
        "1. 先运行 `rsh list` 查看当前会话；如果提示找不到 rsh，可用完整路径："
        + cmd_hint + "。\n"
        "2. 如果返回 DAEMON_NOT_RUNNING（或没有会话），说明我还没在启动器里连接设备："
        "请提醒我双击「rsh 启动器」，输入 IP、用户名、密码，选好权限模式后点「连接」，"
        "并保持启动器运行（可挂到系统托盘后台，不要点「断开并停止」）。\n"
        "3. 连接就绪后，用 `rsh exec \"命令\"` 在远端持久会话中执行命令"
        "（默认 JSON 输出，判断 ok==true 且 exit_code==0）；"
        "传文件用 `rsh put 本地 远端`，下载用 `rsh get 远端 本地`。\n"
        "4. 会话由我在启动器里创建：你不能自行启动守护进程、切换权限模式或读取密码；"
        "遇到 USER_LAUNCH_REQUIRED / POLICY_DENIED 请提示我在启动器里处理；"
        "遇到 SUDO_PASSWORD_REQUIRED 请让我在自己的终端运行 `rsh unlock --ask-pass` 后重试。"
    )

# -- small pure helpers ------------------------------------------------------
def _asset_path(rel: str) -> str:
    """Locate a bundled asset in source runs and in PyInstaller onefile runs."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    candidates: List[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "agent_ssh", *parts))
        candidates.append(os.path.join(meipass, *parts))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return candidates[-1]


def _elide(text: str, max_chars: int) -> str:
    text = " ".join(str(text).split())
    if max_chars <= 1:
        return text
    return text if len(text) <= max_chars else text[: max_chars - 1] + "…"


def _round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float,
                radius: float, **kwargs: Any) -> int:
    r = max(0.0, min(float(radius), abs(x2 - x1) / 2.0, abs(y2 - y1) / 2.0))
    points = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=8, **kwargs)


def _rounded_mask(size: Tuple[int, int], radius: int) -> "Image.Image":
    width, height = max(1, int(size[0])), max(1, int(size[1]))
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width - 1, height - 1), radius=radius, fill=255)
    return mask


def _open_image(path: str) -> Optional["Image.Image"]:
    """Load a wallpaper as RGB, honouring EXIF rotation and alpha transparency."""
    if not _PIL_OK:
        return None
    try:
        with Image.open(path) as im:
            try:
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            if getattr(im, "is_animated", False):
                try:
                    im.seek(0)
                except Exception:
                    pass
            has_alpha = im.mode in ("RGBA", "LA") or "transparency" in im.info
            if has_alpha:
                rgba = im.convert("RGBA")
                background = Image.new("RGBA", rgba.size, (10, 35, 34, 255))
                rgb = Image.alpha_composite(background, rgba).convert("RGB")
            else:
                rgb = im.convert("RGB")
            if max(rgb.size) > 3840:
                rgb.thumbnail((3840, 3840), Image.LANCZOS)
            return rgb.copy()
    except Exception:
        return None


class ScaledCanvas(tk.Canvas):
    """Canvas that takes virtual (unscaled) coordinates and maps them to pixels.

    The whole launcher is laid out on a ~1220x850 virtual canvas; when the
    window grows (e.g. maximized on a 2560x1600 display) the UI scale is
    raised so panels, controls and fonts grow together instead of leaving
    tiny sidebars around a giant wallpaper.
    """

    def __init__(self, master: tk.Misc, scale: float = 1.0, **kwargs: Any) -> None:
        super().__init__(master, **kwargs)
        self.ui_scale = float(scale)

    def set_ui_scale(self, scale: float) -> None:
        self.ui_scale = max(0.1, float(scale))

    def _pt(self, value: float) -> float:
        return float(value) * self.ui_scale

    def _coord_args(self, args: tuple) -> List[float]:
        out: List[float] = []

        def add(value: Any) -> None:
            if isinstance(value, (list, tuple)):
                for item in value:
                    add(item)
            else:
                out.append(float(value) * self.ui_scale)

        for arg in args:
            add(arg)
        return out

    def _scaled_font(self, font: Any) -> Any:
        if not font or isinstance(font, str):
            return font
        try:
            family, size = font[0], font[1]
            style = tuple(font[2:])
        except (TypeError, IndexError):
            return font
        if not isinstance(size, (int, float)):
            return font
        if size > 0:  # points -> pixel size (negative = pixels in Tk)
            px = max(6, int(round(float(size) * 96.0 / 72.0 * self.ui_scale)))
        elif size < 0:
            px = max(6, int(round(float(-size) * self.ui_scale)))
        else:
            return font
        return (family, -px) + style

    def _scale_kwargs(self, kwargs: Dict[str, Any], text: bool = False) -> Dict[str, Any]:
        kw = dict(kwargs)
        if kw.get("font") is not None:
            kw["font"] = self._scaled_font(kw["font"])
        if kw.get("width") is not None:
            if text:
                kw["width"] = max(1, int(round(float(kw["width"]) * self.ui_scale)))
            else:
                kw["width"] = max(1, int(round(float(kw["width"]) * self.ui_scale)))
        return kw

    def create_text(self, x: float, y: float, **kwargs: Any) -> int:  # type: ignore[override]
        return super().create_text(self._pt(x), self._pt(y),
                                   **self._scale_kwargs(kwargs, text=True))

    def create_polygon(self, *args: Any, **kwargs: Any) -> int:  # type: ignore[override]
        coords = self._coord_args(args)
        return super().create_polygon(*coords, **self._scale_kwargs(kwargs))

    def create_line(self, *args: Any, **kwargs: Any) -> int:  # type: ignore[override]
        coords = self._coord_args(args)
        return super().create_line(*coords, **self._scale_kwargs(kwargs))

    def create_rectangle(self, *args: Any, **kwargs: Any) -> int:  # type: ignore[override]
        coords = self._coord_args(args)
        return super().create_rectangle(*coords, **self._scale_kwargs(kwargs))

    def create_oval(self, *args: Any, **kwargs: Any) -> int:  # type: ignore[override]
        coords = self._coord_args(args)
        return super().create_oval(*coords, **self._scale_kwargs(kwargs))

    def create_window(self, x: float, y: float, **kwargs: Any) -> int:  # type: ignore[override]
        return super().create_window(self._pt(x), self._pt(y), **kwargs)

    def create_image(self, x: float, y: float, **kwargs: Any) -> int:  # type: ignore[override]
        return super().create_image(self._pt(x), self._pt(y), **kwargs)

    def coords(self, item: Any, *args: Any) -> Any:  # type: ignore[override]
        if args:
            return super().coords(item, *self._coord_args(args))
        return super().coords(item)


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

        self.connect_enabled = True
        self.stop_enabled = False
        self.status_text = "未连接：选择左侧设备，或填写信息后点“连接”"
        self.status_level = "info"
        self.focus_key: Optional[str] = None
        self.device_scroll = 0
        self._show_pass = False

        self._seq = 0
        self._scale = 1.0
        self._layout: Optional[Dict[str, Any]] = None
        self._canvas_size: Tuple[int, int] = (0, 0)
        self._ui_size: Tuple[int, int] = (0, 0)
        self._resize_job: Optional[str] = None
        self._split_job: Optional[str] = None
        self._quality_job: Optional[str] = None
        self._applied_widget_scale = 0.0
        # Background caches: wallpaper base (PIL + Tk photo) and last full frame.
        self._bg_base_key: Optional[tuple] = None
        self._bg_base_cache: Optional["Image.Image"] = None
        self._bg_base_photo: Optional["ImageTk.PhotoImage"] = None
        self._bg_base_photo_key: Optional[tuple] = None
        self._bg_final: Optional[tuple] = None
        self._pending_size: Optional[Tuple[int, int]] = None
        self._bg_photo: Optional["ImageTk.PhotoImage"] = None
        self._toast_msg: Optional[str] = None
        self._toast_serial = 0
        self._view = "main"
        self._settings_preview_photo: Optional["ImageTk.PhotoImage"] = None
        self._entry_windows: Dict[str, int] = {}
        self.entries: Dict[str, tk.Entry] = {}
        self._log_window: int = 0
        self._fonts: Dict[tuple, "tkfont.Font"] = {}

        self._ui_settings = self._read_ui_settings()
        self._panel_left_ratio, self._panel_right_ratio = self._read_panel_ratios()
        self._drag_split: Optional[str] = None
        self._hover_split: Optional[str] = None
        self._close_behavior = self._read_close_behavior()
        self._tray: Optional[Any] = None
        self._approval_done: Optional[threading.Event] = None
        self.audit_records: List[Dict[str, Any]] = []
        self._wallpaper_custom = False
        self._wallpaper_path = _asset_path("assets/wallpaper.jpg")
        self._wallpaper_pil: Optional["Image.Image"] = None
        self._load_initial_wallpaper()

        root.title("rsh 远程 SSH 启动器  v%s" % __version__)
        try:
            icon_path = _asset_path("assets/rsh.ico")
            if os.path.isfile(icon_path):
                root.iconbitmap(icon_path)
                root.iconbitmap(default=icon_path)
        except Exception:
            pass
        root.geometry("1220x850")
        root.minsize(900, 820)
        root.configure(bg="#0B2423")
        root.protocol("WM_DELETE_WINDOW", self.on_request_close)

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

        self.canvas = ScaledCanvas(root, scale=1.0, bg="#0B2423", highlightthickness=0,
                                   bd=0, relief="flat")
        self.canvas.pack(fill="both", expand=True)
        self._build_widgets()
        self._bind_events()
        self.root.update_idletasks()
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w < 200 or h < 200:
            w, h = 1220, 850
        self._apply_canvas_size(w, h)
        self.root.after(120, self._pump)

    # -- wallpaper settings -------------------------------------------------
    def _read_ui_settings(self) -> Dict[str, Any]:
        data = util.read_json(util.app_path("ui.json"), {})
        return dict(data) if isinstance(data, dict) else {}

    def _read_panel_ratios(self) -> Tuple[float, float]:
        def valid(value) -> Optional[float]:
            try:
                num = float(value)
            except (TypeError, ValueError):
                return None
            return num if 0.15 <= num <= 0.55 else None

        left = valid(self._ui_settings.get("panel_left_ratio"))
        right = valid(self._ui_settings.get("panel_right_ratio"))
        return (left if left is not None else DEFAULT_LEFT_RATIO,
                right if right is not None else DEFAULT_RIGHT_RATIO)

    def _save_panel_ratios(self) -> None:
        try:
            self._ui_settings = self._read_ui_settings()
            self._ui_settings["panel_left_ratio"] = round(self._panel_left_ratio, 4)
            self._ui_settings["panel_right_ratio"] = round(self._panel_right_ratio, 4)
            util.write_json(util.app_path("ui.json"), self._ui_settings, private=False)
        except Exception as exc:
            self.append_log("保存面板宽度失败：%s" % exc, "warn")

    def _read_close_behavior(self) -> str:
        value = self._ui_settings.get("close_behavior")
        return value if value in CLOSE_BEHAVIORS else CLOSE_ASK

    def _set_close_behavior(self, behavior: str, redraw: bool = True) -> None:
        if behavior not in CLOSE_BEHAVIORS:
            return
        self._close_behavior = behavior
        try:
            self._ui_settings = self._read_ui_settings()
            self._ui_settings["close_behavior"] = behavior
            util.write_json(util.app_path("ui.json"), self._ui_settings, private=False)
        except Exception as exc:
            self.append_log("保存关闭方式失败：%s" % exc, "warn")
        if redraw and not self.closing and self._layout is not None:
            self._redraw_ui()
            self._position_widgets()

    def _ask_close_behavior(self) -> Optional[str]:
        """First close: ask whether to hide to tray or quit, then remember it."""
        result: List[Optional[str]] = [None]
        dlg = tk.Toplevel(self.root)
        dlg.title("关闭 rsh 启动器")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.configure(bg="#F4FBF8")
        try:
            dlg.iconbitmap(_asset_path("assets/rsh.ico"))
        except Exception:
            pass
        frame = tk.Frame(dlg, bg="#F4FBF8", padx=22, pady=18)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="关闭窗口时怎么做？", bg="#F4FBF8", fg=INK,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(frame, text=(
            "挂到托盘：窗口隐藏，SSH 会话与守护进程继续运行，智能体仍可执行命令。\n"
            "直接退出：断开 SSH 并停止守护进程，智能体将无法继续操作。\n\n"
            "选择后会记住，之后可在「⚙ 设置」里随时修改。"
        ), bg="#F4FBF8", fg=MUTED, font=(FONT, 9), justify="left",
           anchor="w").pack(anchor="w", pady=(8, 14))

        def choose(behavior: str) -> None:
            result[0] = behavior
            dlg.destroy()

        row = tk.Frame(frame, bg="#F4FBF8")
        row.pack(fill="x")
        tk.Button(row, text="挂到托盘后台运行", command=lambda: choose(CLOSE_TRAY),
                  bg=ACCENT, fg="#FFFFFF", activebackground=ACCENT_DARK,
                  activeforeground="#FFFFFF", relief="flat", bd=0,
                  font=(FONT, 9, "bold"), padx=14, pady=8,
                  cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(row, text="直接退出", command=lambda: choose(CLOSE_QUIT),
                  bg="#F1F9F6", fg="#2E554D", activebackground="#DFF1EB",
                  relief="flat", bd=0, font=(FONT, 9, "bold"), padx=14, pady=8,
                  cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(row, text="取消", command=dlg.destroy, bg="#F1F9F6",
                  fg=MUTED, relief="flat", bd=0, font=(FONT, 9), padx=12,
                  pady=8, cursor="hand2").pack(side="left")

        dlg.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dlg.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dlg.winfo_height()) // 2
        dlg.geometry("+%d+%d" % (max(0, x), max(0, y)))
        dlg.grab_set()
        dlg.focus_force()
        try:
            self.root.wait_window(dlg)
        except Exception:
            pass
        return result[0]

    def _request_approval(self, command: str, reason: str) -> bool:
        """Called on the daemon thread; asks the user via the Tk main loop."""
        result = {"approved": False}
        done = threading.Event()
        self._approval_done = done
        self.queue.put(("approval", (command, reason, result, done)))
        try:
            done.wait(timeout=180)
        except Exception:
            return False
        finally:
            if self._approval_done is done:
                self._approval_done = None
        return bool(result["approved"])

    def _show_approval_dialog(self, command: str, reason: str, result: Dict[str, Any],
                              done: threading.Event) -> None:
        if self.closing:
            done.set()
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("高危命令审批")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.configure(bg="#FFF8F5")
        try:
            dlg.iconbitmap(_asset_path("assets/rsh.ico"))
        except Exception:
            pass
        frame = tk.Frame(dlg, bg="#FFF8F5", padx=20, pady=16)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="⚠ 智能体请求执行高危命令", bg="#FFF8F5", fg=ERR,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(frame, text=reason or "该命令命中高危模式，需要你亲自确认。",
                 bg="#FFF8F5", fg=MUTED, font=(FONT, 9), justify="left",
                 anchor="w").pack(anchor="w", pady=(8, 6))
        box = tk.Text(frame, height=5, width=66, bg="#0A2223", fg="#E6F5F0",
                      font=(MONO, 9), relief="flat", bd=0, wrap="word")
        box.insert("1.0", redact.redact_command(command, max_chars=1200))
        box.configure(state="disabled")
        box.pack(fill="both", pady=(0, 10))
        tk.Label(frame, text="仅批准这一条命令；拒绝后智能体不能自行用 --force 绕过。",
                 bg="#FFF8F5", fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(0, 12))

        def choose(approved: bool) -> None:
            result["approved"] = approved
            try:
                dlg.destroy()
            except Exception:
                pass
            done.set()

        row = tk.Frame(frame, bg="#FFF8F5")
        row.pack(fill="x")
        tk.Button(row, text="允许执行本次", command=lambda: choose(True),
                  bg=ERR, fg="#FFFFFF", activebackground="#9E3A3E",
                  relief="flat", bd=0, font=(FONT, 9, "bold"), padx=14, pady=8,
                  cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(row, text="拒绝", command=lambda: choose(False),
                  bg="#F1F9F6", fg="#2E554D", relief="flat", bd=0,
                  font=(FONT, 9, "bold"), padx=16, pady=8,
                  cursor="hand2").pack(side="left")
        dlg.protocol("WM_DELETE_WINDOW", lambda: choose(False))
        dlg.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dlg.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dlg.winfo_height()) // 2
        dlg.geometry("+%d+%d" % (max(0, x), max(0, y)))
        dlg.grab_set()
        dlg.focus_force()
        self.append_log("等待用户批准高危命令：%s" % redact.redact_command(command, 120), "warn")

    def _on_audit(self, record: Dict[str, Any]) -> None:
        self.audit_records.append(record)
        if len(self.audit_records) > 2000:
            del self.audit_records[:len(self.audit_records) - 2000]

    def export_audit_jsonl(self) -> None:
        if not self.audit_records:
            self._show_toast("暂无可导出的审计记录")
            return
        path = filedialog.asksaveasfilename(
            parent=self.root, title="导出审计日志（JSONL）",
            defaultextension=".jsonl", initialfile="rsh-audit.jsonl",
            filetypes=[("JSONL 审计日志", "*.jsonl"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                for rec in self.audit_records:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception as exc:
            messagebox.showerror("导出失败", "无法写入审计文件：%s" % exc)
            return
        self._show_toast("已导出 %d 条审计记录" % len(self.audit_records))

    def _ask_busy_close(self) -> Optional[str]:
        """Second confirmation when quitting while an agent command is running."""
        result: List[Optional[str]] = [None]
        dlg = tk.Toplevel(self.root)
        dlg.title("命令正在运行")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.configure(bg="#F4FBF8")
        try:
            dlg.iconbitmap(_asset_path("assets/rsh.ico"))
        except Exception:
            pass
        frame = tk.Frame(dlg, bg="#F4FBF8", padx=22, pady=18)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="智能体命令正在执行", bg="#F4FBF8", fg=INK,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(frame, text=(
            "现在直接退出会立刻中断正在运行的命令。\n"
            "建议挂到托盘后台运行，等命令结束后再退出。"
        ), bg="#F4FBF8", fg=MUTED, font=(FONT, 9), justify="left",
           anchor="w").pack(anchor="w", pady=(8, 14))

        def choose(behavior: Optional[str]) -> None:
            result[0] = behavior
            dlg.destroy()

        row = tk.Frame(frame, bg="#F4FBF8")
        row.pack(fill="x")
        tk.Button(row, text="挂到托盘等待", command=lambda: choose(CLOSE_TRAY),
                  bg=ACCENT, fg="#FFFFFF", activebackground=ACCENT_DARK,
                  relief="flat", bd=0, font=(FONT, 9, "bold"), padx=14, pady=8,
                  cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(row, text="仍然退出", command=lambda: choose(CLOSE_QUIT),
                  bg="#FFF1F0", fg=ERR, relief="flat", bd=0,
                  font=(FONT, 9, "bold"), padx=14, pady=8,
                  cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(row, text="取消", command=lambda: choose(None),
                  bg="#F1F9F6", fg=MUTED, relief="flat", bd=0,
                  font=(FONT, 9), padx=12, pady=8, cursor="hand2").pack(side="left")
        dlg.protocol("WM_DELETE_WINDOW", lambda: choose(None))
        dlg.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dlg.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dlg.winfo_height()) // 2
        dlg.geometry("+%d+%d" % (max(0, x), max(0, y)))
        dlg.grab_set()
        dlg.focus_force()
        try:
            self.root.wait_window(dlg)
        except Exception:
            pass
        return result[0]

    def _hide_to_tray(self) -> None:
        if self._tray is None:
            if tray is None:
                messagebox.showwarning(
                    "无法挂到托盘", "当前系统不支持托盘图标，将直接退出并断开连接。")
                self.quit_app()
                return
            tip = "rsh 已连接 · 双击恢复窗口" if self.connected else "rsh 远程 SSH 启动器"
            icon = tray.TrayIcon(_asset_path("assets/rsh.ico"), tip)
            if not icon.start():
                messagebox.showwarning(
                    "无法挂到托盘", "当前系统无法创建托盘图标，将直接退出并断开连接。")
                self.quit_app()
                return
            self._tray = icon
        self.root.withdraw()
        self.append_log("已挂到托盘后台运行，SSH 会话与守护进程继续；双击托盘图标恢复窗口", "info")

    def _restore_from_tray(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(150, lambda: self.root.attributes("-topmost", False))
        except Exception:
            pass
        self.append_log("已从托盘恢复窗口", "info")

    def _drain_tray_events(self) -> None:
        if self._tray is None:
            return
        while True:
            try:
                event = self._tray.events.get_nowait()
            except queue.Empty:
                break
            if event == "show":
                self._restore_from_tray()
            elif event == "quit":
                self.quit_app()
                break

    def _load_initial_wallpaper(self) -> None:
        if not _PIL_OK:
            return
        default_path = _asset_path("assets/wallpaper.jpg")
        self._wallpaper_path = default_path
        setting = self._ui_settings.get("wallpaper")
        if isinstance(setting, str) and setting.strip():
            candidate = setting if os.path.isabs(setting) else os.path.join(
                util.app_home(), setting)
            img = _open_image(candidate)
            if img is not None:
                self._wallpaper_pil = img
                self._wallpaper_path = candidate
                self._wallpaper_custom = True
                return
        self._wallpaper_pil = _open_image(default_path)

    def choose_wallpaper(self) -> None:
        if not _PIL_OK:
            messagebox.showwarning(
                "更换壁纸", "当前环境缺少图片处理组件（Pillow），无法导入自定义壁纸。")
            return
        path = filedialog.askopenfilename(
            parent=self.root, title="选择壁纸图片",
            filetypes=[("图片文件", "*.jpg *.jpeg *.png *.webp *.bmp *.gif"),
                       ("所有文件", "*.*")])
        if not path:
            return
        img = _open_image(path)
        if img is None:
            messagebox.showerror(
                "无法使用这张壁纸",
                "这张图片无法读取或格式不受支持。\n请选择 JPG / PNG / WebP / BMP / GIF 图片。")
            return
        target = ""
        try:
            wall_dir = util.ensure_dir(util.app_path("wallpapers"))
            target = os.path.join(wall_dir, "custom.jpg")
            tmp = target + ".tmp"
            img.save(tmp, format="JPEG", quality=94, optimize=True, progressive=True)
            os.replace(tmp, target)
        except Exception as exc:
            try:
                if target and os.path.exists(target + ".tmp"):
                    os.remove(target + ".tmp")
            except OSError:
                pass
            messagebox.showerror("保存壁纸失败", "无法保存自定义壁纸：%s" % exc)
            return
        try:
            self._ui_settings = self._read_ui_settings()
            self._ui_settings["wallpaper"] = os.path.join("wallpapers", "custom.jpg")
            util.write_json(util.app_path("ui.json"), self._ui_settings, private=False)
        except Exception as exc:
            messagebox.showerror("保存设置失败", "壁纸已载入，但保存设置时出错：%s" % exc)
        self._wallpaper_pil = img
        self._wallpaper_custom = True
        self._wallpaper_path = target
        self._refresh_after_wallpaper_change()
        self._show_toast("已更换壁纸 · 下次打开会自动使用")

    def reset_wallpaper(self) -> None:
        if not self._wallpaper_custom:
            self._show_toast("当前已是默认壁纸")
            return
        try:
            self._ui_settings = self._read_ui_settings()
            self._ui_settings.pop("wallpaper", None)
            util.write_json(util.app_path("ui.json"), self._ui_settings, private=False)
        except Exception as exc:
            messagebox.showerror("保存设置失败", "无法更新壁纸设置：%s" % exc)
            return
        try:
            os.remove(util.app_path("wallpapers", "custom.jpg"))
        except OSError:
            pass
        default_path = _asset_path("assets/wallpaper.jpg")
        self._wallpaper_pil = _open_image(default_path) if _PIL_OK else None
        self._wallpaper_path = default_path
        self._wallpaper_custom = False
        self._refresh_after_wallpaper_change()
        self._show_toast("已恢复默认壁纸")

    def _refresh_after_wallpaper_change(self) -> None:
        self._bg_base_key = None
        self._bg_base_cache = None
        self._bg_base_photo = None
        self._bg_base_photo_key = None
        self._bg_final = None
        if self._layout is not None:
            self._render_background()
            self._redraw_ui()
            self._position_widgets()

    def _show_toast(self, msg: str) -> None:
        self._toast_msg = msg
        self._toast_serial += 1
        token = self._toast_serial
        if self._layout is not None:
            self._redraw_ui()
            self._position_widgets()

        def clear() -> None:
            if self._toast_serial == token:
                self._toast_msg = None
                if self._layout is not None:
                    self._redraw_ui()
                    self._position_widgets()

        try:
            self.root.after(2800, clear)
        except Exception:
            pass

    # -- widgets / bindings -------------------------------------------------
    def _build_widgets(self) -> None:
        entry_opts = dict(
            relief="flat", bd=0, highlightthickness=0, font=(FONT, 10),
            bg="#FFFFFF", fg=INK, insertbackground=ACCENT,
            selectbackground="#BFE8DD", selectforeground=INK,
            disabledbackground="#EEF5F3", disabledforeground="#8FA9A3",
        )
        for key, var in (
            ("name", self.var_name),
            ("port", self.var_port),
            ("host", self.var_host),
            ("user", self.var_user),
            ("password", self.var_pass),
            ("root", self.var_root),
        ):
            ent = tk.Entry(self.canvas, textvariable=var, **entry_opts)
            if key == "password":
                ent.configure(show="*")
            ent.bind("<FocusIn>", lambda _e, k=key: self._on_entry_focus(k))
            ent.bind("<FocusOut>", lambda _e, k=key: self._on_entry_blur(k))
            self._entry_windows[key] = self.canvas.create_window(
                -2000, -2000, anchor="nw", window=ent)
            self.entries[key] = ent
        self._sync_root_entry()

        self.log = tk.Text(
            self.canvas, height=6, bg="#0A2223", fg="#B8D8D1",
            insertbackground="#B8D8D1", relief="flat", bd=0,
            highlightthickness=0, font=(MONO, 9), padx=4, pady=4,
            wrap="word", state="disabled", cursor="xterm")
        self.log.tag_configure("info", foreground="#B8D8D1")
        self.log.tag_configure("ok", foreground="#86EBB9")
        self.log.tag_configure("warn", foreground="#F7CE84")
        self.log.tag_configure("err", foreground="#FFA3A8")
        self.log.tag_configure("muted", foreground="#6F958E")
        self._log_window = self.canvas.create_window(
            -2000, -2000, anchor="nw", window=self.log)
        self.append_log("就绪。连接成功后，智能体的 exec / put / get 等操作会实时显示在这里。", "muted")

    def _bind_events(self) -> None:
        self.root.bind("<Return>", lambda _e: self.on_connect())
        self.root.bind("<Escape>", lambda _e: self._on_escape())
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Button-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Motion>", self._on_canvas_motion)

    def _on_escape(self) -> None:
        if self._view == "settings":
            self.close_settings()

    def open_settings(self) -> None:
        if self._view == "settings":
            return
        self._view = "settings"
        self.focus_key = None
        try:
            self.canvas.focus_set()
        except Exception:
            pass
        self._switch_view_fast()

    def close_settings(self) -> None:
        if self._view != "settings":
            return
        self._view = "main"
        self._switch_view_fast()

    def _switch_view_fast(self) -> None:
        """Show the new page immediately, then settle the frosted glass."""
        if self._canvas_size[0] >= 200 and self._canvas_size[1] >= 200:
            self._apply_canvas_size(self._canvas_size[0], self._canvas_size[1],
                                    fast=True)
            self._schedule_quality_background(90)
        else:
            self._render_background()
            self._redraw_ui()
            self._position_widgets()

    def copy_agent_prompt(self) -> None:
        try:
            prompt = build_agent_prompt()
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.root.update()
        except Exception as exc:
            messagebox.showerror("复制失败", "无法写入剪贴板：%s" % exc)
            return
        self._show_toast("已复制提示词，发给智能体即可")

    def _sync_root_entry(self) -> None:
        if not hasattr(self, "entries"):
            return
        try:
            mode = int(self.var_mode.get())
        except (TypeError, ValueError):
            mode = 3
        state = "normal" if mode == 2 else "disabled"
        if str(self.entries["root"].cget("state")) != state:
            self.entries["root"].configure(state=state)

    def _measure_text(self, text: str, font_spec: tuple) -> int:
        font = self._fonts.get(font_spec)
        if font is None:
            font = tkfont.Font(font=font_spec)
            self._fonts[font_spec] = font
        return int(font.measure(text))

    def _elide_px(self, text: str, font_spec: tuple, max_px: float) -> str:
        text = " ".join(str(text).split())
        limit = int(max_px)
        if limit <= 0:
            return "…"
        if self._measure_text(text, font_spec) <= limit:
            return text
        ell = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._measure_text(text[:mid] + ell, font_spec) <= limit:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + ell

    def _on_entry_focus(self, key: str) -> None:
        if self.focus_key == key:
            return
        self.focus_key = key
        if self._layout is not None:
            self._redraw_ui()
            self._position_widgets()

    def _on_entry_blur(self, key: str) -> None:
        if self.focus_key == key:
            self.focus_key = None
            if self._layout is not None:
                self._redraw_ui()
                self._position_widgets()

    # -- layout -------------------------------------------------------------
    def _compute_form_geometry(self, rect: Tuple[float, float, float, float]) -> Dict[str, Any]:
        x1, y1, x2, y2 = rect
        pad = 24
        il = x1 + pad
        ir = x2 - pad
        iw = ir - il
        entry_h = 38
        port_w = 124
        # When the window is taller than the 850px design height, spread the
        # form sections down the panel instead of leaving one giant gap.
        stretch = min(max(0.0, (y2 - y1) - 762.0), 190.0)
        s1, s2, s3 = 0.08 * stretch, 0.24 * stretch, 0.40 * stretch
        s4, sm, s5 = 0.56 * stretch, 0.74 * stretch, 0.95 * stretch
        row1_label, row1_entry = y1 + 58 + s1, y1 + 76 + s1
        row2_label, row2_entry = y1 + 132 + s2, y1 + 150 + s2
        row3_label, row3_entry = y1 + 206 + s3, y1 + 224 + s3
        row4_label, row4_entry = y1 + 280 + s4, y1 + 298 + s4
        mode_label = y1 + 356 + sm
        pills_y, pills_h = y1 + 374 + sm, 40
        desc_y, desc_h = y1 + 424 + sm, 68 + min(30.0, stretch * 0.20)
        row5_label, row5_entry = y1 + 512 + s5, y1 + 530 + s5
        entries = {
            "name": (il, row1_entry, ir - port_w - 14, row1_entry + entry_h),
            "port": (ir - port_w, row1_entry, ir, row1_entry + entry_h),
            "host": (il, row2_entry, ir, row2_entry + entry_h),
            "user": (il, row3_entry, ir, row3_entry + entry_h),
            "password": (il, row4_entry, ir, row4_entry + entry_h),
            "root": (il, row5_entry, ir, row5_entry + entry_h),
        }
        labels = {
            "name": (il, row1_label), "port": (ir - port_w, row1_label),
            "host": (il, row2_label), "user": (il, row3_label),
            "password": (il, row4_label), "mode": (il, mode_label),
            "root": (il, row5_label),
        }
        check_font = (FONT, 9)
        save_text = "保存密码到本机（加密）"
        remember_text = "记住这台设备"
        checks = {
            "save": (ir - 28 - self._measure_text(save_text, check_font), row4_label),
            "remember": (ir - 28 - self._measure_text(remember_text, check_font), row5_label),
        }
        pill_gap = 8
        pill_w = (iw - 3 * pill_gap) // 4
        mode_pills = [
            (il + i * (pill_w + pill_gap), pills_y,
             il + i * (pill_w + pill_gap) + pill_w, pills_y + pills_h)
            for i in range(4)
        ]
        actions_h = 44
        actions_y = y2 - 82
        return {
            "rect": rect,
            "title": (il, y1 + 24),
            "tag_pill": (ir - 116, y1 + 12, ir, y1 + 38),
            "labels": labels,
            "entries": entries,
            "checks": checks,
            "mode_pills": mode_pills,
            "desc": (il, desc_y, ir, desc_y + desc_h),
            "status": (il, actions_y - 50, ir, actions_y - 10),
            "connect": (il, actions_y, ir - 150, actions_y + actions_h),
            "stop": (ir - 138, actions_y, ir, actions_y + actions_h),
            "footer": (ir, y2 - 20),
        }

    def _compute_layout(self, w: int, h: int) -> Dict[str, Any]:
        layout = compute_layout(w, h, self._panel_left_ratio, self._panel_right_ratio)
        layout["form_geo"] = self._compute_form_geometry(layout["form"])
        return layout

    def _log_inner_rect(self) -> Tuple[float, float, float, float]:
        assert self._layout is not None
        x1, y1, x2, y2 = self._layout["log"]
        return (x1 + 14, y1 + 64, x2 - 14, y2 - 12)

    def _settings_rects(
        self,
    ) -> Tuple[Tuple[float, float, float, float],
               Tuple[float, float, float, float],
               Tuple[float, float, float, float]]:
        """Centered settings panel geometry (left wallpaper card, right help card)."""
        assert self._layout is not None
        w = int(self._layout["w"])
        h = int(self._layout["h"])
        margin = self._layout["margin"]
        avail_w = max(600, w - 2 * margin)
        cw = min(1220, avail_w)
        cx = (w - cw) / 2.0
        top = 78
        avail_h = h - top - margin
        ch = min(640, avail_h)
        cy = top + max(0.0, (avail_h - ch) / 2.0)
        left_w = max(320, min(390, int(cw * 0.30)))
        left = (cx, cy, cx + left_w, cy + ch)
        help_rect = (cx + left_w + 14, cy, cx + cw, cy + ch)
        return left, help_rect, (cx, cy, cx + cw, cy + ch)

    # -- resize / full redraw ----------------------------------------------
    def _on_configure(self, event: tk.Event) -> None:
        if event.widget is not self.canvas:
            return
        w, h = int(event.width), int(event.height)
        if w < 200 or h < 200:
            return
        # Ignore sub-pixel / DWM rounding differences while moving a window.
        if abs(w - self._canvas_size[0]) <= 2 and abs(h - self._canvas_size[1]) <= 2:
            return
        if self._resize_job is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:
                pass
        self._pending_size = (w, h)
        self._resize_job = self.root.after(55, self._flush_resize)

    def _flush_resize(self) -> None:
        self._resize_job = None
        if self._pending_size is not None:
            w, h = self._pending_size
            self._pending_size = None
            # Draw a cheap backdrop while the user is still dragging the window;
            # the full frosted glass is composed once the size settles.
            self._apply_canvas_size(w, h, fast=True)
            self._schedule_quality_background()

    def _schedule_quality_background(self, delay: int = 220) -> None:
        if self._quality_job is not None:
            try:
                self.root.after_cancel(self._quality_job)
            except Exception:
                pass

        def finish() -> None:
            self._quality_job = None
            if not self.closing and self._layout is not None:
                self._apply_canvas_size(self._canvas_size[0], self._canvas_size[1],
                                        fast=False)

        self._quality_job = self.root.after(delay, finish)

    def _apply_canvas_size(self, w: int, h: int, fast: bool = False) -> None:
        if w < 200 or h < 200:
            return
        raw_scale = min(w / 1220.0, h / 850.0)
        scale = max(1.0, min(raw_scale, 1.55))
        self._scale = scale
        self.canvas.set_ui_scale(scale)
        self._canvas_size = (w, h)
        vw = max(200, int(round(w / scale)))
        vh = max(200, int(round(h / scale)))
        self._ui_size = (vw, vh)
        self._layout = self._compute_layout(vw, vh)
        self._apply_widget_scale()
        self._render_background(fast=fast)
        self._redraw_ui(fast=fast)
        self._position_widgets(fast=fast)

    def _apply_widget_scale(self) -> None:
        if not hasattr(self, "entries"):
            return
        s = self._scale
        if abs(s - self._applied_widget_scale) < 1e-6:
            return
        self._applied_widget_scale = s
        entry_px = max(9, int(round(10.0 * 96.0 / 72.0 * s)))
        for ent in self.entries.values():
            ent.configure(font=(FONT, -entry_px))
        log_px = max(9, int(round(9.0 * 96.0 / 72.0 * s)))
        self.log.configure(font=(MONO, -log_px))

    def _background_base_rgb(self, w: int, h: int) -> "Image.Image":
        """Scaled + shaded wallpaper as RGB, cached by size (fast to copy)."""
        img = self._wallpaper_pil
        assert img is not None
        key = (w, h, id(img))
        if self._bg_base_cache is not None and self._bg_base_key == key:
            return self._bg_base_cache
        if img.size != (w, h):
            base = ImageOps.fit(img, (w, h), method=Image.LANCZOS,
                                centering=(0.5, 0.44))
        else:
            base = img.copy()
        if base.mode != "RGB":
            base = base.convert("RGB")
        base = ImageEnhance.Brightness(base).enhance(0.97)
        base = ImageEnhance.Color(base).enhance(1.04)
        base = base.convert("RGBA")
        # Soft vertical shade: keeps the white header legible, deepens the foot.
        alpha = Image.new("L", (1, h))
        px = alpha.load()
        for y in range(h):
            t = y / max(1, h - 1)
            if t < 0.16:
                a = int(132 * (1 - t / 0.16)) + 18
            else:
                a = int(18 + ((t - 0.16) / 0.84) * 70)
            px[0, y] = max(0, min(255, a))
        alpha = alpha.resize((w, h))
        shade = Image.new("RGBA", (w, h), (5, 29, 28, 255))
        shade.putalpha(alpha)
        base = Image.alpha_composite(base, shade).convert("RGB")
        self._bg_base_key = key
        self._bg_base_cache = base
        return base

    def _bg_panels(self):
        if self._view == "settings":
            s_left, s_help, _ = self._settings_rects()
            return ((s_left, "light"), (s_help, "light"))
        return ((self._layout["left"], "light"),
                (self._layout["form"], "light"),
                (self._layout["log"], "dark"))

    def _bg_key(self) -> tuple:
        panels = tuple(tuple(int(round(v)) for v in rect)
                       for rect, _style in self._bg_panels())
        return (tuple(self._canvas_size), self._view, panels,
                round(self._scale, 4),
                self._wallpaper_path if self._wallpaper_pil is not None else "")

    def _render_background(self, fast: bool = False) -> None:
        if self._layout is None:
            return
        w, h = self._canvas_size
        if fast:
            # Drag/resize frame: only the cached wallpaper base is shown; the
            # panels are lightweight canvas placeholders (see _draw_fast_panels).
            photo = None
            if _PIL_OK and self._wallpaper_pil is not None:
                key = (w, h, id(self._wallpaper_pil))
                if self._bg_base_photo_key == key and self._bg_base_photo is not None:
                    photo = self._bg_base_photo
                else:
                    try:
                        photo = ImageTk.PhotoImage(
                            self._background_photo_fast(w, h), master=self.root)
                        self._bg_base_photo = photo
                        self._bg_base_photo_key = key
                    except Exception:
                        photo = None
            if photo is None:
                self._bg_photo = None
                self.canvas.delete("bg")
                self._draw_fallback_background()
                return
            if self._bg_photo is photo and self.canvas.find_withtag("bg"):
                return
            self._bg_photo = photo
            self.canvas.delete("bg")
            self.canvas.create_image(0, 0, anchor="nw", image=photo,
                                     tags=("bg",))
            self.canvas.tag_lower("bg")
            return

        key = self._bg_key()
        if self._bg_final is not None and self._bg_final[0] == key:
            photo = self._bg_final[1]
            if self._bg_photo is photo and self.canvas.find_withtag("bg"):
                return
            self._bg_photo = photo
        else:
            composed = None
            if _PIL_OK and self._wallpaper_pil is not None:
                try:
                    composed = self._compose_background(w, h)
                except Exception:
                    composed = None
            photo = None
            if composed is not None:
                try:
                    photo = ImageTk.PhotoImage(composed, master=self.root)
                except Exception:
                    photo = None
            if photo is None:
                self._bg_photo = None
                self.canvas.delete("bg")
                self._draw_fallback_background()
                return
            self._bg_final = (key, photo)
            self._bg_photo = photo
        self.canvas.delete("bg")
        self.canvas.create_image(0, 0, anchor="nw", image=self._bg_photo,
                                 tags=("bg",))
        self.canvas.tag_lower("bg")

    def _background_photo_fast(self, w: int, h: int) -> "Image.Image":
        """Cheap wallpaper base for drag frames (no enhance/shade/frost)."""
        img = self._wallpaper_pil
        assert img is not None
        if self._bg_base_cache is not None:
            # Resizing the cached base is much cheaper than re-cropping the
            # original wallpaper on every resize frame.
            return self._bg_base_cache.resize((w, h), Image.BILINEAR)
        if img.size != (w, h):
            base = ImageOps.fit(img, (w, h), method=Image.BILINEAR,
                                centering=(0.5, 0.44))
        else:
            base = img.copy()
        if base.mode != "RGB":
            base = base.convert("RGB")
        return base

    def _compose_background(self, w: int, h: int) -> "Image.Image":
        base = self._background_base_rgb(w, h).convert("RGBA")
        border_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(border_layer)
        s = self._scale
        if self._view == "settings":
            base = ImageEnhance.Brightness(base).enhance(0.78)
        radius = max(8, int(round(20 * s)))
        pad = max(8, int(round(18 * s)))
        shadow_dy = max(2, int(round(5 * s)))
        shadow_blur = max(4, int(round(10 * s)))
        glass_blur = max(4, int(round(11 * s)))
        for panel_rect, style in self._bg_panels():
            rx1, ry1, rx2, ry2 = panel_rect
            x1, y1 = max(0, int(round(rx1 * s))), max(0, int(round(ry1 * s)))
            x2, y2 = min(w, int(round(rx2 * s))), min(h, int(round(ry2 * s)))
            pw, ph = x2 - x1, y2 - y1
            if pw < 20 or ph < 20:
                continue

            # Drop shadow drawn locally at 1/4 resolution (fast, visually same).
            sw, sh = max(8, (pw + pad * 2) // 4), max(8, (ph + pad * 2) // 4)
            q = sw / float(pw + pad * 2)
            small = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
            ImageDraw.Draw(small).rounded_rectangle(
                (pad * q, (pad + shadow_dy) * q,
                 (pad + pw) * q, (pad + ph + shadow_dy + 2) * q),
                radius=max(2, radius * q), fill=(3, 24, 23, 95))
            shadow = small.filter(
                ImageFilter.GaussianBlur(max(1.0, shadow_blur * q))).resize(
                (pw + pad * 2, ph + pad * 2), Image.BILINEAR)
            sx, sy = x1 - pad, y1 - pad
            cx1, cy1 = max(0, sx), max(0, sy)
            cx2, cy2 = min(w, sx + shadow.width), min(h, sy + shadow.height)
            if cx2 > cx1 and cy2 > cy1:
                crop = shadow.crop((cx1 - sx, cy1 - sy, cx2 - sx, cy2 - sy))
                base.alpha_composite(crop, (cx1, cy1))

            # Frosted glass: blur a 1/4 downscaled copy, then upscale.
            region = base.crop((x1, y1, x2, y2))
            dw, dh = max(8, pw // 4), max(8, ph // 4)
            small_region = region.resize((dw, dh), Image.BILINEAR).filter(
                ImageFilter.GaussianBlur(max(1.0, glass_blur / 4.0)))
            region = small_region.resize((pw, ph), Image.BILINEAR)
            if style == "light":
                region = ImageEnhance.Brightness(region).enhance(1.12)
                tint = Image.new("RGBA", (pw, ph), (249, 254, 251, 190))
                outline = (255, 255, 255, 185)
            else:
                tint = Image.new("RGBA", (pw, ph), (7, 30, 30, 208))
                outline = (128, 194, 184, 95)
            region = Image.alpha_composite(region, tint)
            base.paste(region, (x1, y1), _rounded_mask((pw, ph), radius))
            bd.rounded_rectangle((x1, y1, x2 - 1, y2 - 1), radius=radius,
                                 outline=outline, width=1)
        base = Image.alpha_composite(base, border_layer)
        return base.convert("RGB")

    def _draw_fallback_background(self) -> None:
        assert self._layout is not None
        w = int(self._layout["w"])
        h = int(self._layout["h"])
        steps = 28
        for i in range(steps):
            t = i / max(1, steps - 1)
            y1 = int(h * i / steps)
            y2 = int(h * (i + 1) / steps)
            col = "#%02x%02x%02x" % (
                int(24 - 12 * t), int(70 - 30 * t), int(66 - 28 * t))
            self.canvas.create_rectangle(0, y1, w, y2, fill=col, outline="",
                                         tags=("bg",))
        if self._view == "settings":
            s_left, s_help, _ = self._settings_rects()
            panel_defs = ((s_left, "#F7FCFA", "#FFFFFF"),
                          (s_help, "#F7FCFA", "#FFFFFF"))
        else:
            panel_defs = ((self._layout["left"], "#F7FCFA", "#FFFFFF"),
                          (self._layout["form"], "#F7FCFA", "#FFFFFF"),
                          (self._layout["log"], "#0D2829", "#35605C"))
        for panel_rect, fill, outline in panel_defs:
            x1, y1, x2, y2 = panel_rect
            _round_rect(self.canvas, x1, y1, x2, y2, 20, fill=fill,
                        outline=outline, width=1, tags=("bg",))
        self.canvas.tag_lower("bg")

    # -- ui drawing ---------------------------------------------------------
    def _redraw_ui(self, fast: bool = False) -> None:
        if self._layout is None:
            return
        self.canvas.configure(cursor="")
        self.canvas.delete("ui")
        self.canvas.delete("splitter")
        self._seq = 0
        if fast:
            self._draw_fast_panels()
        if self._view == "settings":
            self._draw_settings()
        else:
            self._draw_header()
            self._draw_device_panel()
            self._draw_form_panel()
            self._draw_log_frame()
            self._draw_splitters()
        if not fast:
            self._draw_toast()

    def _draw_fast_panels(self) -> None:
        """Lightweight panel placeholders drawn on canvas during drag/resize."""
        if self._layout is None:
            return
        if self._view == "settings":
            s_left, s_help, _ = self._settings_rects()
            panels = ((s_left, "#F7FCFA", "#FFFFFF"),
                      (s_help, "#F7FCFA", "#FFFFFF"))
        else:
            panels = ((self._layout["left"], "#F7FCFA", "#FFFFFF"),
                      (self._layout["form"], "#F7FCFA", "#FFFFFF"),
                      (self._layout["log"], "#0D2829", "#35605C"))
        for rect, fill, outline in panels:
            x1, y1, x2, y2 = rect
            # Plain rectangles are much cheaper to paint than smoothed polygons.
            self.canvas.create_rectangle(x1, y1, x2, y2, fill=fill,
                                         outline=outline, width=1,
                                         stipple="gray75", tags=("ui",))

    def _draw_splitters(self) -> None:
        """Two draggable vertical dividers flanking the wallpaper strip."""
        assert self._layout is not None
        canvas = self.canvas
        y1 = self._layout["split_top"] + 8
        y2 = self._layout["split_bottom"] - 8
        cy = (y1 + y2) / 2.0
        for side, cx in (("left", self._layout["split_left_x"]),
                         ("right", self._layout["split_right_x"])):
            active = (self._hover_split == side or self._drag_split == side)
            color = "#FFFFFF" if active else "#8FD8C8"
            canvas.create_line(cx, y1 + 16, cx, y2 - 16, fill=color,
                               width=4 if active else 3, stipple="gray50",
                               tags=("splitter",))
            _round_rect(canvas, cx - 5, cy - 24, cx + 5, cy + 24, 5,
                        fill="#F4FBF8" if active else "#DFF3EC",
                        outline="#78BBAE", width=1, tags=("splitter",))
            canvas.create_line(cx - 1.5, cy - 10, cx - 1.5, cy + 10,
                               fill="#4C9A8D", width=1, tags=("splitter",))
            canvas.create_line(cx + 1.5, cy - 10, cx + 1.5, cy + 10,
                               fill="#4C9A8D", width=1, tags=("splitter",))
        canvas.tag_raise("splitter")

    def _split_at(self, event_x: float, event_y: float) -> Optional[str]:
        if self._layout is None or self._view != "main":
            return None
        vy = event_y / self._scale
        if not (self._layout["split_top"] - 6 <= vy <= self._layout["split_bottom"] + 6):
            return None
        vx = event_x / self._scale
        if abs(vx - self._layout["split_left_x"]) <= 16:
            return "left"
        if abs(vx - self._layout["split_right_x"]) <= 16:
            return "right"
        return None

    def _redraw_splitters_only(self) -> None:
        try:
            self.canvas.delete("splitter")
            if self._view == "main":
                self._draw_splitters()
        except tk.TclError:
            pass

    def _end_split_drag(self) -> None:
        """Release mouse grab and clear drag/hover state (safe to call twice)."""
        was_dragging = self._drag_split is not None
        self._drag_split = None
        self._hover_split = None
        if was_dragging:
            gc.enable()
        try:
            self.canvas.grab_release()
        except tk.TclError:
            pass
        try:
            self.canvas.configure(cursor="")
        except tk.TclError:
            pass

    def _on_canvas_press(self, event: tk.Event) -> None:
        side = self._split_at(event.x, event.y)
        if side is None:
            return
        self._drag_split = side
        self._hover_split = side
        # Avoid periodic GC pauses while re-creating canvas items each frame.
        gc.disable()
        try:
            # Capture the pointer so release is never lost outside the canvas.
            self.canvas.grab_set()
        except tk.TclError:
            pass
        try:
            self.canvas.configure(cursor="sb_h_double_arrow")
        except tk.TclError:
            pass
        self._redraw_splitters_only()

    def _on_canvas_drag(self, event: tk.Event) -> None:
        if self._drag_split is None or self._layout is None:
            return
        vw = self._layout["w"]
        vx = event.x / self._scale
        ratio = (vw - vx) / float(vw) if self._drag_split == "right" else vx / float(vw)
        self._panel_left_ratio, self._panel_right_ratio = adjust_panel_ratio(
            vw, self._drag_split, ratio,
            self._panel_left_ratio, self._panel_right_ratio)
        # Coalesce rapid mouse events (~40fps) so dragging stays smooth.
        if self._split_job is None:
            self._split_job = self.root.after(20, self._flush_split_drag)

    def _flush_split_drag(self) -> None:
        self._split_job = None
        if self._drag_split is None or self.closing:
            return
        try:
            self._apply_canvas_size(self._canvas_size[0], self._canvas_size[1],
                                    fast=True)
            self.canvas.configure(cursor="sb_h_double_arrow")
        except tk.TclError:
            pass

    def _on_canvas_release(self, _event: tk.Event) -> None:
        if self._drag_split is None:
            return
        if self._split_job is not None:
            try:
                self.root.after_cancel(self._split_job)
            except Exception:
                pass
            self._split_job = None
        self._end_split_drag()
        try:
            self._apply_canvas_size(self._canvas_size[0], self._canvas_size[1],
                                    fast=False)
        except tk.TclError:
            pass
        self._save_panel_ratios()

    def _on_canvas_motion(self, event: tk.Event) -> None:
        if self._drag_split is not None:
            # If the button was released without us seeing <ButtonRelease-1>
            # (e.g. outside the window), settle now so the other divider works.
            if not (getattr(event, "state", 0) & 0x0100):
                self._on_canvas_release(event)
            return
        side = self._split_at(event.x, event.y)
        if side != self._hover_split:
            self._hover_split = side
            try:
                self.canvas.configure(cursor="sb_h_double_arrow" if side else "")
            except tk.TclError:
                pass
            self._redraw_splitters_only()

    def _draw_header(self) -> None:
        assert self._layout is not None
        canvas = self.canvas
        margin = self._layout["margin"]
        x, y = margin, 12
        _round_rect(canvas, x, y, x + 42, y + 42, 13, fill="#F7FCFA",
                    outline="#B9E4D8", width=1, tags=("ui",))
        canvas.create_text(x + 21, y + 21, text=">_", fill="#127566",
                           font=(MONO, 12, "bold"), tags=("ui",))
        tx = x + 54
        canvas.create_text(tx + 1, 25, text="rsh 远程 SSH", anchor="w",
                           fill="#082322", font=(FONT, 15, "bold"), tags=("ui",))
        canvas.create_text(tx, 24, text="rsh 远程 SSH", anchor="w",
                           fill="#FFFFFF", font=(FONT, 15, "bold"), tags=("ui",))
        subtitle = "持久会话 · 全程审计 · 智能体的每条命令实时可见 · 可挂托盘后台运行"
        canvas.create_text(tx + 1, 48, text=subtitle, anchor="w", fill="#082322",
                           font=(FONT, 8), tags=("ui",))
        canvas.create_text(tx, 47, text=subtitle, anchor="w", fill="#D9EEE8",
                           font=(FONT, 8), tags=("ui",))

        right = self._layout["w"] - margin
        gear_rect = (right - 112, 18, right, 48)
        self._draw_button(*gear_rect, label="⚙ 设置",
                          command=self.open_settings, kind="glass_dark",
                          radius=13, font=(FONT, 9, "bold"))

    def _make_settings_preview(self, rect: Tuple[float, float, float, float]) -> Optional["ImageTk.PhotoImage"]:
        if not _PIL_OK or self._wallpaper_pil is None:
            return None
        s = self._scale
        pw = max(20, int(round((rect[2] - rect[0]) * s)))
        ph = max(20, int(round((rect[3] - rect[1]) * s)))
        try:
            base = ImageOps.fit(self._wallpaper_pil, (pw, ph),
                                method=Image.LANCZOS, centering=(0.5, 0.44))
            base = base.convert("RGBA")
            radius = max(4, int(round(15 * s)))
            preview = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            preview.paste(base, (0, 0), _rounded_mask((pw, ph), radius))
            ImageDraw.Draw(preview).rounded_rectangle(
                (0, 0, pw - 1, ph - 1), radius=radius,
                outline=(255, 255, 255, 170),
                width=max(1, int(round(1.5 * s))))
            return ImageTk.PhotoImage(preview, master=self.root)
        except Exception:
            return None

    def _draw_settings(self) -> None:
        assert self._layout is not None
        canvas = self.canvas
        left, help_rect, content = self._settings_rects()
        cx, _cy, cx2, _cy2 = content

        self._draw_button(cx, 16, cx + 96, 50, label="← 返回",
                          command=self.close_settings, kind="glass_dark",
                          radius=13, font=(FONT, 9, "bold"))
        tx = cx + 116
        canvas.create_text(tx + 1, 25, text="设置", anchor="w", fill="#082322",
                           font=(FONT, 15, "bold"), tags=("ui",))
        canvas.create_text(tx, 24, text="设置", anchor="w", fill="#FFFFFF",
                           font=(FONT, 15, "bold"), tags=("ui",))
        subtitle = "壁纸 · 关闭方式 · 使用说明 · 智能体提示词"
        canvas.create_text(tx + 1, 48, text=subtitle, anchor="w", fill="#082322",
                           font=(FONT, 8), tags=("ui",))
        canvas.create_text(tx, 47, text=subtitle, anchor="w", fill="#D9EEE8",
                           font=(FONT, 8), tags=("ui",))

        ver_rect = (cx2 - 66, 18, cx2, 48)
        _round_rect(canvas, *ver_rect, 13, fill="#F7FCFA", outline="#C4E6DD",
                    width=1, tags=("ui",))
        canvas.create_text((ver_rect[0] + ver_rect[2]) / 2,
                           (ver_rect[1] + ver_rect[3]) / 2,
                           text="v%s" % __version__, fill="#127566",
                           font=(FONT, 8, "bold"), tags=("ui",))

        self._draw_settings_wallpaper(left)
        self._draw_settings_close_behavior(left)
        self._draw_settings_help(help_rect)

    def _draw_settings_wallpaper(self, rect: Tuple[float, float, float, float]) -> None:
        canvas = self.canvas
        lx1, ly1, lx2, ly2 = rect
        pad = 24
        avail = lx2 - lx1 - pad * 2
        preview_h = max(110, min(175, int(avail * 0.48)))
        block_h = preview_h + 236
        start_y = ly1 + 18
        canvas.create_text(lx1 + pad, start_y + 16, text="壁纸", anchor="w",
                           fill=INK, font=(FONT, 13, "bold"), tags=("ui",))
        canvas.create_text(lx1 + pad, start_y + 42,
                           text="选择一张喜欢的图片作为启动器背景", anchor="w",
                           fill=MUTED, font=(FONT, 9), tags=("ui",))

        px1, py1 = lx1 + pad, start_y + 62
        px2, py2 = lx2 - pad, py1 + preview_h
        _round_rect(canvas, px1, py1, px2, py2, 16, fill="#123F3C",
                    outline="#C9E6DD", width=1, tags=("ui",))
        photo = self._make_settings_preview((px1, py1, px2, py2))
        if photo is not None:
            self._settings_preview_photo = photo
            canvas.create_image(px1, py1, anchor="nw", image=photo,
                                tags=("ui",))
        else:
            canvas.create_text((px1 + px2) / 2, (py1 + py2) / 2,
                               text="壁纸预览", fill="#D9EEE8",
                               font=(FONT, 10, "bold"), tags=("ui",))

        status_y = py2 + 26
        dot_color = GOLD if self._wallpaper_custom else ACCENT
        canvas.create_oval(lx1 + pad + 1, status_y - 4,
                           lx1 + pad + 9, status_y + 4, fill=dot_color,
                           outline="", tags=("ui",))
        status = "当前：自定义壁纸" if self._wallpaper_custom else "当前：内置默认壁纸"
        canvas.create_text(lx1 + pad + 18, status_y, text=status, anchor="w",
                           fill=INK, font=(FONT, 9, "bold"), tags=("ui",))

        btn_y1 = status_y + 20
        btn_y2 = btn_y1 + 42
        choose_w = int((avail - 10) * 0.58)
        self._draw_button(lx1 + pad, btn_y1, lx1 + pad + choose_w, btn_y2,
                          label="更换壁纸…", command=self.choose_wallpaper,
                          kind="primary", radius=12, font=(FONT, 9, "bold"))
        self._draw_button(lx1 + pad + choose_w + 10, btn_y1, px2, btn_y2,
                          label="恢复默认", command=self.reset_wallpaper,
                          kind="secondary", enabled=self._wallpaper_custom,
                          radius=12, font=(FONT, 9))

        hint = ("支持 JPG / PNG / WebP / BMP / GIF\n"
                "自动裁剪铺满窗口，设置保存在本机\n"
                "下次打开启动器自动沿用")
        canvas.create_text(lx1 + pad, btn_y2 + 26, text=hint, anchor="nw",
                           fill=MUTED, font=(FONT, 8), width=avail,
                           tags=("ui",))

    def _draw_settings_close_behavior(self, rect: Tuple[float, float, float, float]) -> None:
        canvas = self.canvas
        lx1, ly1, lx2, ly2 = rect
        pad = 24
        avail = lx2 - lx1 - pad * 2
        top = ly2 - 166
        canvas.create_line(lx1 + pad, top - 14, lx2 - pad, top - 14,
                           fill="#D3E9E1", width=1, tags=("ui",))
        canvas.create_text(lx1 + pad, top + 10, text="关闭窗口时", anchor="w",
                           fill=INK, font=(FONT, 12, "bold"), tags=("ui",))
        canvas.create_text(lx1 + pad, top + 36,
                           text="点右上角 × 时的行为，避免误关中断正在运行的命令",
                           anchor="w", fill=MUTED, font=(FONT, 8), tags=("ui",))
        gap = 8
        btn_w = (avail - 2 * gap) / 3.0
        btn_y1, btn_y2 = top + 56, top + 94
        for i, behavior in enumerate(CLOSE_BEHAVIORS):
            x1 = lx1 + pad + i * (btn_w + gap)
            self._draw_button(
                x1, btn_y1, x1 + btn_w, btn_y2,
                label=CLOSE_LABELS[behavior],
                command=lambda b=behavior: self._set_close_behavior(b),
                kind="primary" if self._close_behavior == behavior else "secondary",
                radius=11, font=(FONT, 8, "bold"))
        canvas.create_text(lx1 + pad, btn_y2 + 20,
                           text="挂到托盘时 SSH 会话继续，双击托盘图标恢复窗口；右键可退出",
                           anchor="w", fill=MUTED, font=(FONT, 8),
                           width=avail, tags=("ui",))

    def _draw_settings_help(self, rect: Tuple[float, float, float, float]) -> None:
        canvas = self.canvas
        rx1, ry1, rx2, ry2 = rect
        pad = 26
        avail = rx2 - rx1 - pad * 2
        canvas.create_text(rx1 + pad, ry1 + 32, text="使用说明", anchor="w",
                           fill=INK, font=(FONT, 13, "bold"), tags=("ui",))

        steps = [
            ("选择设备", "在左侧点选已保存设备，或在右侧填写 IP / 用户名 / 密码。"),
            ("选择权限", "按需要选择模式：1 只读 / 2 工作目录 / 3 受控 / 4 完全，确认后点「连接」。"),
            ("保持运行", "连接后保持启动器运行（可挂到托盘后台）：智能体的每条命令实时显示在左下角「智能体活动」。"),
            ("断开连接", "点「断开并停止」即断开 SSH 并停止守护进程；点右上角 × 的行为由「关闭窗口时」设置决定。"),
        ]
        cur = ry1 + 60
        for idx, (title, detail) in enumerate(steps, 1):
            canvas.create_oval(rx1 + pad, cur, rx1 + pad + 20, cur + 20,
                               fill=ACCENT_SOFT, outline="#BBDCD2", width=1,
                               tags=("ui",))
            canvas.create_text(rx1 + pad + 10, cur + 10, text=str(idx),
                               fill="#127566", font=(FONT, 8, "bold"),
                               tags=("ui",))
            canvas.create_text(rx1 + pad + 30, cur, text=title, anchor="nw",
                               fill=INK, font=(FONT, 9, "bold"), tags=("ui",))
            canvas.create_text(rx1 + pad + 30, cur + 21, text=detail, anchor="nw",
                               fill=MUTED, font=(FONT, 9), width=avail - 34,
                               tags=("ui",))
            cur += 46

        heading_y = cur + 14
        canvas.create_text(rx1 + pad, heading_y, text="给智能体的提示词",
                           anchor="w", fill=INK, font=(FONT, 11, "bold"),
                           tags=("ui",))
        canvas.create_text(rx2 - pad, heading_y, text="复制后直接发给智能体",
                           anchor="e", fill=MUTED, font=(FONT, 8),
                           tags=("ui",))

        box_y1 = heading_y + 24
        box_w = avail
        tip_y2 = ry2 - pad
        tip_y1 = tip_y2 - 62
        max_box_y2 = tip_y1 - 62  # leave room for the copy row above mode tips

        prompt_text = build_agent_prompt()
        text_id = canvas.create_text(
            rx1 + pad + 18, box_y1 + 16, text=prompt_text, anchor="nw",
            fill="#D8F0EA", font=(FONT, 9), width=box_w - 36, tags=("ui",))
        bbox = canvas.bbox(text_id)
        text_h = ((bbox[3] - bbox[1]) / self._scale) if bbox else 110.0
        box_h = max(88.0, min(float(max_box_y2 - box_y1), text_h + 36.0))
        box_id = _round_rect(canvas, rx1 + pad, box_y1, rx2 - pad,
                             box_y1 + box_h, 14, fill="#0A2223",
                             outline="#1F4A47", width=1, tags=("ui",))
        canvas.tag_lower(box_id, text_id)

        btn_h = 36
        btn_y1 = box_y1 + box_h + 12
        btn_y2 = btn_y1 + btn_h
        btn_w = 132
        self._draw_button(rx2 - pad - btn_w, btn_y1, rx2 - pad, btn_y2,
                          label="复制提示词", command=self.copy_agent_prompt,
                          kind="primary", radius=12, font=(FONT, 9, "bold"))
        canvas.create_text(rx1 + pad, (btn_y1 + btn_y2) / 2,
                           text=self._elide_px(
                               "发给能执行本机命令的智能体（豆包 / DSH / 千问等）",
                               (FONT, 8), avail - btn_w - 18),
                           anchor="w", fill=MUTED, font=(FONT, 8),
                           tags=("ui",))

        modes = [
            ("1 只读", "只能查看，不能修改"),
            ("2 工作目录", "写入仅限指定目录"),
            ("3 受控", "sudo 需手动解锁"),
            ("4 完全", "自动输入 sudo 密码"),
        ]
        gap = 8
        chip_w = (avail - gap * 3) / 4.0
        for i, (name, desc) in enumerate(modes):
            x1 = rx1 + pad + i * (chip_w + gap)
            x2 = x1 + chip_w
            _round_rect(canvas, x1, tip_y1, x2, tip_y2, 12, fill="#F4FBF8",
                        outline="#D3E9E1", width=1, tags=("ui",))
            canvas.create_text(x1 + 12, tip_y1 + 20, text=name, anchor="w",
                               fill=INK, font=(FONT, 9, "bold"), tags=("ui",))
            canvas.create_text(x1 + 12, tip_y1 + 41, text=desc, anchor="w",
                               fill=MUTED, font=(FONT, 8), tags=("ui",))

    def _draw_device_panel(self) -> None:
        assert self._layout is not None
        canvas = self.canvas
        lx1, ly1, lx2, ly2 = self._layout["left"]
        canvas.create_text(lx1 + 20, ly1 + 25, text="已保存设备", anchor="w",
                           fill=INK, font=(FONT, 12, "bold"), tags=("ui",))
        count = len(self.devices)
        cw, ch = 52, 22
        cx2 = lx2 - 20
        cx1 = cx2 - cw
        cy1 = ly1 + 14
        _round_rect(canvas, cx1, cy1, cx2, cy1 + ch, 11, fill="#E2F4EE",
                    outline="#C8E4DB", width=1, tags=("ui",))
        canvas.create_text((cx1 + cx2) / 2, cy1 + ch / 2, text="%d 台" % count,
                           fill="#1A7B6C", font=(FONT, 8, "bold"), tags=("ui",))
        canvas.create_line(lx1 + 20, ly1 + 46, lx2 - 20, ly1 + 46,
                           fill="#D8E9E4", width=1, tags=("ui",))

        list_rect = self._layout["device_list"]
        x1, y1, x2, y2 = list_rect
        list_w, list_h = x2 - x1, y2 - y1
        row_h, row_gap = 62, 8
        stride = row_h + row_gap
        capacity = max(1, int((list_h + row_gap) // stride))
        max_scroll = max(0, len(self.devices) - capacity)
        self.device_scroll = max(0, min(self.device_scroll, max_scroll))

        if not self.devices:
            cx = (x1 + x2) / 2
            cy = y1 + min(list_h * 0.42, 148)
            canvas.create_oval(cx - 34, cy - 34, cx + 34, cy + 34, fill="#E7F6F1",
                               outline="#C9E6DD", width=1, tags=("ui",))
            canvas.create_text(cx, cy - 1, text="＋", fill=ACCENT,
                               font=(FONT, 20, "bold"), tags=("ui",))
            canvas.create_text(cx, cy + 58, text="还没有保存的设备", fill=INK,
                               font=(FONT, 10, "bold"), tags=("ui",))
            canvas.create_text(cx, cy + 92,
                               text="填好右侧信息并勾选「记住这台设备」\n下次打开即可从左侧双击连接",
                               fill="#6C8A84", font=(FONT, 8), justify="center",
                               tags=("ui",))
        else:
            has_scroll = len(self.devices) > capacity
            scroll_w = 8 if has_scroll else 0
            row_w = list_w - scroll_w
            for slot in range(capacity):
                idx = self.device_scroll + slot
                if idx >= len(self.devices):
                    break
                ry1 = y1 + slot * stride
                if ry1 + row_h > y2:
                    break
                self._draw_device_row(idx, (x1, ry1, x1 + row_w, ry1 + row_h))
            if has_scroll:
                self._draw_device_scroll(list_rect, capacity, max_scroll)

        btn_y = self._layout["device_buttons_y"]
        self._draw_button(lx1 + 18, btn_y, lx1 + 150, btn_y + 36,
                          label="＋ 新建连接", command=self.on_new, kind="mint",
                          radius=12, font=(FONT, 9, "bold"))
        self._draw_button(lx1 + 160, btn_y, lx1 + 232, btn_y + 36,
                          label="删除", command=self.on_delete, kind="danger",
                          radius=12, font=(FONT, 9))
        canvas.create_text(lx1 + 20, self._layout["device_hint_y"],
                           text="双击连接 · 密码加密保存于本机", anchor="w",
                           fill="#6A8882", font=(FONT, 8), tags=("ui",))

    def _draw_device_scroll(self, list_rect: Tuple[float, float, float, float],
                            capacity: int, max_scroll: int) -> None:
        canvas = self.canvas
        x1, y1, x2, y2 = list_rect
        track_x = x2 - 4
        track_y1, track_y2 = y1 + 2, y2 - 2
        track_h = max(10, track_y2 - track_y1)
        _round_rect(canvas, track_x - 2, track_y1, track_x + 2, track_y2, 2,
                    fill="#D5E7E2", outline="", tags=("ui",))
        thumb_h = max(26, int(track_h * capacity / max(1, len(self.devices))))
        ratio = self.device_scroll / max(1, max_scroll)
        thumb_y = track_y1 + int((track_h - thumb_h) * ratio)
        _round_rect(canvas, track_x - 2, thumb_y, track_x + 2,
                    thumb_y + thumb_h, 2, fill="#9FC4BB", outline="", tags=("ui",))

    def _draw_device_row(self, idx: int, rect: Tuple[float, float, float, float]) -> None:
        canvas = self.canvas
        x1, y1, x2, y2 = rect
        selected = (idx == self.current_index)
        entry = self.devices[idx]
        tag = "dev_%d" % idx
        fill = "#EAF8F4" if selected else "#FFFFFF"
        outline = "#42AD9B" if selected else "#D8E9E4"
        _round_rect(canvas, x1, y1, x2, y2, 14, fill=fill, outline=outline,
                    width=2 if selected else 1, tags=("ui", tag))

        ax, ay = x1 + 24, (y1 + y2) / 2
        canvas.create_oval(ax - 17, ay - 17, ax + 17, ay + 17,
                           fill="#168779" if selected else "#DDF3EC",
                           outline="", tags=("ui", tag))
        name = entry.get("name") or "%s@%s" % (entry.get("user"), entry.get("host"))
        glyph = (name.strip()[:1] or "S").upper()
        canvas.create_text(ax, ay, text=glyph,
                           fill="#FFFFFF" if selected else "#127566",
                           font=(FONT, 11, "bold"), tags=("ui", tag))

        try:
            mode = int(entry.get("mode") or 4)
        except (TypeError, ValueError):
            mode = 0
        badge_fill, badge_fg = MODE_BADGE.get(mode, ("#EDF4F2", "#5C7C76"))
        bw, bh = 52, 21
        bx2 = x2 - 12
        bx1 = bx2 - bw
        by1 = y1 + 10
        _round_rect(canvas, bx1, by1, bx2, by1 + bh, 10, fill=badge_fill,
                    outline="", tags=("ui", tag))
        canvas.create_text((bx1 + bx2) / 2, by1 + bh / 2,
                           text="模式 %d" % mode if 1 <= mode <= 4 else "模式 -",
                           fill=badge_fg, font=(FONT, 8, "bold"), tags=("ui", tag))

        name_x = x1 + 52
        name_font = (FONT, 10, "bold")
        target_font = (FONT, 8)
        canvas.create_text(name_x, y1 + 20,
                           text=self._elide_px(name, name_font, bx1 - name_x - 8),
                           anchor="w", fill=INK, font=name_font, tags=("ui", tag))
        target = "%s@%s:%s" % (entry.get("user") or "-", entry.get("host") or "-",
                               entry.get("port") or 22)
        canvas.create_text(name_x, y1 + 42,
                           text=self._elide_px(target, target_font, x2 - name_x - 14),
                           anchor="w", fill="#64827C", font=target_font,
                           tags=("ui", tag))

        canvas.tag_bind(tag, "<Button-1>", lambda _e, i=idx: self.select_device(i))
        canvas.tag_bind(tag, "<Double-Button-1>",
                        lambda _e, i=idx: self._connect_device(i))
        canvas.tag_bind(tag, "<Enter>", lambda _e: canvas.configure(cursor="hand2"))
        canvas.tag_bind(tag, "<Leave>", lambda _e: canvas.configure(cursor=""))

    def _draw_status(self, rect: Tuple[float, float, float, float]) -> None:
        canvas = self.canvas
        x1, y1, x2, y2 = rect
        cy = (y1 + y2) / 2
        colors = {"info": "#5F8079", "ok": OK, "warn": WARN, "err": ERR}
        dots = {"info": "#7FA19A", "ok": "#20A674", "warn": "#DC9A3E", "err": "#D95B60"}
        canvas.create_oval(x1 + 2, cy - 4, x1 + 10, cy + 4,
                           fill=dots.get(self.status_level, dots["info"]),
                           outline="", tags=("ui",))
        canvas.create_text(x1 + 18, cy, text=self.status_text, anchor="w",
                           width=max(80, int(x2 - x1 - 18)),
                           fill=colors.get(self.status_level, colors["info"]),
                           font=(FONT, 9), justify="left", tags=("ui",))

    def _draw_form_panel(self) -> None:
        assert self._layout is not None
        canvas = self.canvas
        geo = self._layout["form_geo"]
        il, title_y = geo["title"]
        canvas.create_text(il, title_y, text="连接设置", anchor="w", fill=INK,
                           font=(FONT, 13, "bold"), tags=("ui",))
        tag_rect = geo["tag_pill"]
        _round_rect(canvas, *tag_rect, 12, fill="#E4F5EF", outline="#C6E3DA",
                    width=1, tags=("ui",))
        canvas.create_text((tag_rect[0] + tag_rect[2]) / 2,
                           (tag_rect[1] + tag_rect[3]) / 2,
                           text="SSH · 加密会话", fill="#177A6A",
                           font=(FONT, 8, "bold"), tags=("ui",))

        mode = int(self.var_mode.get())
        disabled_root = mode != 2
        for key, text in (
                ("name", "名称（可选）"), ("port", "SSH 端口"),
                ("host", "设备 IP / 主机名"), ("user", "登录用户名"),
                ("password", "密码")):
            x, y = geo["labels"][key]
            canvas.create_text(x, y, text=text, anchor="w", fill="#55756F",
                               font=(FONT, 9, "bold"), tags=("ui",))
        for key, rect in geo["entries"].items():
            disabled = (key == "root" and disabled_root)
            focused = (self.focus_key == key and not disabled)
            self._draw_input(rect, focused=focused, disabled=disabled)

        # password reveal toggle inside the password field
        prect = geo["entries"]["password"]
        toggle_tag = "showpass"
        canvas.create_text(prect[2] - 28, (prect[1] + prect[3]) / 2,
                           text="隐藏" if self._show_pass else "显示",
                           fill=ACCENT, font=(FONT, 8, "bold"),
                           tags=("ui", toggle_tag))
        canvas.tag_bind(toggle_tag, "<Button-1>", lambda _e: self._toggle_show_pass())
        canvas.tag_bind(toggle_tag, "<Enter>",
                        lambda _e: canvas.configure(cursor="hand2"))
        canvas.tag_bind(toggle_tag, "<Leave>",
                        lambda _e: canvas.configure(cursor=""))

        sx, sy = geo["checks"]["save"]
        self._draw_checkbox(sx, sy, "保存密码到本机（加密）", self.var_save_pass)
        rx, ry = geo["checks"]["remember"]
        self._draw_checkbox(rx, ry, "记住这台设备", self.var_remember)

        mx, my = geo["labels"]["mode"]
        canvas.create_text(mx, my, text="权限模式（智能体本次的权限上限）", anchor="w",
                           fill="#55756F", font=(FONT, 9, "bold"), tags=("ui",))
        for value, rect in zip((1, 2, 3, 4), geo["mode_pills"]):
            selected = (mode == value)
            tag = "mode_%d" % value
            _round_rect(canvas, *rect, 11,
                        fill=ACCENT if selected else "#F7FBF9",
                        outline=ACCENT if selected else "#D2E4DF",
                        width=2 if selected else 1, tags=("ui", tag))
            canvas.create_text((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2,
                               text=MODE_SHORT[value],
                               fill="#FFFFFF" if selected else "#365B54",
                               font=(FONT, 9, "bold" if selected else "normal"),
                               tags=("ui", tag))
            canvas.tag_bind(tag, "<Button-1>",
                            lambda _e, v=value: self._select_mode(v))
            canvas.tag_bind(tag, "<Enter>",
                            lambda _e: canvas.configure(cursor="hand2"))
            canvas.tag_bind(tag, "<Leave>",
                            lambda _e: canvas.configure(cursor=""))

        dx1, dy1, dx2, dy2 = geo["desc"]
        _round_rect(canvas, dx1, dy1, dx2, dy2, 12, fill="#EDF8F4",
                    outline="#D5E9E3", width=1, tags=("ui",))
        _round_rect(canvas, dx1 + 9, dy1 + 10, dx1 + 12, dy2 - 10, 2,
                    fill="#2BA595", outline="", tags=("ui",))
        canvas.create_text(dx1 + 22, (dy1 + dy2) / 2, text=MODE_DESC.get(mode, ""),
                           anchor="w", fill="#3E625B", font=(FONT, 8),
                           width=max(100, int(dx2 - dx1 - 36)), justify="left",
                           tags=("ui",))

        root_x, root_y = geo["labels"]["root"]
        root_label = "模式 2 工作目录"
        canvas.create_text(root_x, root_y, text=root_label, anchor="w",
                           fill="#8FA9A3" if disabled_root else "#55756F",
                           font=(FONT, 9, "bold"), tags=("ui",))
        if disabled_root:
            note_x = root_x + self._measure_text(root_label, (FONT, 9, "bold")) + 8
            canvas.create_text(note_x, root_y, text="仅模式 2 可填", anchor="w",
                               fill="#94ADA7", font=(FONT, 8), tags=("ui",))

        self._draw_button(*geo["connect"], label="连接  →",
                          command=self.on_connect, kind="primary",
                          enabled=self.connect_enabled, radius=14,
                          font=(FONT, 11, "bold"), raised=True)
        self._draw_button(*geo["stop"], label="断开并停止",
                          command=self.on_disconnect, kind="secondary",
                          enabled=self.stop_enabled, radius=14,
                          font=(FONT, 9, "bold"))
        self._draw_status(geo["status"])
        footer_x, footer_y = geo["footer"]
        canvas.create_text(footer_x, footer_y,
                           text="密码仅以 Windows DPAPI 加密保存在本机 · 不会写入日志",
                           anchor="e", fill="#6F8D87", font=(FONT, 8),
                           tags=("ui",))

    def _draw_input(self, rect: Tuple[float, float, float, float],
                    focused: bool = False, disabled: bool = False) -> None:
        x1, y1, x2, y2 = rect
        fill = "#EEF5F3" if disabled else "#FFFFFF"
        if disabled:
            outline = "#D7E5E0"
        else:
            outline = ACCENT if focused else "#CFE1DB"
        _round_rect(self.canvas, x1, y1, x2, y2, 10, fill=fill,
                    outline=outline, width=2 if focused and not disabled else 1,
                    tags=("ui",))

    def _draw_checkbox(self, x: float, cy: float, text: str,
                       variable: tk.BooleanVar) -> None:
        canvas = self.canvas
        tag = "chk_%d" % self._seq
        self._seq += 1
        checked = bool(variable.get())
        _round_rect(canvas, x, cy - 9, x + 18, cy + 9, 5,
                    fill=ACCENT if checked else "#FFFFFF",
                    outline=ACCENT if checked else "#BBD6CE", width=1,
                    tags=("ui", tag))
        if checked:
            canvas.create_line(x + 4, cy, x + 7.5, cy + 3.5, x + 14, cy - 4,
                               fill="#FFFFFF", width=2, capstyle="round",
                               joinstyle="round", tags=("ui", tag))
        canvas.create_text(x + 28, cy, text=text, anchor="w", fill=INK,
                           font=(FONT, 9), tags=("ui", tag))

        def toggle(_event: Any = None) -> None:
            variable.set(not bool(variable.get()))
            self._redraw_ui()
            self._position_widgets()

        canvas.tag_bind(tag, "<Button-1>", toggle)
        canvas.tag_bind(tag, "<Enter>", lambda _e: canvas.configure(cursor="hand2"))
        canvas.tag_bind(tag, "<Leave>", lambda _e: canvas.configure(cursor=""))

    def _draw_button(self, x1: float, y1: float, x2: float, y2: float,
                     label: str, command, kind: str = "secondary",
                     enabled: bool = True, font: Optional[tuple] = None,
                     radius: float = 13, raised: bool = False) -> int:
        canvas = self.canvas
        styles = {
            "primary": ("#168779", "#1F9D8C", "#0E6B60", "#FFFFFF", "#0C5F56"),
            "secondary": ("#F1F9F6", "#E4F4EF", "#B9D8CF", "#2E554D", "#D6EAE4"),
            "mint": ("#E4F5EF", "#D5EFE7", "#BBDCD2", "#146F62", "#C7E6DD"),
            "danger": ("#FFF1F0", "#FCE4E2", "#F0CECB", "#B24A4E", "#F5D4D1"),
            "glass_dark": ("#0D3331", "#154744", "#4A8179", "#EAF8F4", "#082524"),
            "glass_gold": ("#3C3323", "#4C412D", "#C9A15B", "#F5D9A8", "#2C2518"),
            "log_ghost": ("#153F3C", "#1E504C", "#3C6C66", "#D5EDE8", "#0D2E2C"),
        }
        fill, hover, outline, fg, shadow = styles.get(kind, styles["secondary"])
        if not enabled:
            fill, outline, fg = "#EDF4F2", "#E0EBE7", "#9BB2AC"
        tag = "btn_%d" % self._seq
        self._seq += 1
        if raised and enabled:
            _round_rect(canvas, x1, y1 + 3, x2, y2 + 3, radius, fill=shadow,
                        outline="", tags=("ui", tag))
        body_y2 = y2 - 2 if raised else y2
        body = _round_rect(canvas, x1, y1, x2, body_y2, radius, fill=fill,
                           outline=outline, width=1, tags=("ui", tag))
        canvas.create_text((x1 + x2) / 2, (y1 + body_y2) / 2, text=label,
                           fill=fg, font=font or (FONT, 9, "bold"),
                           tags=("ui", tag))
        if enabled:
            canvas.tag_bind(tag, "<Button-1>", lambda _e: command())
            canvas.tag_bind(
                tag, "<Enter>",
                lambda _e: (canvas.itemconfigure(body, fill=hover),
                            canvas.configure(cursor="hand2")))
            canvas.tag_bind(
                tag, "<Leave>",
                lambda _e: (canvas.itemconfigure(body, fill=fill),
                            canvas.configure(cursor="")))
        return body

    def _draw_log_frame(self) -> None:
        assert self._layout is not None
        canvas = self.canvas
        x1, y1, x2, y2 = self._layout["log"]
        cy = y1 + 24
        canvas.create_oval(x1 + 16, cy - 4, x1 + 24, cy + 4, fill="#45C7A6",
                           outline="", tags=("ui",))
        canvas.create_text(x1 + 32, cy, text="智能体活动", anchor="w",
                           fill="#F2FBF8", font=(FONT, 11, "bold"), tags=("ui",))
        export_rect = (x2 - 116, y1 + 11, x2 - 70, y1 + 37)
        clear_rect = (x2 - 62, y1 + 11, x2 - 14, y1 + 37)
        self._draw_button(*export_rect, label="导出", command=self.export_audit_jsonl,
                          kind="log_ghost", radius=10, font=(FONT, 8))
        self._draw_button(*clear_rect, label="清空", command=self.clear_log,
                          kind="log_ghost", radius=10, font=(FONT, 8))
        path_font = (FONT, 8)
        path_text = "实时审计 · " + util.log_path()
        canvas.create_text(x1 + 16, y1 + 47, anchor="w",
                           text=self._elide_px(path_text, path_font, x2 - x1 - 32),
                           fill="#9CC3BC", font=path_font, tags=("ui",))
        inner = self._log_inner_rect()
        _round_rect(canvas, *inner, 12, fill="#0A2223", outline="#1F4A47",
                    width=1, tags=("ui",))

    def _draw_toast(self) -> None:
        if not self._toast_msg:
            return
        assert self._layout is not None
        canvas = self.canvas
        w = int(self._layout["w"])
        h = int(self._layout["h"])
        tw = int(len(self._toast_msg) * 13 + 48)
        th = 34
        x1 = (w - tw) / 2
        y1 = h - 58
        _round_rect(canvas, x1, y1, x1 + tw, y1 + th, 17, fill="#0C2B2A",
                    outline="#7DB4AB", width=1, tags=("ui",))
        canvas.create_text(w / 2, y1 + th / 2, text=self._toast_msg,
                           fill="#EFFBF8", font=(FONT, 9, "bold"), tags=("ui",))

    def _position_widgets(self, fast: bool = False) -> None:
        if self._layout is None:
            return
        if self._view != "main" or fast:
            # While dragging, hide the native Entry/Text child windows instead
            # of resizing them every frame (they repaint much slower than
            # canvas items on Windows).
            for win in self._entry_windows.values():
                try:
                    self.canvas.itemconfigure(win, state="hidden")
                except tk.TclError:
                    pass
            try:
                self.canvas.itemconfigure(self._log_window, state="hidden")
            except tk.TclError:
                pass
            return
        geo = self._layout["form_geo"]
        s = self._scale
        for key, rect in geo["entries"].items():
            win = self._entry_windows[key]
            pad = 12
            width = rect[2] - rect[0] - pad * 2
            if key == "password":
                width -= 44
            self.canvas.coords(win, rect[0] + pad, rect[1] + 2)
            self.canvas.itemconfigure(
                win, width=max(30, int(round(width * s))),
                height=max(20, int(round(34 * s))), state="normal")
            self.canvas.tag_raise(win)
        inner = self._log_inner_rect()
        iw, ih = inner[2] - inner[0], inner[3] - inner[1]
        self.canvas.coords(self._log_window, inner[0] + 10, inner[1] + 8)
        self.canvas.itemconfigure(
            self._log_window, width=max(60, int(round((iw - 20) * s))),
            height=max(30, int(round((ih - 16) * s))), state="normal")
        self.canvas.tag_raise(self._log_window)

    # -- devices -----------------------------------------------------------
    def refresh_devices(self) -> None:
        self.devices = devices.load()
        if self.current_index is not None and self.current_index >= len(self.devices):
            self.current_index = None
        if self._layout is not None:
            self._redraw_ui()
            self._position_widgets()

    def select_device(self, index: int) -> None:
        if index < 0 or index >= len(self.devices):
            return
        if self.current_index == index:
            return
        entry = self.devices[index]
        self.current_index = index
        self.var_name.set(entry.get("name") or "")
        self.var_host.set(entry.get("host") or "")
        self.var_port.set(str(entry.get("port") or 22))
        self.var_user.set(entry.get("user") or "")
        self.var_root.set(entry.get("root") or "")
        self.var_mode.set(int(entry.get("mode") or 4))
        has_secret = bool(devices.password_of(entry))
        self.var_pass.set("")
        self.var_save_pass.set(False)
        self.focus_key = None
        self.status_text = "已选择 %s%s" % (
            entry.get("name") or entry.get("host"),
            "（密码已保存，留空即沿用）" if has_secret else "（需要输入密码）")
        self.status_level = "info"
        self.on_mode_change()

    def _connect_device(self, index: int) -> None:
        if index != self.current_index:
            self.select_device(index)
        self.on_connect()

    def on_new(self) -> None:
        self.current_index = None
        for var in (self.var_name, self.var_host, self.var_user, self.var_pass,
                    self.var_root):
            var.set("")
        self.var_port.set("22")
        self.var_mode.set(3)
        self.var_remember.set(False)
        self.var_save_pass.set(False)
        self.focus_key = None
        self.status_text = "新建连接：填写 IP / 用户名 / 密码后点“连接”"
        self.status_level = "info"
        self.on_mode_change()

    def on_delete(self) -> None:
        if self.current_index is None or self.current_index >= len(self.devices):
            messagebox.showinfo("删除设备", "先在左侧选中一台已保存的设备。")
            return
        entry = self.devices[self.current_index]
        if not messagebox.askyesno(
                "删除设备",
                "确定删除“%s”？\n（只删除本机保存的记录，不影响设备本身）"
                % (entry.get("name") or entry.get("host"))):
            return
        devices.remove_at(self.current_index)
        self.on_new()
        self.refresh_devices()
        self.set_status("已删除该设备记录。", "info")

    def on_mode_change(self) -> None:
        mode = int(self.var_mode.get())
        self.var_mode_desc.set(MODE_DESC.get(mode, ""))
        self._sync_root_entry()
        if self._layout is not None:
            self._redraw_ui()
            self._position_widgets()

    def _select_mode(self, value: int) -> None:
        if int(self.var_mode.get()) == value:
            return
        self.var_mode.set(value)
        self.on_mode_change()

    def _toggle_show_pass(self) -> None:
        self._show_pass = not self._show_pass
        self.entries["password"].configure(show="" if self._show_pass else "*")
        if self._layout is not None:
            self._redraw_ui()
            self._position_widgets()

    def _scroll_devices(self, step: int) -> None:
        if not self.devices or self._layout is None:
            return
        list_rect = self._layout["device_list"]
        list_h = list_rect[3] - list_rect[1]
        capacity = max(1, int((list_h + 8) // 70))
        max_scroll = max(0, len(self.devices) - capacity)
        new_scroll = max(0, min(max_scroll, self.device_scroll + step))
        if new_scroll != self.device_scroll:
            self.device_scroll = new_scroll
            self._redraw_ui()
            self._position_widgets()

    def _on_mousewheel(self, event: tk.Event) -> None:
        if self._layout is None or self._view != "main":
            return
        x1, y1, x2, y2 = self._layout["device_list"]
        s = self._scale
        ex, ey = event.x / s, event.y / s
        if x1 <= ex <= x2 and y1 <= ey <= y2:
            step = -1 if event.delta > 0 else 1
            self._scroll_devices(step)

    # -- logging -----------------------------------------------------------
    def _tag_for(self, text: str) -> str:
        if any(word in text for word in ("失败", "拒绝", "error", "错误")):
            return "err"
        if "退出码 0" in text or "成功" in text or "已连接" in text:
            return "ok"
        if any(word in text for word in ("超时", "截断", "已断开", "已删除")):
            return "warn"
        return "info"

    def append_log(self, text: str, tag: Optional[str] = None) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", tag or self._tag_for(text))
        # Keep the Text widget bounded so long sessions stay responsive.
        line_count = int(self.log.index("end-1c").split(".")[0])
        if line_count > 600:
            self.log.delete("1.0", "%d.0" % (line_count - 500))
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.audit_records.clear()

    def audit(self, line: str) -> None:
        self.queue.put(("log", line))
        try:
            util.rotate_log()
            with open(util.log_path(), "a", encoding="utf-8") as fh:
                fh.write(line.replace("\n           ", " | ") + "\n")
        except OSError:
            pass

    def set_status(self, text: str, level: str = "info") -> None:
        self.status_text = text
        self.status_level = level
        if self._layout is not None:
            self._redraw_ui()
            self._position_widgets()

    # -- connect / stop ----------------------------------------------------
    def on_connect(self) -> None:
        if self._view != "main":
            return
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

        self.connect_enabled = False
        self.set_status("正在连接 %s@%s:%s（模式%d）…" % (
            spec["user"], spec["host"], spec["port"], spec["mode"]), "info")
        self.append_log("—— 正在连接 %s@%s:%s（模式%d）——" % (
            spec["user"], spec["host"], spec["port"], spec["mode"]), "warn")
        self.worker = threading.Thread(target=self._connect_worker, args=(spec,), daemon=True)
        self.worker.start()

    def _connect_worker(self, spec: Dict[str, Any]) -> None:
        daemon = Daemon()
        daemon.on_event = self.audit
        daemon.on_approval = self._request_approval
        daemon.on_audit = self._on_audit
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
        self.stop_enabled = False
        self.set_status("正在断开…", "warn")
        if self.daemon is not None:
            self.daemon.stop_event.set()

    def on_request_close(self) -> None:
        """Handle the window close button (tray / quit / first-time prompt)."""
        if self.closing:
            return
        choice = self._close_behavior
        if choice == CLOSE_ASK:
            choice = self._ask_close_behavior()
            if choice is None:
                return
            self._set_close_behavior(choice, redraw=False)
        if choice == CLOSE_TRAY:
            self._hide_to_tray()
            return
        if self.daemon is not None and self.daemon.busy:
            busy_choice = self._ask_busy_close()
            if busy_choice is None:
                return
            if busy_choice == CLOSE_TRAY:
                self._hide_to_tray()
                return
        self.quit_app()

    def quit_app(self) -> None:
        if self.closing:
            return
        self.closing = True
        if self._approval_done is not None:
            self._approval_done.set()
            self._approval_done = None
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass
            self._tray = None
        if self.daemon is not None:
            self.daemon.stop_event.set()
        if self.worker is not None:
            # The worker is a daemon thread; don't freeze the UI waiting for it.
            self.worker.join(timeout=0.3)
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # -- event pump --------------------------------------------------------
    def _pump(self) -> None:
        if self.closing:
            return
        self._drain_tray_events()
        if self.closing:
            return
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self.append_log(payload)
                elif kind == "opened":
                    self._on_opened(payload)
                elif kind == "error":
                    self._on_error(payload)
                elif kind == "approval":
                    self._show_approval_dialog(*payload)
                elif kind == "stopped":
                    self._on_stopped()
        except queue.Empty:
            pass
        self.root.after(120, self._pump)

    def _on_opened(self, info: Dict[str, Any]) -> None:
        self.connected = True
        self.connect_enabled = False
        self.stop_enabled = True
        self.set_status("已连接 %s@%s:%s · 模式%s · 关闭窗口可挂托盘后台运行" % (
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
        self.connect_enabled = True
        self.stop_enabled = False
        hint = getattr(exc, "hint", "") or ""
        self.append_log("连接失败：%s" % exc, "err")
        if hint:
            self.append_log("提示：%s" % hint, "warn")
        self.set_status("连接失败：%s" % exc, "err")
        messagebox.showerror("连接失败", "连接失败：%s" % exc + (("\n\n" + hint) if hint else ""))

    def _on_stopped(self) -> None:
        was_connected = self.connected
        self.connected = False
        self.worker = None
        self.daemon = None
        self.connect_enabled = True
        self.stop_enabled = False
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