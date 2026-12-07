"""Form validation shared by the Tk launcher and head-less tests.

Kept free of tkinter so tests (and CI without Tk) can import it.
"""

from __future__ import annotations

from typing import Any, Dict


def parse_form(values: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the launcher form and build the spec passed to ``Daemon._open``."""
    host = (values.get("host") or "").strip()
    user = (values.get("user") or "").strip()
    if not host:
        raise ValueError("请填写设备 IP / 主机名")
    if not user:
        raise ValueError("请填写登录用户名")
    port_text = str(values.get("port") or "22").strip()
    try:
        port = int(port_text)
    except ValueError:
        raise ValueError("端口必须是数字")
    if not 1 <= port <= 65535:
        raise ValueError("端口超出范围（1-65535）")
    mode = int(values.get("mode") or 0)
    if mode not in (1, 2, 3, 4):
        raise ValueError("请选择权限模式 1-4")
    password = values.get("password") or ""
    if not password:
        raise ValueError("请填写密码")
    root = (values.get("root") or "").strip() or None
    if mode != 2:
        root = None
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "mode": mode,
        "root": root,
    }
