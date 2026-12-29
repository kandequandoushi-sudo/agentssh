from __future__ import annotations

import base64
import datetime as _dt
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, Optional, Tuple

# ---------------------------------------------------------------------------
# Application directories
# ---------------------------------------------------------------------------

APP_NAME = "rsh"


def app_home() -> str:
    """Local state directory (``%USERPROFILE%\\.rsh`` or ``~/.rsh``)."""
    override = os.environ.get("RSH_HOME")
    if override:
        path = os.path.abspath(os.path.expanduser(override))
    else:
        path = os.path.join(os.path.expanduser("~"), ".rsh")
    ensure_dir(path, private=True)
    return path


def ensure_dir(path: str, private: bool = False) -> str:
    os.makedirs(path, exist_ok=True)
    if private and os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def app_path(*parts: str) -> str:
    return os.path.join(app_home(), *parts)


def state_path() -> str:
    return app_path("daemon.json")


def vault_path() -> str:
    return app_path("vault.json")


def sessions_path() -> str:
    return app_path("sessions.json")


def known_hosts_path() -> str:
    return app_path("known_hosts")


def log_path() -> str:
    return app_path("daemon.log")


def rotate_log(limit: int = 2 * 1024 * 1024) -> None:
    """Keep daemon.log from growing without bound (best effort, 1 backup)."""
    try:
        path = log_path()
        if os.path.exists(path) and os.path.getsize(path) > limit:
            os.replace(path, path + ".1")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# JSON + atomic writes
# ---------------------------------------------------------------------------


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def atomic_write(path: str, data: bytes, private: bool = True) -> None:
    directory = os.path.dirname(os.path.abspath(path)) or "."
    ensure_dir(directory, private=private)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if private:
            # Harden the temp file only: os.replace keeps its ACL/permissions,
            # which avoids a second (slow) icacls subprocess on every write.
            harden_file(tmp)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: str, obj: Any, private: bool = True) -> None:
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"), private=private)


def harden_file(path: str) -> None:
    """Best effort: make a file readable only by the current user."""
    if os.name == "nt":
        user = os.environ.get("USERNAME") or ""
        if not user:
            return
        try:
            subprocess.run(
                ["icacls", path, "/inheritance:r", "/grant:r", user + ":F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Windows DPAPI (used to encrypt stored passwords); POSIX falls back to 0600.
# ---------------------------------------------------------------------------


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":  # pragma: no cover - exercised on Windows only
        raise RuntimeError("DPAPI is only available on Windows")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]

    def make_blob(raw: bytes):
        buf = ctypes.create_string_buffer(raw, len(raw))
        return DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.c_void_p)), buf

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    in_blob, keepalive = make_blob(data)
    out_blob = DATA_BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    ok = fn(
        ctypes.byref(in_blob),
        "agentssh" if protect else None,
        None,
        None,
        None,
        0x1,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptProtectData/CryptUnprotectData failed")
    try:
        if not out_blob.cbData or not out_blob.pbData:
            return b""
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
        del keepalive


def seal_secret(secret: str) -> Dict[str, str]:
    """Return a JSON-serialisable, at-rest protected representation.

    On Windows the password is only ever stored DPAPI-encrypted.  If DPAPI
    fails we raise instead of silently falling back to Base64, which would
    look "protected" while being trivially reversible.
    """
    raw = secret.encode("utf-8")
    if os.name == "nt":
        try:
            return {"scheme": "dpapi", "data": b64e(_dpapi(raw, True))}
        except Exception as exc:
            raise OSError("Windows DPAPI 加密失败，未保存密码：%s" % exc)
    return {"scheme": "file0600", "data": b64e(raw)}


def unseal_secret(record: Optional[Dict[str, str]]) -> Optional[str]:
    if not record or not isinstance(record, dict):
        return None
    try:
        raw = b64d(record.get("data", ""))
    except Exception:
        return None
    if record.get("scheme") == "dpapi":
        try:
            return _dpapi(raw, False).decode("utf-8")
        except Exception:
            return None
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def now_ms() -> int:
    return int(time.time() * 1000)


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def sanitize_session_name(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", (value or "").strip()).strip("-._")
    return name[:48] or "default"


def is_within(path: str, root: str) -> bool:
    """POSIX path containment check (both should already be normalised)."""
    if not root:
        return False
    if path == root:
        return True
    return path.startswith(root.rstrip("/") + "/")


def normalize_remote(path: str, cwd: str, home: str) -> str:
    """Expand ``~`` and make *path* absolute+normalised in POSIX terms."""
    path = path.strip()
    if path == "~":
        path = home
    elif path.startswith("~/"):
        path = posixpath.join(home, path[2:])
    if not path.startswith("/"):
        path = posixpath.join(cwd or home, path)
    return posixpath.normpath(path)


def local_path(path: str, cwd: Optional[str] = None) -> str:
    """Resolve a *local* path the way the caller meant it.

    The daemon runs with ``~/.rsh`` as its working directory, so relative
    paths from the CLI must be resolved against the *caller's* cwd instead.
    """
    path = os.path.expanduser((path or "").strip())
    if not path:
        return ""
    if not os.path.isabs(path):
        path = os.path.join(cwd or os.getcwd(), path)
    return os.path.abspath(path)


_ANSI_RE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"          # CSI ... final byte
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC ... BEL/ST
    r"|[PX^_][^\x1b]*(?:\x1b\\)?"     # DCS/SOS/PM/APC ... ST
    r"|[@-_]"                         # two-byte escape
    r")"
)


def strip_ansi(text: str) -> str:
    """Remove ANSI/VT escape sequences from terminal output.

    The remote shell is configured with ``TERM=dumb`` and colour variables
    cleared, but commands may still force colours (``ls --color=always``) or a
    remote ``.bashrc`` may add them back.  Stripping here is the last line of
    defence so JSON consumers never see raw ``ESC`` bytes.
    """
    if not text or "\x1b" not in text:
        return text
    return _ANSI_RE.sub("", text)


def human_bytes(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return ("%d %s" % (value, unit)) if unit == "B" else ("%.1f %s" % (value, unit))
        value /= 1024.0
    return "%d B" % n


def truncate_middle(data: bytes, limit: int) -> Tuple[bytes, int]:
    """Keep the head and tail of *data*, dropping bytes in the middle."""
    if limit <= 0 or len(data) <= limit:
        return data, 0
    if limit < 4096:
        limit = 4096
    head = int(limit * 0.6)
    tail = limit - head
    omitted = len(data) - head - tail
    separator = ("\n[... %d bytes omitted ...]\n" % omitted).encode("utf-8")
    return data[:head] + separator + data[-tail:], omitted


def reconfigure_stdio() -> None:
    """Make CLI output UTF-8 regardless of the Windows console code page."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def parse_kv_pairs(values) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in values or []:
        if "=" not in item:
            continue
        key, _, value = item.partition("=")
        out[key.strip()] = value.strip()
    return out


def tail_text(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    return text[-max_chars:]
