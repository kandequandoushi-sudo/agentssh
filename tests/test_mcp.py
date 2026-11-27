# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Smoke test for the MCP stdio server.

Needs a reachable SSH target and an already stored password; set
RSH_E2E_HOST / RSH_E2E_USER (a session named ``mcp1`` is created as mode 1).
Usage: ``python tests/test_mcp.py``
"""

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "src", "rsh_mcp.py")

HOST = os.environ.get("RSH_E2E_HOST", "")
USER = os.environ.get("RSH_E2E_USER", "")


def send(proc, message):
    proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
    proc.stdin.flush()


def read(proc):
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("MCP server closed stdout")
    return json.loads(line)


def main():
    if not (HOST and USER):
        print("set RSH_E2E_HOST and RSH_E2E_USER first")
        return 2
    proc = subprocess.Popen(
        [sys.executable, SERVER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    failures = 0

    def check(name, condition, detail=""):
        nonlocal failures
        print(("PASS  " if condition else "FAIL  ") + name + (("  | " + str(detail)[:200]) if detail else ""))
        if not condition:
            failures += 1

    try:
        send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "rsh-test", "version": "1.0"},
                },
            },
        )
        response = read(proc)
        check("initialize", response.get("result", {}).get("serverInfo", {}).get("name") == "agentssh", response)
        send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        response = read(proc)
        tools = [tool["name"] for tool in response.get("result", {}).get("tools", [])]
        check("tools/list", {"ssh_open", "ssh_exec", "ssh_list", "ssh_close", "ssh_unlock"}.issubset(set(tools)), tools)

        send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 30,
                "method": "tools/call",
                "params": {
                    "name": "ssh_open",
                    "arguments": {"host": HOST, "user": USER, "mode": 1, "session": "mcp1"},
                },
            },
        )
        response = read(proc)
        content = (response.get("result", {}).get("content") or [{}])[0].get("text", "")
        check("ssh_open", '"ok": true' in content, content[:300])

        send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "ssh_exec", "arguments": {"session": "mcp1", "command": "echo mcp-ok"}},
            },
        )
        response = read(proc)
        content = (response.get("result", {}).get("content") or [{}])[0].get("text", "")
        check("ssh_exec", "mcp-ok" in content, content[:300])

        send(proc, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ssh_list", "arguments": {}}})
        response = read(proc)
        content = (response.get("result", {}).get("content") or [{}])[0].get("text", "")
        check("ssh_list", '"sessions"' in content, content[:200])

        send(proc, {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "ssh_exec", "arguments": {"session": "mcp1", "command": "rm -rf /tmp/x"}}})
        response = read(proc)
        check("tools/call policy error shape", response.get("result", {}).get("isError") is True, response)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("\n%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
