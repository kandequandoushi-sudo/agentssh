"""Form validation shared by the Tk launcher and head-less tests.

Kept free of tkinter so tests (and CI without Tk) can import it.
"""

from __future__ import annotations

from typing import Any, Dict


def compute_layout(w: int, h: int) -> Dict[str, Any]:
    """Compute main-window panel geometry (pure, tkinter-free).

    Both side panels grow proportionally with the window width instead of
    stopping at fixed caps, while a wallpaper strip is always kept in the
    middle.  Returns virtual-canvas coordinates; the caller adds ``form_geo``.
    """
    margin = 22 if w >= 1120 else 16
    header_h, gap = 66, 14
    top, bottom = header_h, h - margin
    content_h = max(100, bottom - top)
    inner = w - 2 * margin - gap
    min_center = 100
    left_w = max(278, int(w * 0.255))
    right_w = max(430, int(w * 0.365))
    if left_w + right_w > inner - min_center:
        excess = left_w + right_w - (inner - min_center)
        right_w = max(320, right_w - excess)
        left_w = max(240, inner - min_center - right_w)
    device_x1, device_x2 = margin, margin + left_w
    devices_h = max(350, min(450, int(content_h * 0.54)))
    left = (device_x1, top, device_x2, top + devices_h)
    log = (device_x1, top + devices_h + gap, device_x2, bottom)
    form = (w - margin - right_w, top, w - margin, bottom)
    lx1, ly1, lx2, ly2 = left
    foot_btn_y = ly2 - 78
    device_list = (lx1 + 14, ly1 + 58, lx2 - 14, foot_btn_y - 12)
    return {
        "margin": margin,
        "w": w, "h": h,
        "left": left,
        "form": form,
        "log": log,
        "device_list": device_list,
        "device_buttons_y": foot_btn_y,
        "device_hint_y": ly2 - 24,
    }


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
