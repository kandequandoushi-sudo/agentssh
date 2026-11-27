# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import util

VAULT_VERSION = 1


def _key(host: str, port: int, user: str) -> str:
    return "%s:%d|%s" % (host, int(port or 22), user)


class Vault:
    """Stores SSH login secrets, protected with DPAPI on Windows.

    Entries are keyed by ``host:port|user``.  The vault never hands secrets to
    agent-facing output: only the daemon reads them for reconnects / sudo.
    """

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or util.vault_path()
        data = util.read_json(self.path, None)
        if not isinstance(data, dict) or data.get("version") != VAULT_VERSION:
            data = {"version": VAULT_VERSION, "entries": {}}
        self.data: Dict[str, Any] = data

    # -- persistence -------------------------------------------------------
    def _save(self) -> None:
        util.write_json(self.path, self.data, private=True)

    # -- public API --------------------------------------------------------
    def set(self, host: str, user: str, secret: str, port: int = 22) -> None:
        entry = self.data.setdefault("entries", {}).setdefault(_key(host, port, user), {})
        entry.update(
            {
                "user": user,
                "host": host,
                "port": int(port or 22),
                "secret": util.seal_secret(secret),
                "updated": util.now_iso(),
            }
        )
        self._save()

    def get(self, host: str, user: str, port: int = 22) -> Optional[str]:
        entry = (self.data.get("entries") or {}).get(_key(host, port, user))
        if not entry:
            return None
        return util.unseal_secret(entry.get("secret"))

    def remove(self, host: str, user: str, port: int = 22) -> bool:
        entries = self.data.get("entries") or {}
        key = _key(host, port, user)
        if key in entries:
            del entries[key]
            self._save()
            return True
        return False

    def list(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for entry in (self.data.get("entries") or {}).values():
            out.append(
                {
                    "host": entry.get("host"),
                    "port": entry.get("port", 22),
                    "user": entry.get("user"),
                    "updated": entry.get("updated"),
                    "scheme": (entry.get("secret") or {}).get("scheme", "unknown"),
                }
            )
        out.sort(key=lambda item: (item.get("host") or "", item.get("user") or ""))
        return out

    def has(self, host: str, user: str, port: int = 22) -> bool:
        return _key(host, port, user) in (self.data.get("entries") or {})
