#!/usr/bin/env python3
"""Single-binary entry point used by the packaged ``rsh.exe``.

    rsh.exe gui            -> graphical launcher (console hidden)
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

        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if not hwnd:
            return
        # Hide only a console this process exclusively owns (double-click /
        # fresh window).  When rsh is started from an existing terminal, that
        # console also hosts the user's shell — leaving it visible avoids
        # making the user's own terminal disappear.
        kernel32 = ctypes.windll.kernel32
        get_list = kernel32.GetConsoleProcessList
        get_list.argtypes = [ctypes.POINTER(ctypes.c_ulong), ctypes.c_ulong]
        get_list.restype = ctypes.c_ulong
        pids = (ctypes.c_ulong * 2)()
        count = get_list(pids, 2)
        if count <= 1:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def main() -> int:
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    args = sys.argv[1:]
    first = args[0] if args else ""
    wants_gui = first in ("gui", "start") and "--console" not in args
    if first in ("gui", "start") and "--console" in args:
        from agent_ssh.launcher import main as console_main

        return console_main()
    if wants_gui:
        _hide_console()
        from agent_ssh.gui import main as gui_main

        return gui_main()
    from agent_ssh.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    sys.exit(main())
