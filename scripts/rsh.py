#!/usr/bin/env python3
"""agentssh CLI entry point.

The daemon must be launched by the user first (double-click 启动rsh.cmd or
``python rsh.py start``), who types the device IP/password and picks the mode.

Usage examples:
    python rsh.py start                 # interactive user launcher
    python rsh.py exec --session 172.16.153.225 "uname -a"
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_ssh.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
