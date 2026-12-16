"""Regression tests for the 1.4.2 hardening fixes.

Covers mode 1/2 policy bypasses found in review, sudo prompt matching,
MCP notification handling, and DPAPI failure behaviour.
"""

import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

from agent_ssh import mcp, util  # noqa: E402
from agent_ssh.policy import Policy  # noqa: E402
from agent_ssh.ssh_session import (  # noqa: E402
    SU_SU_LIKE,
    SUDO_PROMPT,
    SUDO_PROMPT_STRICT,
)


def check(mode, command, force=False, root="/home/u/proj", cwd="/home/u/proj", home="/home/u"):
    return Policy(mode, root, cwd, home).check(command, force=force)


class Mode1HardeningTests(unittest.TestCase):
    def test_state_changing_commands_denied(self):
        for command in [
            "hostnamectl set-hostname evil",
            "timedatectl set-time 2020-01-01",
            "timedatectl set-local-rtc 1",
            "date 010100002026",
            "date -s '2020-01-01 00:00'",
            "git reflog expire --all",
            "git reflog delete HEAD@{0}",
            "git reflog drop --all",
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(1, command).allowed, command)

    def test_readonly_variants_still_allowed(self):
        for command in [
            "hostnamectl status",
            "hostnamectl",
            "timedatectl status",
            "timedatectl show",
            "date",
            "git reflog",
            "git reflog show HEAD",
        ]:
            with self.subTest(command=command):
                self.assertTrue(check(1, command).allowed, command)


class Mode2HardeningTests(unittest.TestCase):
    def test_cd_bypasses_denied(self):
        for command in [
            "cd -- /etc",
            "cd -P /etc",
            "cd -L /etc && rm -rf passwd",
            "cd - && rm x",
            "cd -e /etc",
            "cd /etc && rm passwd",
            "cd ../../.. && rm -rf etc",
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(2, command).allowed, command)

    def test_cd_inside_root_followed_by_later_segments(self):
        # cd src then rm foo resolves to /home/u/proj/src/foo (inside root).
        self.assertTrue(check(2, "cd src && rm -rf foo").allowed)
        # cd src then a path that escapes from the new cwd is rejected.
        self.assertFalse(check(2, "cd src && rm -rf ../../etc/passwd", force=True).allowed)
        # The tracked cwd must persist across separators.
        self.assertFalse(check(2, "cd src; cd ../..; rm x", force=True).allowed)

    def test_stdin_interpreter_code_denied(self):
        for command in [
            "python3 <<EOF\nopen('/tmp/evil','w').write('x')\nEOF",
            "cat <<'EOF' | python3\nimport os\nos.remove('/tmp/evil')\nEOF",
            "bash <<< 'rm -rf /tmp/evil'",
            "echo 'code' | python3 -",
            "python3 - <<EOF\nx\nEOF",
            "perl - <<EOF\nx\nEOF",
            "sh -s arg1",
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(2, command).allowed, command)

    def test_interpreter_script_files_still_allowed(self):
        for command in ["python3 script.py", "bash script.sh", "node app.js"]:
            with self.subTest(command=command):
                self.assertTrue(check(2, command).allowed, command)

    def test_inline_awk_denied_script_file_allowed(self):
        self.assertFalse(check(2, "awk 'BEGIN{system(\"rm -rf /tmp/evil\")}'").allowed)
        self.assertFalse(check(2, "gawk '{print}' /etc/hosts").allowed)
        self.assertTrue(check(2, "awk -f script.awk").allowed)

    def test_tar_external_program_options_denied(self):
        for command in [
            "tar --use-compress-program=sh -cf a.tar .",
            "tar --to-command=sh -xf a.tar",
            "tar -I 'sh -c id' -cf a.tar .",
            "tar -F 'sh -c id' -cf a.tar .",
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(2, command).allowed, command)

    def test_output_paths_outside_root_denied(self):
        for command in [
            "tar -czf /tmp/evil.tgz .",
            "wget --output-document=/tmp/evil http://x",
            "wget -O/tmp/evil http://x",
            "wget -P/tmp http://x",
            "curl -o/tmp/evil http://x",
            "curl -sSLo /tmp/evil http://x",
            "curl --output-dir /tmp http://x",
            "unzip -d/tmp x.zip",
            "install -d /tmp/evil",
            "install -t /tmp a",
            "gzip /tmp/evil",
            "bzip2 /tmp/evil",
            "xz /tmp/evil",
            "git -C/tmp init",
            "git -c core.fsmonitor=/tmp/x status",
            "sed -n '1w /tmp/evil' /etc/hosts",
            "sort -o /tmp/evil in.txt",
            "cp -t/tmp a",
            "make -C /tmp",
            "cmake -B/tmp",
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(2, command).allowed, command)

    def test_output_paths_inside_root_allowed(self):
        for command in [
            "tar -czf a.tgz .",
            "wget -O - http://x",
            "wget -O out.bin http://x",
            "curl -o out.txt http://x",
            "unzip -d build x.zip",
            "install -d build/out",
            "gzip -c /etc/hosts",
            "gzip file.txt",
            "sed -n '1w out.txt' in.txt",
            "sort -o out.txt in.txt",
            "make -C sub",
            "cmake -B build",
            "git -C sub status",
        ]:
            with self.subTest(command=command):
                self.assertTrue(check(2, command).allowed, command)


