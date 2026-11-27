# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal MCP (Model Context Protocol) stdio server exposing agentssh tools.

Messages are newline-delimited JSON-RPC 2.0 on stdin/stdout; logs go to stderr.
Works with any MCP client (Claude Desktop, Cursor, Qwen Code, ...).
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Dict, List, Optional

from . import __version__, client

PROTOCOL_VERSION = "2024-11-05"


def _tool(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": required},
    }


TOOLS: List[Dict[str, Any]] = [
    _tool(
        "ssh_open",
        "打开（或复用）一台设备的持久 SSH 会话。模式：1=只读命令；2=只允许在 root 目录内修改；3=全部允许但 sudo 需要用户手动 unlock；4=完全权限（sudo 密码自动输入）。一次 open 之后用 ssh_exec 即可，cwd/env 会保持。",
        {
            "host": {"type": "string", "description": "IP 或主机名，例如 192.0.2.10"},
            "user": {"type": "string", "description": "SSH 用户名"},
            "mode": {"type": "integer", "enum": [1, 2, 3, 4], "description": "权限模式"},
            "port": {"type": "integer", "description": "SSH 端口，默认 22"},
            "root": {"type": "string", "description": "模式2 的工作目录，默认远端 HOME"},
            "session": {"type": "string", "description": "会话名，默认由 host 生成"},
            "password": {"type": "string", "description": "SSH 密码（通常不用传，密码已保存在本地 vault）"},
            "identity": {"type": "string", "description": "SSH 私钥路径（可选）"},
        },
        ["host", "user", "mode"],
    ),
    _tool(
        "ssh_exec",
        "在已打开的会话里执行一条 shell 命令并返回输出、退出码和当前目录。持久会话：cd/export 会保留到下一次调用。返回 JSON。",
        {
            "session": {"type": "string", "description": "会话名；只有一个会话时可省略"},
            "command": {"type": "string", "description": "要执行的命令，可包含管道、重定向、heredoc"},
            "timeout": {"type": "number", "description": "超时秒数，默认 30"},
            "max_output": {"type": "integer", "description": "最大输出字节数，默认 262144"},
            "force": {"type": "boolean", "description": "模式3 下强制执行高危命令"},
        },
        ["command"],
    ),
    _tool(
        "ssh_list",
        "列出所有会话（含是否在线、模式、当前目录、工作根目录）。",
        {},
        [],
    ),
    _tool(
        "ssh_close",
        "关闭会话并释放 SSH 连接。",
        {"session": {"type": "string"}},
        ["session"],
    ),
    _tool(
        "ssh_unlock",
        "模式3：sudo 需要用户密码。此工具不能替用户输入，会返回请用户在自己终端执行 `rsh unlock --session <名字>` 的提示。",
        {"session": {"type": "string"}},
        ["session"],
    ),
    _tool(
        "ssh_upload",
        "把本机文件通过 SFTP 上传到远端（适合把脚本传上去再执行）。",
        {
            "session": {"type": "string"},
            "local_path": {"type": "string", "description": "本机文件路径"},
            "remote_path": {"type": "string", "description": "远端目标路径"},
        },
        ["local_path", "remote_path"],
    ),
    _tool(
        "ssh_download",
        "把远端文件通过 SFTP 下载到本机。",
        {
            "session": {"type": "string"},
            "remote_path": {"type": "string"},
            "local_path": {"type": "string"},
        },
        ["remote_path", "local_path"],
    ),
    _tool(
        "ssh_status",
        "查看 agentssh 守护进程状态（版本、端口、活动会话）。",
        {},
        [],
    ),
]


def _json_text(payload: Any) -> List[Dict[str, str]]:
    return [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]


def _call_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    if name == "ssh_open":
        payload = {k: arguments[k] for k in ("host", "user", "mode") if k in arguments}
        for key in ("port", "root", "session", "password", "identity"):
            if arguments.get(key) is not None:
                payload[key] = arguments[key]
        return client.call("open", payload=payload, timeout=120)
    if name == "ssh_exec":
        timeout = float(arguments.get("timeout") or 30)
        payload: Dict[str, Any] = {
            "command": arguments.get("command") or "",
            "timeout": timeout,
            "max_output": int(arguments.get("max_output") or 262144),
            "force": bool(arguments.get("force")),
        }
        if arguments.get("session"):
            payload["session"] = arguments["session"]
        return client.call("exec", payload=payload, timeout=timeout + 40)
    if name == "ssh_list":
        return client.call("list")
    if name == "ssh_close":
        return client.call("close", payload={"session": arguments.get("session") or ""})
    if name == "ssh_unlock":
        session = arguments.get("session") or ""
        return {
            "ok": False,
            "error": {
                "code": "USER_ACTION_REQUIRED",
                "message": "sudo 密码必须由用户手动输入，请让用户在自己的终端执行：rsh unlock --session %s" % session,
                "hint": "解锁后 15 分钟内该会话的 sudo 命令可用",
            },
        }
    if name == "ssh_upload":
        return client.call(
            "put",
            payload={
                "session": arguments.get("session"),
                "local_path": arguments.get("local_path") or "",
                "remote_path": arguments.get("remote_path") or "",
            },
            timeout=600,
        )
    if name == "ssh_download":
        return client.call(
            "get",
            payload={
                "session": arguments.get("session"),
                "remote_path": arguments.get("remote_path") or "",
                "local_path": arguments.get("local_path") or "",
            },
            timeout=600,
        )
    if name == "ssh_status":
        return client.call("status")
    raise ValueError("未知工具 %r" % name)


def handle_message(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    if method == "initialize":
        requested = params.get("protocolVersion") or PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": requested,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "agentssh", "version": __version__},
            },
        }
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": []}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": []}}
    if method == "tools/call":
        name = params.get("name") or ""
        arguments = params.get("arguments") or {}
        try:
            result = _call_tool(name, arguments)
            is_error = bool(isinstance(result, dict) and result.get("ok") is False)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": _json_text(result), "isError": is_error},
            }
        except client.RshError as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": _json_text({"ok": False, "error": exc.to_dict()}), "isError": True},
            }
        except Exception as exc:  # pragma: no cover - defensive
            sys.stderr.write("tools/call error: %s\n%s\n" % (exc, traceback.format_exc()))
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": _json_text({"ok": False, "error": {"code": "INTERNAL", "message": str(exc)}}), "isError": True},
            }
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": "Method not found: %s" % method},
    }


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            sys.stderr.write("invalid JSON line from client\n")
            continue
        if not isinstance(message, dict):
            continue
        try:
            response = handle_message(message)
        except Exception as exc:  # pragma: no cover - defensive
            sys.stderr.write("handler error: %s\n%s\n" % (exc, traceback.format_exc()))
            response = {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "error": {"code": -32603, "message": "Internal error: %s" % exc},
            }
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
