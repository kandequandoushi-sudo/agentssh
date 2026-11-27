# Copyright (C) 2026 agentssh contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end test for agentssh against a real Linux device.

Covers all four modes, persistence, SFTP, timeout, truncation, daemon restart,
and (temporarily) disables passwordless sudo to verify the mode-3 unlock flow.
The sudoers change is restored in a finally block.

Configure the target through environment variables (never hard-code credentials):

    RSH_E2E_HOST      SSH host of a disposable test machine (required)
    RSH_E2E_USER      login user (required)
    RSH_E2E_PASS      login password; the user must also be able to sudo with it
    RSH_E2E_SANDBOX   writable directory used as the mode-2 root
                      (default: $HOME/rsh_sandbox)

The test creates and deletes files under RSH_E2E_SANDBOX, and briefly renames
``/etc/sudoers.d/*`` files that grant NOPASSWD, restoring them afterwards.
**Only run it against a machine you are willing to let the test modify.**
"""

import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from agent_ssh import client  # noqa: E402

HOST = os.environ.get("RSH_E2E_HOST", "")
USER = os.environ.get("RSH_E2E_USER", "")
PASS = os.environ.get("RSH_E2E_PASS", "")
HOME_DIR = "/home/%s" % USER
SANDBOX = os.environ.get("RSH_E2E_SANDBOX") or HOME_DIR + "/rsh_sandbox"
SESSIONS = ["pi1", "pi2", "pi3", "pi4"]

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


def exec_on(session, command, timeout=30, max_output=None, force=False):
    payload = {"session": session, "command": command, "timeout": timeout, "force": force}
    if max_output is not None:
        payload["max_output"] = max_output
    return call("exec", **payload)


def expect_ok(name, response, exit_code=0):
    ok = bool(response.get("ok")) and (exit_code is None or response.get("exit_code") == exit_code)
    record(name, ok, response.get("error") or response.get("output", "")[:120])


def expect_denied(name, response, code="POLICY_DENIED"):
    err = response.get("error") or {}
    record(name, (not response.get("ok")) and err.get("code") == code, json.dumps(err, ensure_ascii=False)[:200])


def close_all():
    try:
        listing = call("list")
        for item in listing.get("sessions") or []:
            try:
                call("close", session=item.get("session"))
            except Exception:
                pass
    except Exception:
        pass
    for name in SESSIONS:
        try:
            call("close", session=name)
        except Exception:
            pass


sudo_restore = []


def main():
    if not (HOST and USER):
        print("set RSH_E2E_HOST and RSH_E2E_USER (and usually RSH_E2E_PASS) first")
        return 2
    close_all()
    try:
        # ---- prepare sandbox with full access -------------------------------
        r = call("open", host=HOST, user=USER, mode=4, session="pi4")
        record("open mode4", bool(r.get("ok")), r.get("error"))
        if not r.get("ok"):
            return
        cs = "rm -rf %s && mkdir -p %s/sub && echo seed > %s/sub/a.txt && ln -s /tmp %s/tmplink" % (
            SANDBOX,
            SANDBOX,
            SANDBOX,
            SANDBOX,
        )
        expect_ok("prepare sandbox", exec_on("pi4", cs))

        # ---- mode 1: read only ---------------------------------------------
        r = call("open", host=HOST, user=USER, mode=1, session="pi1")
        record("open mode1", bool(r.get("ok")), r.get("error"))
        expect_ok("mode1 ls", exec_on("pi1", "ls -la %s | head -3" % HOME_DIR))
        expect_ok("mode1 cat", exec_on("pi1", "cat /etc/os-release | head -2"))
        expect_ok("mode1 grep", exec_on("pi1", "grep -c NAME /etc/os-release"))
        expect_denied("mode1 deny rm", exec_on("pi1", "rm -rf /tmp/rsh_nope"))
        expect_denied("mode1 deny redirect", exec_on("pi1", "echo x > /tmp/rsh_nope"))
        expect_denied("mode1 deny sudo", exec_on("pi1", "sudo id"))
        expect_denied("mode1 deny find -delete", exec_on("pi1", "find . -delete"))
        expect_denied("mode1 deny pipe tee", exec_on("pi1", "ls | tee /tmp/rsh_nope"))
        record("mode1 cwd", exec_on("pi1", "pwd").get("output", "").strip() == HOME_DIR)

        # ---- mode 2: workspace jail ----------------------------------------
        r = call("open", host=HOST, user=USER, mode=2, session="pi2", root=SANDBOX)
        record("open mode2", bool(r.get("ok")), r.get("error"))
        record("mode2 root", r.get("root") == SANDBOX, r.get("root"))
        expect_ok("mode2 write", exec_on("pi2", "echo hello > test.txt && cat test.txt"))
        expect_ok("mode2 mkdir+cd", exec_on("pi2", "mkdir -p a/b && cd a/b && pwd"))
        record("mode2 cd back", exec_on("pi2", "cd ../.. && pwd").get("output", "").strip() == SANDBOX)
        expect_denied("mode2 deny cd /etc", exec_on("pi2", "cd /etc"))
        expect_denied("mode2 deny cd ..", exec_on("pi2", "cd .."))
        expect_denied("mode2 deny /tmp write", exec_on("pi2", "echo x > /tmp/rsh_escape"))
        expect_denied("mode2 deny /tmp rm", exec_on("pi2", "rm -f /tmp/rsh_escape"))
        expect_denied("mode2 deny cp out", exec_on("pi2", "cp test.txt /tmp/rsh_escape"))
        expect_denied("mode2 deny sudo", exec_on("pi2", "sudo id"))
        expect_denied("mode2 deny python -c", exec_on("pi2", "python3 -c 'print(1)'"))
        expect_denied("mode2 symlink escape", exec_on("pi2", "echo hacked > tmplink/rsh_escape2.txt"))
        record(
            "mode2 symlink really blocked",
            exec_on("pi4", "test -e /tmp/rsh_escape2.txt; echo rc=$?").get("output", "").strip() == "rc=1",
        )
        expect_ok("mode2 read outside", exec_on("pi2", "cat /etc/hostname"))

        # ---- SFTP under mode 2 ---------------------------------------------
        tmpdir = tempfile.mkdtemp(prefix="rsh_e2e_")
        local_file = os.path.join(tmpdir, "upload.txt")
        with open(local_file, "w", encoding="utf-8") as fh:
            fh.write("uploaded-content\n")
        r = call("put", session="pi2", local_path=local_file, remote_path="upload.txt")
        record("put inside root", bool(r.get("ok")), r.get("error"))
        expect_ok("put content readable", exec_on("pi2", "cat upload.txt"))
        back = os.path.join(tmpdir, "back.txt")
        r = call("get", session="pi2", remote_path="upload.txt", local_path=back)
        record("get file", bool(r.get("ok")) and open(back, encoding="utf-8").read() == "uploaded-content\n", r.get("error"))
        r = call("put", session="pi2", local_path=local_file, remote_path="/tmp/rsh_upload_escape.txt")
        expect_denied("put outside root", r)

        # ---- mode 4: full access -------------------------------------------
        expect_ok("mode4 cd /tmp", exec_on("pi4", "cd /tmp && export RSH_TEST=ok"))
        r = exec_on("pi4", "pwd; echo X=$RSH_TEST")
        record("mode4 persistence", "/tmp" in r.get("output", "") and "X=ok" in r.get("output", ""), r.get("output"))
        r = exec_on("pi4", "sleep 5", timeout=1)
        record("timeout reported", r.get("timed_out") is True, json.dumps(r)[:200])
        expect_ok("alive after timeout", exec_on("pi4", "echo alive"))
        r = exec_on("pi4", "seq 1 100000", max_output=20000)
        record("truncation", int(r.get("truncated") or 0) > 0 and len(r.get("output") or "") < 30000, r.get("truncated"))
        r = exec_on("pi4", "kill -0 $$; echo shell-alive")
        expect_ok("session shell alive", r)

        # ---- mode 3: sudo needs the user --------------------------------
        listing = exec_on("pi4", "sudo -n sh -c 'grep -l NOPASSWD /etc/sudoers.d/* 2>/dev/null'").get("output", "")
        nopasswd_files = [line.strip() for line in listing.splitlines() if line.strip().startswith("/etc/sudoers.d/")]
        record("found NOPASSWD sudoers file", bool(nopasswd_files), nopasswd_files)
        for path in nopasswd_files:
            r = exec_on("pi4", "sudo -n mv %s %s.rshbak~" % (path, path))
            if r.get("ok"):
                sudo_restore.append(path)
        record("temporarily disabled NOPASSWD", len(sudo_restore) == len(nopasswd_files), sudo_restore)
        exec_on("pi4", "sudo -k")

        r = exec_on("pi4", "sudo -n true; echo rc=$?")
        record("sudo now requires password", "rc=1" in r.get("output", ""), r.get("output"))

        r = call("open", host=HOST, user=USER, mode=3, session="pi3")
        record("open mode3", bool(r.get("ok")), r.get("error"))
        r = exec_on("pi3", "sudo id")
        expect_denied("mode3 sudo refused", r, "SUDO_PASSWORD_REQUIRED")
        record("mode3 needs_sudo flag", r.get("needs_sudo") is True, r.get("needs_sudo"))

        r = call("unlock", session="pi3", password=PASS)
        record("mode3 unlock", bool(r.get("ok")), r.get("error") or r.get("output"))
        r = exec_on("pi3", "sudo -n true; echo rc=$?")
        record("mode3 sudo cached after unlock", "rc=0" in r.get("output", ""), r.get("output"))
        r = exec_on("pi3", "sudo id")
        record("mode3 sudo works after unlock", "uid=0(root)" in r.get("output", ""), r.get("output"))

        # ---- mode 4 auto-fills sudo after the same toggle -------------------
        exec_on("pi4", "sudo -k")
        r = exec_on("pi4", "sudo id")
        record("mode4 sudo auto-filled", "uid=0(root)" in r.get("output", ""), r.get("output") or r.get("error"))

        # ---- restore sudoers ------------------------------------------------
        for path in list(sudo_restore):
            r = exec_on("pi4", "sudo mv %s.rshbak~ %s" % (path, path))
            if r.get("ok"):
                sudo_restore.remove(path)
        record("restored NOPASSWD", not sudo_restore, sudo_restore)
        r = exec_on("pi4", "sudo -n true; echo rc=$?")
        record("sudo passwordless restored", "rc=0" in r.get("output", ""), r.get("output"))

        # ---- sessions list / daemon restart ---------------------------------
        r = call("list")
        record("list sessions", r.get("count") == 4, r.get("count"))
        client.shutdown_daemon()
        time.sleep(0.5)
        r = exec_on("pi4", "echo after-daemon-restart")
        record("auto reconnect after daemon restart", r.get("ok") and "after-daemon-restart" in r.get("output", ""), json.dumps(r)[:250])

        # ---- CLI level ------------------------------------------------------
        cli = subprocess.run(
            [sys.executable, os.path.join(ROOT, "src", "rsh.py"), "exec", "--session", "pi4", "echo cli-ok"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        ok = cli.returncode == 0 and "cli-ok" in cli.stdout
        record("CLI exec", ok, cli.stdout[:200] + cli.stderr[:200])
        cli = subprocess.run(
            [sys.executable, os.path.join(ROOT, "src", "rsh.py"), "list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        record("CLI list", cli.returncode == 0 and '"ok": true' in cli.stdout, cli.stdout[:200])

    finally:
        # Always restore sudoers first.
        try:
            for path in list(sudo_restore):
                exec_on("pi4", "sudo -n mv %s.rshbak~ %s" % (path, path))
                sudo_restore.remove(path)
        except Exception as exc:
            print("RESTORE ERROR:", exc)
        try:
            exec_on("pi4", "rm -rf %s" % SANDBOX)
        except Exception:
            pass
        close_all()

    print("\n%d/%d passed" % (len(results) - failures, len(results)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
