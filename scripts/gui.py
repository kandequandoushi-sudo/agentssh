#!/usr/bin/env python3
"""agentssh graphical launcher entry point (double-click 启动rsh.cmd)."""

import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_ssh.gui import main  # noqa: E402


def _run() -> int:
    try:
        return main()
    except Exception:
        # Launched with pythonw.exe there is no console: keep a trace on disk.
        try:
            from agent_ssh import util

            with open(util.app_path("gui_error.log"), "a", encoding="utf-8") as fh:
                fh.write(traceback.format_exc() + "\n")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    sys.exit(_run())
