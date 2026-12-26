"""agentssh: a persistent SSH shell bridge for AI agents.

The package is intentionally split so that the CLI and the MCP server only need
the Python standard library, while the daemon (the only part that talks SSH)
requires ``paramiko``.  The daemon is launched in the foreground by the user's
launcher (``rsh start`` / double-click ``启动rsh.cmd``), which collects the
device IP / password and permission mode interactively and then prints every
agent request live.  Credentials stay in memory unless the user explicitly opts
to remember the device (then only the DPAPI-sealed secret is stored).
"""

__version__ = "1.4.10"
__all__ = ["__version__"]
