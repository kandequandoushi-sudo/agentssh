"""Minimal MCP (Model Context Protocol) stdio server exposing agentssh tools.

Messages are newline-delimited JSON-RPC 2.0 on stdin/stdout; logs go to stderr.
Works with any MCP client (Claude Desktop, Qwen Code, DSH, ...).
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
        "ssh_exec",
        "在已打开的会话里执行一条 shell 命令并返回输出、退出码和当前目录。持久会话：cd/export 会保留到下一次调用。高危命令需要用户在启动器弹窗批准，智能体不能自行放行。返回 JSON。",
        {
            "session": {"type": "string", "description": "会话名；只有一个会话时可省略"},
            "command": {"type": "string", "description": "要执行的命令，可包含管道、重定向、heredoc"},
            "timeout": {"type": "number", "description": "超时秒数，默认 120"},
            "max_output": {"type": "integer", "description": "最大输出字节数，默认 262144"},
            "background": {"type": "boolean", "description": "后台执行长命令，立即返回 job_id"},
        },
        ["command"],
    ),
    _tool(
        "ssh_job",
        "后台任务管理：list / status / log / wait / kill。配合 ssh_exec(background=true) 使用。",
        {
            "action": {"type": "string", "enum": ["list", "status", "log", "wait", "kill"]},
            "job_id": {"type": "string", "description": "任务 ID（list 时省略）"},
            "offset": {"type": "integer", "description": "log 起始字节偏移"},
            "limit": {"type": "integer", "description": "log 最大字节数"},
            "timeout": {"type": "number", "description": "wait 等待秒数，默认 60"},
        },
        ["action"],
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
        "ssh_upload",
        "把本机文件通过 SFTP 上传到远端（适合把脚本传上去再执行）。",
        {
            "session": {"type": "string"},
            "local_path": {"type": "string", "description": "本机文件路径"},
            "remote_path": {"type": "string", "description": "远端目标路径"},
            "recursive": {"type": "boolean", "description": "递归上传目录并保持相对结构，默认 false"},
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
    if name == "ssh_exec":
        timeout = float(arguments.get("timeout") or 120)
        payload: Dict[str, Any] = {
            "command": arguments.get("command") or "",
            "timeout": timeout,
            "max_output": int(arguments.get("max_output") or 262144),
            "background": bool(arguments.get("background")),
        }
        if arguments.get("session"):
            payload["session"] = arguments["session"]
        return client.exec_command(**payload)
    if name == "ssh_job":
        action = str(arguments.get("action") or "list")
        job_id = str(arguments.get("job_id") or "")
        extra: Dict[str, Any] = {}
        if action == "log":
            extra["offset"] = int(arguments.get("offset") or 0)
            extra["limit"] = int(arguments.get("limit") or 262144)
        elif action == "wait":
            extra["timeout"] = float(arguments.get("timeout") or 60)
        return client.job(action, job_id=job_id, **extra)
    if name == "ssh_list":
        return client.call("list")
    if name == "ssh_close":
        return client.call("close", payload={"session": arguments.get("session") or ""})
    if name == "ssh_upload":
        return client.call(
            "put",
            payload={
                "session": arguments.get("session"),
                "local_path": arguments.get("local_path") or "",
                "remote_path": arguments.get("remote_path") or "",
                "recursive": bool(arguments.get("recursive")),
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


# Versions whose handshake we implement.  An unknown/unsupported request must
# be answered with one we do support (MCP lifecycle spec), not echoed back.
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")


def handle_message(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    if method == "initialize":
        requested = params.get("protocolVersion") or PROTOCOL_VERSION
        agreed = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": agreed,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "agentssh", "version": __version__},
            },
        }
    # JSON-RPC notifications (no id) never get a response; unknown ones are
    # still notifications, not "method not found" errors.
    if msg_id is None or (isinstance(method, str) and method.startswith("notifications/")):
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
