# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""agentssh: a persistent SSH shell bridge for AI agents.

The package is intentionally split so that the CLI and the MCP server only need
the Python standard library, while the background daemon (the only part that
talks SSH) requires ``paramiko``.
"""

__version__ = "1.0.0"
__all__ = ["__version__"]
