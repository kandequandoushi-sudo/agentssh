import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from agent_ssh.policy import Policy, ParseError, parse  # noqa: E402


def check(mode, command, force=False, root="/home/u/proj", cwd="/home/u/proj", home="/home/u"):
    return Policy(mode, root, cwd, home).check(command, force=force)


class ParserTests(unittest.TestCase):
    def test_heredoc_is_skipped(self):
        parsed = parse("cat <<'EOF' > out.txt\nrm -rf /\nEOF")
        self.assertTrue(parsed.has_heredoc)
        self.assertEqual([s.words for s in parsed.segments], [["cat"]])
        self.assertEqual(parsed.segments[0].redirects[0].target, "out.txt")

    def test_multiple_heredocs(self):
        parsed = parse("cat <<A <<B\n1\nA\n2\nB")
        self.assertEqual(len(parsed.segments), 1)

    def test_operators(self):
        parsed = parse("ls; pwd && whoami | grep u")
        self.assertEqual([s.words[0] for s in parsed.segments], ["ls", "pwd", "whoami", "grep"])

    def test_unterminated_quote(self):
        with self.assertRaises(ParseError):
            parse("echo 'oops")

    def test_background(self):
        parsed = parse("sleep 1 &")
        self.assertTrue(parsed.segments[0].background)


class Mode1Tests(unittest.TestCase):
    def test_allowed_reads(self):
        for command in [
            "ls -la",
            "cat /etc/os-release",
            "grep -rn TODO .",
            "git status",
            "git log --oneline -5",
            "find . -name '*.py'",
            "systemctl status ssh",
            "journalctl -u ssh -n 20",
            "echo hi",
            'cat <<EOF\nhello\nEOF',
            "ls | grep py",
        ]:
            with self.subTest(command=command):
                self.assertTrue(check(1, command).allowed, command)

    def test_denied(self):
        for command in [
            "rm x",
            "echo hi > f",
            "ls >> log",
            "find . -delete",
            "find . -exec rm {} ;",
            "sudo ls",
            "ls | tee f",
            "sort -o out in",
            "uniq a b",
            "systemctl restart ssh",
            "git push",
            "date -s now",
            "python3 -c 'print(1)'",
            "$(id)",
            "`id`",
            "ls; rm x",
            "awk '{print}' f",
            "sed -i s/a/b/ f",
            "tee f",
            "cat f 2> err",
        ]:
            with self.subTest(command=command):
                decision = check(1, command)
                self.assertFalse(decision.allowed, command)
                self.assertEqual(decision.code, "POLICY_DENIED", command)

    def test_subshell_denied(self):
        self.assertFalse(check(1, "(cd /; rm x)").allowed)


class Mode2Tests(unittest.TestCase):
    def test_allowed(self):
        for command in [
            "ls",
            "cat /etc/hosts",
            "mkdir -p src",
            "touch a.txt",
            "echo x > out.txt",
            "echo x > /dev/null",
            "echo x 2>/dev/null",
            "rm -rf build",
            "cd src",
            "make",
            "git status",
            "python3 script.py",
            "cp /etc/hosts ./h",
            "sed -i s/a/b/ file.txt",
            "find . -name x",
            "tar -czf a.tgz .",
        ]:
            with self.subTest(command=command):
                self.assertTrue(check(2, command).allowed, command)

    def test_write_paths_collected(self):
        decision = check(2, "rm -rf build src/x; echo hi > out.txt")
        self.assertTrue(decision.allowed)
        self.assertIn("/home/u/proj/build", decision.write_paths)
        self.assertIn("/home/u/proj/src/x", decision.write_paths)
        self.assertIn("/home/u/proj/out.txt", decision.write_paths)

    def test_denied(self):
        for command in [
            "rm /etc/x",
            "echo x > /tmp/x",
            "echo x > /dev/shm/y",
            "cd /etc",
            "cd ../other",
            "sudo id",
            "apt install x",
            'bash -c "rm -rf /"',
            "cp x /tmp/y",
            "find / -delete",
            "ln -s /etc/passwd link",
            "python3 -c 'print(1)'",
            "pip install requests",
            "git push",
            "rm -rf *",
            "cd ..",
        ]:
            with self.subTest(command=command):
                decision = check(2, command)
                self.assertFalse(decision.allowed, command)

    def test_rm_star_needs_force(self):
        self.assertFalse(check(2, "rm -rf *").allowed)
        self.assertTrue(check(2, "rm -rf *", force=True).allowed)

    def test_glob_inside_root(self):
        self.assertTrue(check(2, "rm -f *.log").allowed)
        self.assertFalse(check(2, "rm -f /tmp/*.log").allowed)


class Mode34Tests(unittest.TestCase):
    def test_mode3_sudo_needs_password_but_allowed(self):
        decision = check(3, "sudo apt update")
        self.assertTrue(decision.allowed)
        self.assertTrue(decision.needs_sudo)

    def test_mode3_dangerous_requires_force(self):
        self.assertFalse(check(3, "rm -rf /").allowed)
        self.assertEqual(check(3, "rm -rf /").code, "DANGEROUS_COMMAND")
        self.assertTrue(check(3, "rm -rf /", force=True).allowed)

    def test_mode4_unrestricted(self):
        self.assertTrue(check(4, "rm -rf /").allowed)
        self.assertTrue(check(4, "sudo systemctl restart ssh").allowed)
        self.assertTrue(check(4, "sudo systemctl restart ssh").needs_sudo)

    def test_session_killers(self):
        for mode in (1, 2, 3, 4):
            self.assertFalse(check(mode, "exit").allowed)
            self.assertFalse(check(mode, "logout").allowed)


