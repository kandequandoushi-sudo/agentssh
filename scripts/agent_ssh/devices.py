"""Saved-device book for the interactive launcher (opt-in).

The launcher asks the user, after a successful connection, whether to remember
this device.  Remembered entries live in ``~/.rsh/devices.json``; the password
is sealed with the Windows DPAPI (bound to the current Windows user) so the
file alone does not reveal it.  The daemon never reads this file — only the
launcher does, at the moment the user picks a saved device.

Entry shape::

    {"name": "树莓派", "host": "172.16.153.225", "port": 22,
     "user": "zhuhaoyu-pi", "mode": 4, "root": null,
     "secret": {"scheme": "dpapi", "data": "..."}, "updated": "..."}
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from . import util

VERSION = 1


def devices_path() -> str:
    return util.app_path("devices.json")


def load() -> List[Dict[str, Any]]:
    data = util.read_json(devices_path(), {}) or {}
    entries = data.get("devices")
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def save(entries: List[Dict[str, Any]]) -> None:
    util.write_json(devices_path(), {"version": VERSION, "devices": entries}, private=True)


def key(entry: Dict[str, Any]) -> str:
    return "%s@%s:%s" % (entry.get("user"), entry.get("host"), entry.get("port") or 22)


def upsert(entry: Dict[str, Any]) -> None:
    entries = load()
    target = key(entry)
    entry = dict(entry)
    entry["updated"] = util.now_iso()
    for index, existing in enumerate(entries):
        if key(existing) == target:
            entry.setdefault("name", existing.get("name"))
            entries[index] = entry
            break
    else:
        entry.setdefault("name", _default_name(entry))
        entries.append(entry)
    save(entries)


def remove_at(index: int) -> Optional[Dict[str, Any]]:
    """Remove the entry at *index* (0-based).  Returns the removed entry."""
    entries = load()
    if not 0 <= index < len(entries):
        return None
    removed = entries.pop(index)
    save(entries)
    return removed


def remove_all() -> int:
    entries = load()
    save([])
    return len(entries)


def password_of(entry: Optional[Dict[str, Any]]) -> Optional[str]:
    if not entry:
        return None
    return util.unseal_secret(entry.get("secret"))


def describe(entry: Dict[str, Any]) -> str:
    label = entry.get("name") or _default_name(entry)
    return "%s  %s@%s:%s  模式%s" % (
        label, entry.get("user"), entry.get("host"), entry.get("port") or 22, entry.get("mode"))


def _default_name(entry: Dict[str, Any]) -> str:
    return "%s@%s" % (entry.get("user"), entry.get("host"))


def stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
