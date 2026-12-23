#!/usr/bin/env python3
"""Entry point used by the packaged executables.

    rsh.exe gui            -> graphical launcher (detaches from its console)
    rsh-gui.exe [gui]      -> windowed GUI launcher (no console is created)
    rsh.exe start [--console] -> same as gui, or the terminal wizard
    rsh.exe mcp            -> MCP stdio server
    rsh.exe exec "..."     -> CLI (any other arguments go to the CLI)
"""

import os
import sys


def _hide_console() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_list = kernel32.GetConsoleProcessList
        get_list.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
        get_list.restype = wintypes.DWORD
        pids = (wintypes.DWORD * 2)()
        count = get_list(pids, 2)
        # Only detach a console this process exclusively owns (double-click /
        # fresh window).  When rsh is started from an existing terminal, that
        # console also hosts the user's shell — leaving it attached avoids
        # making the user's own terminal disappear.
        if count > 1:
            return
        # Detach instead of ShowWindow: with Windows 11's default terminal
        # (ConPTY) the visible window belongs to the terminal host, so hiding
        # GetConsoleWindow() has no effect; FreeConsole ends the console
        # session and closes that blank window/tab.
        if kernel32.FreeConsole():
            return
        get_hwnd = kernel32.GetConsoleWindow
        get_hwnd.argtypes = []
        get_hwnd.restype = wintypes.HWND
        hwnd = get_hwnd()
        if hwnd:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            show = user32.ShowWindow
            show.argtypes = [wintypes.HWND, ctypes.c_int]
            show.restype = wintypes.BOOL
            show(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def main() -> int:
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    args = sys.argv[1:]
    first = args[0] if args else ""
    windowed = os.path.basename(sys.executable).lower().startswith("rsh-gui")
    wants_console_wizard = first in ("gui", "start") and "--console" in args
    if wants_console_wizard:
        from agent_ssh.launcher import main as console_main

        return console_main()
    wants_gui = (first in ("gui", "start") or (windowed and not first))
    if wants_gui:
        if not windowed:
            _hide_console()
        from agent_ssh.gui import main as gui_main

        return gui_main()
    from agent_ssh.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    sys.exit(main())
