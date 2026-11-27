#!/usr/bin/env python3
# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""agentssh CLI entry point (run from a source checkout).

Usage examples:
    python rsh.py open --host 192.0.2.10 --user pi --mode 2 --ask-pass
    python rsh.py exec --session pi "uname -a"
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_ssh.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
