"""Windows system-tray icon for the rsh launcher (stdlib ctypes only).

The launcher keeps running when its window is hidden to the tray, so users can
leave the daemon and SSH session alive without an always-visible window.  No
third-party dependency is needed; on non-Windows platforms ``start()`` simply
returns False.
"""

from __future__ import annotations

import ctypes
import os
import queue
import threading
from ctypes import wintypes
from typing import Optional

WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_USER = 0x0400
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
TRAY_MESSAGE = WM_USER + 20

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
MF_STRING = 0x00000000
TPM_LEFTALIGN = 0x0000
TPM_RETURNCMD = 0x0100

MENU_SHOW = 1
MENU_QUIT = 2
HWND_MESSAGE = wintypes.HWND(-3)
CLASS_NAME = "RshLauncherTrayWindow"

WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HCURSOR),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


_WIN32_CACHE = None


def _win32():
    """Return configured (user32, shell32) modules, or None off Windows."""
    global _WIN32_CACHE
    if _WIN32_CACHE is not None:
        return _WIN32_CACHE
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    except OSError:
        return None

    user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.UnregisterClassW.restype = wintypes.BOOL
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
    ]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.PostMessageW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HICON
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR,
    ]
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = wintypes.BOOL
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.DestroyMenu.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL

    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    _WIN32_CACHE = (user32, shell32)
    return _WIN32_CACHE


class TrayIcon:
    """Tray icon that emits ``"show"`` / ``"quit"`` events on ``self.events``."""

    def __init__(self, icon_path: str, tooltip: str = "rsh 远程 SSH 启动器") -> None:
        self.icon_path = icon_path
        self.tooltip = (tooltip or "rsh")[:127]
        self.events: "queue.Queue[str]" = queue.Queue()
        self._ready = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self._ok = False
        self._keepref = None  # keep WNDPROC alive for the thread lifetime

    @property
    def available(self) -> bool:
        return self._ok

    def start(self) -> bool:
        if self._thread is not None:
            return self._ok
        win = _win32()
        if win is None or not os.path.isfile(self.icon_path):
            return False
        self._thread = threading.Thread(target=self._run, args=(win,), daemon=True)
        self._thread.start()
        self._ready.wait(timeout=4)
        return self._ok

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        win = _win32()
        if win is not None and self._hwnd:
            try:
                win[0].PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        thread.join(timeout=2)
        self._thread = None
        self._hwnd = None
        self._ok = False

    def _run(self, win) -> None:
        user32, shell32 = win
        hwnd = None
        icon = None
        try:
            wndproc = WNDPROC(self._wndproc)
            self._keepref = wndproc
            cls = _WNDCLASSW()
            cls.style = 0
            cls.lpfnWndProc = wndproc
            cls.hInstance = None
            cls.lpszClassName = CLASS_NAME
            user32.RegisterClassW(ctypes.byref(cls))
            hwnd = user32.CreateWindowExW(
                0, CLASS_NAME, "", 0, 0, 0, 0, 0, HWND_MESSAGE, None, None, None
            )
            if not hwnd:
                return
            self._hwnd = int(hwnd)
            icon = user32.LoadImageW(
                None, self.icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE
            )
            if not icon:
                return
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(nid)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = TRAY_MESSAGE
            nid.hIcon = icon
            nid.szTip = self.tooltip
            if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                return
            self._ok = True
            self._ready.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass
        finally:
            self._ok = False
            self._ready.set()
            try:
                if self._hwnd:
                    nid = _NOTIFYICONDATAW()
                    nid.cbSize = ctypes.sizeof(nid)
                    nid.hWnd = self._hwnd
                    nid.uID = 1
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
            try:
                if icon:
                    user32.DestroyIcon(icon)
            except Exception:
                pass
            try:
                if hwnd:
                    user32.DestroyWindow(hwnd)
                    user32.UnregisterClassW(CLASS_NAME, None)
            except Exception:
                pass

    def _wndproc(self, hwnd, msg, wparam, lparam):
        user32, _shell32 = _win32() or (None, None)
        if msg == TRAY_MESSAGE and user32 is not None:
            event = lparam & 0xFFFF
            if event == WM_LBUTTONDBLCLK:
                self.events.put("show")
            elif event == WM_RBUTTONUP:
                self._show_menu(hwnd, user32)
            return 0
        if msg == WM_CLOSE and user32 is not None:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam) if user32 else 0

    def _show_menu(self, hwnd, user32) -> None:
        pos = _POINT()
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            user32.AppendMenuW(menu, MF_STRING, MENU_SHOW, "显示窗口")
            user32.AppendMenuW(menu, MF_STRING, MENU_QUIT, "断开并退出")
            user32.SetForegroundWindow(hwnd)
            user32.GetCursorPos(ctypes.byref(pos))
            choice = user32.TrackPopupMenu(
                menu, TPM_LEFTALIGN | TPM_RETURNCMD,
                pos.x, pos.y, 0, hwnd, None,
            )
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
            if choice == MENU_SHOW:
                self.events.put("show")
            elif choice == MENU_QUIT:
                self.events.put("quit")
        finally:
            user32.DestroyMenu(menu)
