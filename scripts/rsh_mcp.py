#!/usr/bin/env python3
"""MCP stdio server entry point.

Configure your MCP client to run:
    python <this-dir>/rsh_mcp.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_ssh.mcp import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
