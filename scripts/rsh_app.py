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
        if hwnd:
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