class SudoPromptTests(unittest.TestCase):
    def test_trailing_newline_is_not_a_prompt(self):
        for text in ["Password:\r\n", "Password:\n", "Password: \r\n"]:
            with self.subTest(text=repr(text)):
                self.assertIsNone(SUDO_PROMPT_STRICT.search(text))
                self.assertIsNone(SUDO_PROMPT.search(text))

    def test_strict_prompt_requires_user_prefix(self):
        self.assertIsNone(SUDO_PROMPT_STRICT.search("Password: "))
        self.assertTrue(SUDO_PROMPT_STRICT.search("[sudo] password for alice: "))
        self.assertTrue(SUDO_PROMPT_STRICT.search("password for alice:"))
        self.assertTrue(SUDO_PROMPT_STRICT.search("密码："))

    def test_generic_prompt_only_for_su_like_commands(self):
        self.assertTrue(SUDO_PROMPT.search("Password: "))
        self.assertTrue(SU_SU_LIKE.match("su - root"))
        self.assertTrue(SU_SU_LIKE.match("passwd"))
        self.assertIsNone(SU_SU_LIKE.match("echo Password:"))
        self.assertIsNone(SU_SU_LIKE.match("cat Password:"))


class McpProtocolTests(unittest.TestCase):
    def test_notifications_never_get_response(self):
        for message in [
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}},
            {"jsonrpc": "2.0", "method": "unknown/notification"},
        ]:
            with self.subTest(message=message):
                self.assertIsNone(mcp.handle_message(message))

    def test_request_unknown_method_still_errors(self):
        response = mcp.handle_message({"jsonrpc": "2.0", "id": 7, "method": "unknown/request"})
        self.assertEqual(response["error"]["code"], -32601)

    def test_initialize_negotiates_supported_version(self):
        response = mcp.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2999-01-01"},
        })
        self.assertIn(response["result"]["protocolVersion"], mcp.SUPPORTED_PROTOCOL_VERSIONS)

    def test_initialize_accepts_supported_request(self):
        response = mcp.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        })
        self.assertEqual(response["result"]["protocolVersion"], "2025-06-18")


class SecretStorageTests(unittest.TestCase):
    def test_dpapi_failure_does_not_fall_back_to_base64(self):
        with mock.patch.object(util.os, "name", "nt"), \
                mock.patch.object(util, "_dpapi", side_effect=RuntimeError("boom")):
            with self.assertRaises(OSError):
                util.seal_secret("top-secret")


if __name__ == "__main__":
    unittest.main()