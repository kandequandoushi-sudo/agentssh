"""End-to-end test for agentssh/rsh 1.4.0 (user-launched daemon model).

Manual test: needs a real SSH device and is therefore NOT run by CI.

The daemon is hosted in-process (a background thread) and its single session is
created via ``Daemon._open`` — exactly what the interactive launcher does.  RPC
``open`` / ``set_mode`` must be rejected; ``exec``/``put``/``get``/``unlock`` work;
credentials stay in memory (no sessions.json / vault writes); closing the daemon
makes every call fail with DAEMON_NOT_RUNNING.

Covers all four modes, persistence, SFTP, timeout, truncation, in-memory reconnect,
and (temporarily) disables passwordless sudo to verify the mode-3 unlock flow.
The sudoers change is restored in a finally block.

Required environment (no credentials are committed):
    RSH_TEST_HOST      device IP / hostname
    RSH_TEST_USER      SSH user
    RSH_TEST_PASS      SSH password
    RSH_TEST_SANDBOX   absolute directory the test may modify
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from agent_ssh import client, util  # noqa: E402
from agent_ssh.daemon import Daemon  # noqa: E402

HOST = os.environ.get("RSH_TEST_HOST", "").strip()
USER = os.environ.get("RSH_TEST_USER", "").strip()
SANDBOX = os.environ.get("RSH_TEST_SANDBOX", "").strip()
PASS = os.environ.get("RSH_TEST_PASS", "")

if not (HOST and USER and PASS and SANDBOX):
    raise SystemExit(
        "缺少测试配置。请设置：RSH_TEST_HOST、RSH_TEST_USER、RSH_TEST_PASS、"
        "RSH_TEST_SANDBOX（一个可写的绝对目录，例如 /home/pi/rsh_sandbox）"
    )
if not SANDBOX.startswith("/"):
    raise SystemExit("RSH_TEST_SANDBOX 必须是远端绝对路径")

results = []
failures = 0


def record(name, ok, detail=""):
    global failures
    results.append((name, ok, detail))
    if not ok:
        failures += 1
    print(("PASS  " if ok else "FAIL  ") + name + (("  | " + str(detail)[:300]) if detail else ""))


def call(op, **payload):
    return client.call(op, payload=payload, timeout=180)


def exec_on(command, timeout=30, max_output=None, force=False, session=None):
    payload = {"command": command, "timeout": timeout, "force": force}
    if max_output is not None:
        payload["max_output"] = max_output
    if session:
        payload["session"] = session
    return call("exec", **payload)


def expect_ok(name, response, exit_code=0):
    ok = bool(response.get("ok")) and (exit_code is None or response.get("exit_code") == exit_code)
    record(name, ok, response.get("error") or response.get("output", "")[:120])


def expect_denied(name, response, code="POLICY_DENIED"):
    err = response.get("error") or {}
    record(name, (not response.get("ok")) and err.get("code") == code, json.dumps(err, ensure_ascii=False)[:200])


# --- in-process daemon hosting (mirrors the launcher) -------------------------
_current = None


def launch(mode, root=None):
    global _current
    stop_current()
    d = Daemon()
    d._open({"host": HOST, "user": USER, "password": PASS, "mode": mode, "root": root, "port": 22})
    t = threading.Thread(target=d.serve, daemon=True)
    t.start()
    for _ in range(80):
        if client.daemon_running():
            break
        time.sleep(0.1)
    _current = (d, t)
    return d


def stop_current():
    global _current
    if _current is None:
        return
    d, t = _current
    d.stop_event.set()
    t.join(timeout=8)
    _current = None
    time.sleep(0.2)


sudo_restore = []


def main():
    # ---- gating: no daemon yet ---------------------------------------------
    stop_current()
    try:
        call("list")
        record("no-daemon list rejected", False, "expected RshError")
    except client.RshError as exc:
        record("no-daemon list rejected", exc.code == "DAEMON_NOT_RUNNING", exc.code)

    sessions_mtime_before = os.path.getmtime(util.sessions_path()) if os.path.exists(util.sessions_path()) else None

    try:
        # ---- mode 4: full access + RPC open/set_mode rejected ---------------
        launch(4)
        r = call("open", host=HOST, user=USER, mode=1)
        expect_denied("RPC open rejected", r, "USER_LAUNCH_REQUIRED")
        r = call("set_mode", mode=1)
        expect_denied("RPC set_mode rejected", r, "USER_LAUNCH_REQUIRED")

        cs = "rm -rf %s && mkdir -p %s/sub && echo seed > %s/sub/a.txt && ln -s /tmp %s/tmplink" % (
            SANDBOX, SANDBOX, SANDBOX, SANDBOX)
        expect_ok("prepare sandbox", exec_on(cs))
        expect_ok("mode4 uname", exec_on("uname -a"))
        expect_ok("mode4 cd /tmp", exec_on("cd /tmp && export RSH_TEST=ok"))
        r = exec_on("pwd; echo X=$RSH_TEST")
        record("mode4 persistence", "/tmp" in r.get("output", "") and "X=ok" in r.get("output", ""), r.get("output"))
        r = exec_on("sleep 5", timeout=1)
        record("timeout reported", r.get("timed_out") is True, json.dumps(r)[:200])
        expect_ok("alive after timeout", exec_on("echo alive"))
        r = exec_on("seq 1 100000", max_output=20000)
        record("truncation", int(r.get("truncated") or 0) > 0 and len(r.get("output") or "") < 30000, r.get("truncated"))

        # ---- SFTP ------------------------------------------------------------
        tmpdir = tempfile.mkdtemp(prefix="rsh_e2e_")
        local_file = os.path.join(tmpdir, "upload.txt")
        with open(local_file, "w", encoding="utf-8") as fh:
            fh.write("uploaded-content\n")
        r = call("put", local_path=local_file, remote_path=os.path.join(SANDBOX, "upload.txt").replace("\\", "/"))
        record("put file", bool(r.get("ok")), r.get("error"))
        back = os.path.join(tmpdir, "back.txt")
        r = call("get", remote_path=SANDBOX + "/upload.txt", local_path=back)
        record("get file", bool(r.get("ok")) and open(back, encoding="utf-8").read() == "uploaded-content\n", r.get("error"))
        tree = os.path.join(tmpdir, "tree")
        os.makedirs(os.path.join(tree, "sub"))
        with open(os.path.join(tree, "sub", "f.txt"), "w") as fh:
            fh.write("x")
        r = call("put", local_path=tree, remote_path=SANDBOX + "/tree", recursive=True)
        record("put recursive", bool(r.get("ok")) and r.get("count") == 1, r.get("error") or r.get("count"))

        # ---- in-memory reconnect after shell death ---------------------------
        r = exec_on("kill -9 $$")
        record("shell killed -> SESSION_DEAD", (r.get("error") or {}).get("code") in ("SESSION_DEAD", "PROTOCOL_ERROR"), json.dumps(r)[:200])
        expect_ok("auto reconnect (in-memory password)", exec_on("echo reconnected"))

        # ---- temporarily disable NOPASSWD sudo -------------------------------
        listing = exec_on("sudo -n sh -c 'grep -l NOPASSWD /etc/sudoers.d/* 2>/dev/null'").get("output", "")
        nopasswd_files = [line.strip() for line in listing.splitlines() if line.strip().startswith("/etc/sudoers.d/")]
        record("found NOPASSWD sudoers file", bool(nopasswd_files), nopasswd_files)
        for path in nopasswd_files:
            r = exec_on("sudo -n mv %s %s.rshbak~" % (path, path))
            if r.get("ok"):
                sudo_restore.append(path)
        record("temporarily disabled NOPASSWD", len(sudo_restore) == len(nopasswd_files), sudo_restore)
        exec_on("sudo -k")
        r = exec_on("sudo -n true; echo rc=$?")
        record("sudo now requires password", "rc=1" in r.get("output", ""), r.get("output"))

        # ---- mode 4 auto-fills sudo ------------------------------------------
        r = exec_on("sudo id")
        record("mode4 sudo auto-filled", "uid=0(root)" in r.get("output", ""), r.get("output") or r.get("error"))

        # ---- mode 3: sudo needs the user -------------------------------------
        exec_on("sudo -k")  # clear any timestamp cached by the mode-4 sudo above
        launch(3)
        r = exec_on("sudo id")
        expect_denied("mode3 sudo refused", r, "SUDO_PASSWORD_REQUIRED")
        record("mode3 needs_sudo flag", r.get("needs_sudo") is True, r.get("needs_sudo"))
        r = call("unlock")  # no password -> must be refused (human gate)
        expect_denied("mode3 unlock without password refused", r, "PASSWORD_REQUIRED")
        r = call("unlock", password=PASS)
        record("mode3 unlock with password", bool(r.get("ok")), r.get("error") or r.get("output"))
        r = exec_on("sudo id")
        record("mode3 sudo works after unlock", "uid=0(root)" in r.get("output", ""), r.get("output"))

        # ---- restore sudoers (sudo cached after unlock) ----------------------
        for path in list(sudo_restore):
            r = exec_on("sudo mv %s.rshbak~ %s" % (path, path))
            if r.get("ok"):
                sudo_restore.remove(path)
        record("restored NOPASSWD", not sudo_restore, sudo_restore)
        r = exec_on("sudo -n true; echo rc=$?")
        record("sudo passwordless restored", "rc=0" in r.get("output", ""), r.get("output"))

        # ---- mode 1: read only -----------------------------------------------
        launch(1)
        expect_ok("mode1 ls", exec_on("ls -la . | head -3"))
        expect_ok("mode1 cat", exec_on("cat /etc/os-release | head -2"))
        expect_denied("mode1 deny rm", exec_on("rm -rf /tmp/rsh_nope"))
        expect_denied("mode1 deny redirect", exec_on("echo x > /tmp/rsh_nope"))
        expect_denied("mode1 deny sudo", exec_on("sudo id"))
        expect_denied("mode1 deny find -delete", exec_on("find . -delete"))

        # ---- mode 2: workspace jail ------------------------------------------
        launch(2, root=SANDBOX)
        r = call("list")
        record("mode2 root", (r.get("sessions") or [{}])[0].get("root") == SANDBOX, r.get("sessions"))
        expect_ok("mode2 write", exec_on("echo hello > test.txt && cat test.txt"))
        expect_ok("mode2 mkdir+cd", exec_on("mkdir -p a/b && cd a/b && pwd"))
        expect_denied("mode2 deny cd /etc", exec_on("cd /etc"))
        expect_denied("mode2 deny /tmp write", exec_on("echo x > /tmp/rsh_escape"))
        expect_denied("mode2 deny sudo", exec_on("sudo id"))
        expect_denied("mode2 deny python -c", exec_on("python3 -c 'print(1)'"))
        exec_on("cd " + SANDBOX)  # reset cwd so tmplink resolves
        expect_denied("mode2 symlink escape", exec_on("echo hacked > tmplink/rsh_escape2.txt"))
        expect_ok("mode2 read outside", exec_on("cat /etc/hostname"))
        r = call("put", local_path=local_file, remote_path="/tmp/rsh_upload_escape.txt")
        expect_denied("put outside root", r)

        # ---- no persistence --------------------------------------------------
        sessions_mtime_after = os.path.getmtime(util.sessions_path()) if os.path.exists(util.sessions_path()) else None
        record("sessions.json not rewritten", sessions_mtime_before == sessions_mtime_after,
               "%s -> %s" % (sessions_mtime_before, sessions_mtime_after))

        # ---- CLI level -------------------------------------------------------
        cli = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "rsh.py"), "exec", "echo cli-ok"],
            capture_output=True, text=True, encoding="utf-8",
        )
        record("CLI exec", cli.returncode == 0 and "cli-ok" in cli.stdout, cli.stdout[:200] + cli.stderr[:200])
        cli = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "rsh.py"), "list"],
            capture_output=True, text=True, encoding="utf-8",
        )
        record("CLI list", cli.returncode == 0 and '"ok": true' in cli.stdout, cli.stdout[:200])

        # ---- close removes the session ---------------------------------------
        r = call("close")
        record("close ok", bool(r.get("ok")), r.get("error"))
        r = exec_on("echo after-close")
        expect_denied("exec after close -> SESSION_NOT_FOUND", r, "SESSION_NOT_FOUND")

    finally:
        try:
            for path in list(sudo_restore):
                exec_on("sudo -n mv %s.rshbak~ %s" % (path, path))
                sudo_restore.remove(path)
        except Exception as exc:
            print("RESTORE ERROR:", exc)
        try:
            if client.daemon_running():
                exec_on("rm -rf %s" % SANDBOX)
        except Exception:
            pass
        stop_current()

    # ---- after shutdown: gating again ---------------------------------------
    try:
        call("list")
        record("after-shutdown list rejected", False, "expected RshError")
    except client.RshError as exc:
        record("after-shutdown list rejected", exc.code == "DAEMON_NOT_RUNNING", exc.code)

    print("\n%d/%d passed" % (len(results) - failures, len(results)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())