class RegressionTests(unittest.TestCase):
    """Every case here was a real bypass or false positive before 1.3.1."""

    def test_mode1_git_mutations_denied(self):
        for command in [
            "git branch -D master",
            "git branch new-branch",
            "git branch -f main HEAD",
            "git branch -u origin/main",
            "git tag v9",
            "git tag -d v1",
            "git diff --output=/tmp/leak",
            "git show --output=/tmp/leak",
            "git -c core.pager='touch /tmp/p' log",
            "git -p log",
            "git grep -O vim foo",
            "git config user.name evil",
            "git remote add origin http://x",
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(1, command).allowed, command)

    def test_mode1_git_reads_allowed(self):
        for command in [
            "git status",
            "git log --oneline -5",
            "git log -p",
            "git diff HEAD",
            "git branch -a",
            "git branch --contains HEAD",
            "git tag -l 'v*'",
            "git remote -v",
            "git config --get user.name",
            "git rev-list --all",
        ]:
            with self.subTest(command=command):
                self.assertTrue(check(1, command).allowed, command)

    def test_mode1_assignments_and_redirects(self):
        self.assertFalse(check(1, "GIT_PAGER='touch /tmp/x' git log").allowed)
        self.assertFalse(check(1, "FOO=bar").allowed)
        self.assertTrue(check(1, "ls 2>&1").allowed)
        self.assertTrue(check(1, "cat f > /dev/null").allowed)
        self.assertFalse(check(1, "cat f > out").allowed)
        self.assertFalse(check(1, "cat f 2> err").allowed)

    def test_mode2_attached_inline_code_denied(self):
        for command in [
            "python3 -c'print(1)'",
            'python3 -c"print(1)"',
            'bash -lc "touch /tmp/x"',
            "sh -ec 'touch /tmp/x'",
            "perl -we 'unlink q(/tmp/x)'",
            "ruby -e 'File.write(\"/tmp/x\", \"\")'",
            "node --eval=\"require('fs').writeFileSync('/tmp/x','')\"",
            "php -r 'file_put_contents(\"/tmp/x\",\"\");'",
            'pwsh -Command "Remove-Item /tmp/x"',
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(2, command).allowed, command)
        self.assertTrue(check(2, "python3 script.py").allowed)
        self.assertTrue(check(2, "bash script.sh").allowed)

    def test_mode2_wrappers(self):
        self.assertFalse(check(2, "command cd /etc").allowed)
        self.assertFalse(check(2, "builtin cd /etc").allowed)
        self.assertFalse(check(2, "command cd /tmp && touch x").allowed)
        self.assertFalse(check(2, "command rm -rf /etc/x").allowed)
        self.assertFalse(check(2, "builtin eval 'rm -rf /'").allowed)
        self.assertTrue(check(2, "command cd src").allowed)
        self.assertTrue(check(2, "command -v rm").allowed)

    def test_mode2_git_write_paths(self):
        for command in [
            "git config --global user.name evil",
            "git config --system user.name evil",
            "git init /etc/repo",
            "git archive -o /tmp/a.tar HEAD",
            "git format-patch -o /tmp HEAD~1",
            "git bundle create /tmp/a.bundle --all",
            "git worktree add /tmp/wt",
            "git clone --separate-git-dir=/etc/g repo",
            "git --git-dir=/etc/g status",
            "git clone repo /etc/x",
        ]:
            with self.subTest(command=command):
                self.assertFalse(check(2, command).allowed, command)
        self.assertTrue(check(2, "git config user.name me").allowed)
        self.assertTrue(check(2, "git config --global --get user.name").allowed)
        self.assertTrue(check(2, "git init repo").allowed)

    def test_mode2_root_deletion_requires_force(self):
        force_allowed = [
            "rm -rf .",
            "rm -rf *",
            "rm -f *",
            "rm -rf /home/u/proj/*",
            "find . -delete",
        ]
        outside_root = [
            "rm -rf ~",
            "rm -rf /home/u",
            "shred -u ~",
        ]
        for command in force_allowed + outside_root:
            with self.subTest(command=command):
                decision = check(2, command)
                self.assertFalse(decision.allowed, command)
                self.assertEqual(decision.code, "DANGEROUS_COMMAND", command)
        for command in force_allowed:
            with self.subTest(command=command, force=True):
                self.assertTrue(check(2, command, force=True).allowed, command)
        for command in outside_root:
            with self.subTest(command=command, force=True):
                self.assertFalse(check(2, command, force=True).allowed, command)
        # With the default root == home, force can clear the workspace itself.
        self.assertTrue(check(2, "rm -rf ~", force=True, root="/home/u", cwd="/home/u").allowed)
        self.assertTrue(check(2, "rm -f *.log").allowed)
        self.assertTrue(check(2, "rm -rf build").allowed)
        self.assertTrue(check(2, "rm -rf sub/*").allowed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
