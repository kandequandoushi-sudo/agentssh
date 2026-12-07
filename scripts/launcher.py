#!/usr/bin/env python3
"""agentssh interactive launcher entry point (double-click 启动rsh.cmd)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_ssh.launcher import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())