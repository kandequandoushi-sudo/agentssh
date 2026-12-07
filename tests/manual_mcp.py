"""Smoke test for the MCP stdio server (v1.1.0 user-launched model).

Hosts a managed daemon in-process (mode 1), then drives the MCP subprocess.
``ssh_open`` must return a USER_LAUNCH_REQUIRED guidance (agents cannot open).
"""

import json
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
SERVER = os.path.join(ROOT, "scripts", "rsh_mcp.py")

from agent_ssh import client, util  # noqa: E402
from agent_ssh.daemon import Daemon  # noqa: E402

HOST = "172.16.153.225"
USER = "zhuhaoyu-pi"


def _password():
    pw = os.environ.get("RSH_TEST_PASS")
    if pw:
        return pw
    data = util.read_json(util.vault_path(), {}) or {}
    for entry in (data.get("entries") or {}).values():
        if entry.get("host") == HOST and entry.get("user") == USER:
            secret = util.unseal_secret(entry.get("secret"))
            if secret:
                return secret
    raise SystemExit("缺少测试密码：请设置环境变量 RSH_TEST_PASS")


def send(proc, message):
    proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
    proc.stdin.flush()


def read(proc):
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("MCP server closed stdout")
    return json.loads(line)


def main():
    d = Daemon()
    d._open({"host": HOST, "user": USER, "password": _password(), "mode": 1, "port": 22})
    t = threading.Thread(target=d.serve, daemon=True)
    t.start()
    for _ in range(80):
        if client.daemon_running():
            break
        time.sleep(0.1)

    proc = subprocess.Popen(
        [sys.executable, SERVER],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", bufsize=1,
    )
    failures = 0

    def check(name, condition, detail=""):
        nonlocal failures
        print(("PASS  " if condition else "FAIL  ") + name + (("  | " + str(detail)[:200]) if detail else ""))
        if not condition:
            failures += 1

    try:
        send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                               "clientInfo": {"name": "rsh-test", "version": "1.0"}}})
        response = read(proc)
        check("initialize", response.get("result", {}).get("serverInfo", {}).get("name") == "agentssh", response)
        send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        response = read(proc)
        tools = [tool["name"] for tool in response.get("result", {}).get("tools", [])]
        check("tools/list", {"ssh_open", "ssh_exec", "ssh_list", "ssh_close", "ssh_unlock"}.issubset(set(tools)), tools)

        send(proc, {"jsonrpc": "2.0", "id": 30, "method": "tools/call",
                    "params": {"name": "ssh_open", "arguments": {}}})
        response = read(proc)
        content = (response.get("result", {}).get("content") or [{}])[0].get("text", "")
        check("ssh_open returns guidance", "USER_LAUNCH_REQUIRED" in content, content[:300])

        send(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "ssh_exec", "arguments": {"command": "cat /etc/hostname"}}})
        response = read(proc)
        content = (response.get("result", {}).get("content") or [{}])[0].get("text", "")
        check("ssh_exec", '"ok": true' in content, content[:300])

        send(proc, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ssh_list", "arguments": {}}})
        response = read(proc)
        content = (response.get("result", {}).get("content") or [{}])[0].get("text", "")
        check("ssh_list", '"sessions"' in content, content[:200])

        send(proc, {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                    "params": {"name": "ssh_exec", "arguments": {"command": "rm -rf /tmp/x"}}})
        response = read(proc)
        check("tools/call policy error shape", response.get("result", {}).get("isError") is True, response)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        d.stop_event.set()
        t.join(timeout=8)

    print("\n%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())