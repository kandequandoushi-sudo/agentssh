"""Command policy engine for the four agentssh permission modes.

Modes
-----
1. read-only     : only an allow-list of inspection commands, no writes at all.
2. workspace     : arbitrary commands, but every path that is *modified* must
                   stay inside the session root (default: remote home).
3. supervised    : anything goes, except ``sudo`` which needs the user to type
                   the password once via ``rsh unlock`` (and sudo's own cache).
4. full          : anything goes; the stored password is fed to sudo prompts.

The policy is a *guard-rail*, not a security sandbox: the agent runs as the
same local user as the daemon.  It is designed to stop accidents and prompt
injection, not a determined attacker.  That is stated in the docs as well.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from . import util


class ParseError(Exception):
    pass


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class Redirect:
    op: str  # '>', '>>', '>|', '&>', '&>>', '<', '<<', '<<<', '2>', '>&', ...
    target: str


@dataclass
class SimpleCommand:
    words: List[str] = field(default_factory=list)
    redirects: List[Redirect] = field(default_factory=list)
    background: bool = False


@dataclass
class Parsed:
    segments: List[SimpleCommand]
    has_substitution: bool = False
    has_subshell: bool = False
    has_heredoc: bool = False
    raw: str = ""


@dataclass
class Decision:
    allowed: bool
    code: str = ""
    message: str = ""
    hint: str = ""
    needs_sudo: bool = False
    dangerous: bool = False
    write_paths: List[str] = field(default_factory=list)
    parsed: Optional[Parsed] = None


# ---------------------------------------------------------------------------
# Lexer / parser
# ---------------------------------------------------------------------------

_REDIR_BASES = (">>", ">|", "&>>", "&>", "<<<", "<<-", "<<", ">&", ">", "<")


def _redir_kind(op: str) -> Optional[str]:
    base = op.lstrip("0123456789")
    for candidate in _REDIR_BASES:
        if base == candidate:
            return candidate
    return None


def _read_heredoc_delimiter(command: str, i: int) -> Tuple[str, int]:
    n = len(command)
    while i < n and command[i] in " \t":
        i += 1
    if i >= n or command[i] == "\n":
        raise ParseError("heredoc 缺少结束标记")
    parts: List[str] = []
    while i < n and command[i] not in " \t\r\n":
        ch = command[i]
        if ch in "'\"":
            quote = ch
            i += 1
            while i < n and command[i] != quote:
                parts.append(command[i])
                i += 1
            if i >= n:
                raise ParseError("heredoc 结束标记引号未闭合")
            i += 1
        elif ch == "\\" and i + 1 < n:
            parts.append(command[i + 1])
            i += 2
        else:
            parts.append(ch)
            i += 1
    return "".join(parts), i


def _skip_heredoc_bodies(command: str, i: int, pending: List[Tuple[str, bool]]) -> int:
    n = len(command)
    for delimiter, strip_tabs in pending:
        found = False
        while i <= n:
            line_end = command.find("\n", i)
            if line_end < 0:
                line_end = n
            line = command[i:line_end]
            if strip_tabs:
                line = line.lstrip("\t")
            if line.rstrip("\r") == delimiter:
                i = min(line_end + 1, n)
                found = True
                break
            if line_end >= n:
                break
            i = line_end + 1
        if not found:
            raise ParseError("heredoc 未找到结束标记 %r" % delimiter)
    return i


def lex(command: str) -> Tuple[List[Tuple[str, str]], bool, bool]:
    tokens: List[Tuple[str, str]] = []
    has_sub = False
    has_heredoc = False
    pending_heredocs: List[Tuple[str, bool]] = []
    buf: List[str] = []
    i, n = 0, len(command)

    def flush() -> None:
        if buf:
            tokens.append(("word", "".join(buf)))
            del buf[:]

    while i < n:
        c = command[i]
        if c == "\\":
            if i + 1 < n:
                buf.append(command[i + 1])
                i += 2
            else:
                buf.append("\\")
                i += 1
            continue
        if c == "'":
            j = command.find("'", i + 1)
            if j < 0:
                raise ParseError("单引号未闭合")
            buf.append(command[i + 1 : j])
            i = j + 1
            continue
        if c == '"':
            i += 1
            closed = False
            while i < n:
                d = command[i]
                if d == "\\" and i + 1 < n and command[i + 1] in '"\\$`':
                    buf.append(command[i + 1])
                    i += 2
                    continue
                if d == '"':
                    i += 1
                    closed = True
                    break
                if d == "`":
                    has_sub = True
                if d == "$" and i + 1 < n and command[i + 1] == "(":
                    has_sub = True
                buf.append(d)
                i += 1
            if not closed:
                raise ParseError("双引号未闭合")
            continue
        if c in " \t\r":
            flush()
            i += 1
            continue
        if c == "\n":
            flush()
            tokens.append(("op", "\n"))
            i += 1
            if pending_heredocs:
                i = _skip_heredoc_bodies(command, i, pending_heredocs)
                pending_heredocs.clear()
            continue
        if c in ";&|":
            if command.startswith("&&", i):
                flush()
                tokens.append(("op", "&&"))
                i += 2
            elif command.startswith("||", i):
                flush()
                tokens.append(("op", "||"))
                i += 2
            elif command.startswith("|&", i):
                flush()
                tokens.append(("op", "|&"))
                i += 2
            elif command.startswith(";;", i):
                flush()
                tokens.append(("op", ";;"))
                i += 2
            elif command.startswith(";&", i):
                flush()
                tokens.append(("op", ";&"))
                i += 2
            elif c == "&":
                if command.startswith("&>>", i):
                    flush()
                    tokens.append(("op", "&>>"))
                    i += 3
                elif command.startswith("&>", i):
                    flush()
                    tokens.append(("op", "&>"))
                    i += 2
                else:
                    flush()
                    tokens.append(("op", "&"))
                    i += 1
            elif c == "|":
                flush()
                tokens.append(("op", "|"))
                i += 1
            else:
                flush()
                tokens.append(("op", ";"))
                i += 1
            continue
        if c in "()":
            flush()
            tokens.append(("op", c))
            i += 1
            continue
        if c in "<>":
            fd = ""
            if buf and "".join(buf).isdigit() and len(buf) <= 3:
                fd = "".join(buf)
                del buf[:]
            flush()
            op: str
            if c == ">" and command.startswith(">&", i):
                op = fd + ">&"
                i += 2
            elif c == ">":
                if command.startswith(">>", i):
                    op = fd + ">>"
                    i += 2
                elif command.startswith(">|", i):
                    op = fd + ">|"
                    i += 2
                else:
                    op = fd + ">"
                    i += 1
            else:
                if command.startswith("<<<", i):
                    op = fd + "<<<"
                    i += 3
                elif command.startswith("<<-", i):
                    op = fd + "<<-"
                    i += 3
                elif command.startswith("<<", i):
                    op = fd + "<<"
                    i += 2
                else:
                    op = fd + "<"
                    i += 1
            tokens.append(("op", op))
            if _redir_kind(op) in ("<<", "<<-"):
                has_heredoc = True
                delimiter, i = _read_heredoc_delimiter(command, i)
                pending_heredocs.append((delimiter, _redir_kind(op) == "<<-"))
            continue
        if c == "$" and command.startswith("$(", i):
            has_sub = True
        if c == "`":
            has_sub = True
        buf.append(c)
        i += 1

    flush()
    if pending_heredocs:
        raise ParseError("heredoc 未找到正文")
    return tokens, has_sub, has_heredoc


def parse(command: str) -> Parsed:
    tokens, has_sub, has_heredoc = lex(command)
    segments: List[SimpleCommand] = []
    current = SimpleCommand()
    pending: Optional[str] = None
    has_subshell = False

    def finalize() -> None:
        nonlocal current
        if current.words or current.redirects:
            segments.append(current)
        current = SimpleCommand()

    for kind, value in tokens:
        if kind == "op":
            redirect_base = _redir_kind(value)
            if redirect_base is not None:
                if redirect_base in ("<<", "<<-"):
                    # Delimiter and body were already consumed by the lexer.
                    continue
                if pending is not None:
                    raise ParseError("重定向缺少目标")
                pending = value
                continue
            if value in ("&&", "||", "|", "|&", ";", "\n", ";;", ";&"):
                finalize()
                continue
            if value == "&":
                finalize()
                if segments:
                    segments[-1].background = True
                continue
            if value in ("(", ")"):
                has_subshell = True
                finalize()
                continue
            raise ParseError("不支持的操作符 %r" % value)
        if pending is not None:
            current.redirects.append(Redirect(pending, value))
            pending = None
        else:
            current.words.append(value)

    if pending is not None:
        raise ParseError("重定向缺少目标")
    finalize()
    return Parsed(
        segments=segments,
        has_substitution=has_sub,
        has_subshell=has_subshell,
        has_heredoc=has_heredoc,
        raw=command,
    )


# ---------------------------------------------------------------------------
# Command tables
# ---------------------------------------------------------------------------

READ_COMMANDS = {
    "ls",
    "cat",
    "tac",
    "head",
    "tail",
    "grep",
    "egrep",
    "fgrep",
    "zgrep",
    "find",
    "stat",
    "file",
    "du",
    "df",
    "ps",
    "pgrep",
    "pstree",
    "free",
    "vmstat",
    "uptime",
    "uname",
    "hostname",
    "hostnamectl",
    "whoami",
    "id",
    "groups",
    "pwd",
    "echo",
    "printf",
    "wc",
    "sort",
    "uniq",
    "cut",
    "tr",
    "nl",
    "column",
    "tree",
    "basename",
    "dirname",
    "realpath",
    "readlink",
    "sha256sum",
    "sha1sum",
    "sha512sum",
    "md5sum",
    "lsblk",
    "lscpu",
    "lspci",
    "lsusb",
    "dmesg",
    "journalctl",
    "systemctl",
    "ip",
    "ifconfig",
    "ss",
    "netstat",
    "ping",
    "ping6",
    "traceroute",
    "date",
    "timedatectl",
    "last",
    "lastlog",
    "who",
    "w",
    "users",
    "env",
    "printenv",
    "which",
    "type",
    "command",
    "ldd",
    "strings",
    "od",
    "xxd",
    "hexdump",
    "comm",
    "diff",
    "cmp",
    "jq",
    "yq",
    "git",
}

# Commands that must never run in mode 2 (they either escalate privileges or
# write outside any workspace by design).
MODE2_DENY = {
    "sudo",
    "su",
    "doas",
    "pkexec",
    "runuser",
    "nsenter",
    "unshare",
    "chroot",
    "mount",
    "umount",
    "swapoff",
    "swapon",
    "mkswap",
    "fdisk",
    "parted",
    "sgdisk",
    "wipefs",
    "blkdiscard",
    "losetup",
    "cryptsetup",
    "docker",
    "podman",
    "systemd-run",
    "systemctl",
    "service",
    "init",
    "telinit",
    "reboot",
    "shutdown",
    "poweroff",
    "halt",
    "kexec",
    "modprobe",
    "insmod",
    "rmmod",
    "iptables",
    "ip6tables",
    "nft",
    "ufw",
    "firewall-cmd",
    "sysctl",
    "crontab",
    "at",
    "batch",
    "passwd",
    "chpasswd",
    "usermod",
    "useradd",
    "userdel",
    "groupadd",
    "groupdel",
    "gpasswd",
    "visudo",
    "sudoedit",
    "ssh",
    "scp",
    "sftp",
    "rsync",
    "nc",
    "ncat",
    "netcat",
    "socat",
    "telnet",
    "ftp",
    "tftp",
    "apt",
    "apt-get",
    "aptitude",
    "dpkg",
    "snap",
    "flatpak",
    "pip",
    "pip3",
    "npm",
    "pnpm",
    "yarn",
    "gem",
    "cargo",
    "go",
    "conda",
    "mamba",
    "brew",
    "pacman",
    "yum",
    "dnf",
    "zypper",
    "apk",
    "eval",
    "source",
    ".",
    "exec",
    "env",
    "xargs",
    "watch",
    "timeout",
    "nohup",
    "setsid",
    "strace",
    "ltrace",
    "gdb",
    "perf",
    "script",
    "expect",
    "ssh-keyscan",
    "ssh-keygen",
    "chattr",
    "setfacl",
    "setcap",
    "setfattr",
    "chsh",
    "chfn",
    "newgrp",
    "sg",
}

# Interpreters invoked with an inline program are impossible to inspect.
# (letters, long_options): a short option is rejected when *any* of its letters
# appears in the option cluster, so ``-c'code'`` and ``bash -lc 'code'`` are
# caught as well as the plain ``-c code`` form.
MODE2_INLINE_DENY = {
    "python": (("c",), ()),
    "python3": (("c",), ()),
    "python2": (("c",), ()),
    "perl": (("e", "E"), ()),
    "ruby": (("e",), ()),
    "node": (("e",), ("--eval",)),
    "php": (("r",), ()),
    "bash": (("c",), ()),
    "sh": (("c",), ()),
    "zsh": (("c",), ()),
    "dash": (("c",), ()),
    "fish": (("c",), ()),
    "pwsh": (("c",), ("-Command",)),
    "powershell": (("c",), ("-Command",)),
}

WRITE_PATH_COMMANDS = {
    "rm",
    "rmdir",
    "touch",
    "mkdir",
    "chmod",
    "chown",
    "chgrp",
    "truncate",
    "ln",
    "tee",
    "dd",
    "cp",
    "mv",
    "install",
    "sed",
    "sort",
    "uniq",
    "tar",
    "unzip",
    "zip",
    "curl",
    "wget",
    "find",
    "make",
    "cmake",
    "shred",
    "mkfifo",
    "mknod",
    "gzip",
    "gunzip",
    "bzip2",
    "bunzip2",
    "xz",
    "unxz",
    "zstd",
    "unzstd",
}

# Git subcommands that only read.  Mutating subcommands are deliberately absent.
GIT_READONLY_SUBCOMMANDS = {
    "status",
    "log",
    "diff",
    "show",
    "branch",
    "tag",
    "rev-parse",
    "rev-list",
    "describe",
    "ls-files",
    "ls-tree",
    "blame",
    "remote",
    "config",
    "shortlog",
    "reflog",
    "cat-file",
    "grep",
    "show-ref",
    "for-each-ref",
    "merge-base",
    "count-objects",
    "verify-commit",
    "verify-tag",
    "name-rev",
    "check-ignore",
    "check-attr",
}

# Flags that turn ``git branch`` / ``git tag`` into a write operation.
GIT_BRANCH_TAG_MUTATING = {
    "-d",
    "-D",
    "--delete",
    "-m",
    "-M",
    "--move",
    "-c",
    "-C",
    "--copy",
    "-f",
    "--force",
    "-u",
    "--set-upstream-to",
    "--unset-upstream",
    "--edit-description",
    "--create-reflog",
}

# Read-only selectors that make positional arguments safe for branch/tag.
GIT_READ_SELECTORS = {
    "-l",
    "--list",
    "--contains",
    "--merged",
    "--no-merged",
    "--points-at",
    "--format",
    "--sort",
    "--columns",
    "--omit-empty",
    "-a",
    "--all",
    "-r",
    "--remotes",
    "-v",
    "-vv",
    "--verbose",
    "--show-current",
    "--no-color",
    "--color",
    "--verify",
}

SESSION_KILLERS = {"exit", "logout", "exec"}

# Patterns that are destructive enough to be worth an explicit --force.
DANGEROUS_PATTERNS = [
    r"\brm\s+(?:-[A-Za-z]*\s+)*-?[rRf]{1,2}[A-Za-z]*\s+/(?:\s|$|\*)",
    r"\brm\s+--no-preserve-root\b",
    r"\bmkfs(?:\.[A-Za-z0-9]+)?\b",
    r"\bdd\b[^\n]*\bof\s*=\s*/dev/(?:sd|nvme|mmcblk|hd|vd|disk)",
    r">\s*/dev/(?:sd|nvme|mmcblk|hd|vd)",
    r"\bchmod\s+-R\s+777\s+/(?:\s|$)",
    r"\bchown\s+-R\s+\S+\s+/(?:\s|$)",
    r"\bshred\b[^\n]*/dev/",
    r"\bwipefs\b",
    r"\bblkdiscard\b",
    r":\s*\(\s*\)\s*\{.*\|\s*:\s*&",
    r"\brm\s+(?:-[A-Za-z]+\s+)*[^\n]*\s+\*(?:\s|$)",
    r"\b(?:shutdown|reboot|poweroff|halt)\b",
    r"\b(?:init|telinit)\s+[06]\b",
    r"\bfind\b[^\n]*\s-delete\b",
]

_DANGEROUS_RE = [re.compile(p) for p in DANGEROUS_PATTERNS]

_SAFE_SINKS = {"/dev/null", "/dev/zero", "/dev/stdout", "/dev/stderr", "/dev/tty"}


def _basename(word: str) -> str:
    return posixpath.basename(word.rstrip("/")) or word


def _strip_assignments(words: Sequence[str]) -> Tuple[List[str], List[str]]:
    """Split leading ``FOO=bar`` environment assignments from the command."""
    prefix: List[str] = []
    index = 0
    assignment = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
    while index < len(words) and assignment.match(words[index]):
        prefix.append(words[index])
        index += 1
    return list(words[index:]), prefix


def _skip_global_options(words: Sequence[str], with_value: Sequence[str]) -> int:
    """Return the index of the first non-option word, skipping known options."""
    index = 0
    while index < len(words):
        word = words[index]
        if word in with_value:
            index += 2
            continue
        if word.startswith("-") and word != "-":
            index += 1
            continue
        break
    return index


def _has_inline_option(name: str, args: Sequence[str]) -> bool:
    """Detect interpreter inline-code flags, including attached/clustered forms."""
    spec = MODE2_INLINE_DENY.get(name)
    if not spec:
        return False
    letters, long_options = spec
    for arg in args:
        if not isinstance(arg, str) or not arg.startswith("-") or arg == "-":
            continue
        lowered = arg.lower()
        if arg.startswith("--"):
            base = lowered.split("=", 1)[0]
            for option in long_options:
                if base == option.lower():
                    return True
            continue
        body = arg[1:]
        if letters and any(letter in body for letter in letters):
            return True
        for option in long_options:
            if lowered == option.lower():
                return True
    return False


# awk programs live on the command line unless ``-f script.awk`` is used; only
# the file form can be treated like a workspace script.
MODE2_AWK_NAMES = {"awk", "gawk", "mawk", "nawk"}

# Short options that consume the following word as their value, per interpreter.
_INTERPRETER_VALUE_OPTS = {
    "python": {"-W", "-X", "--check-hash-based-pycs"},
    "python3": {"-W", "-X", "--check-hash-based-pycs"},
    "python2": {"-W", "-X"},
    "perl": {"-I", "-M", "-m"},
    "ruby": {"-I", "-r", "-C", "-E", "-F"},
    "node": {"-r", "--require", "--import", "-C", "--conditions", "--loader"},
    "php": {"-c", "-d", "-z"},
    "bash": {"-o", "+o", "--rcfile", "--init-file"},
    "sh": {"-o", "+o"},
    "zsh": {"-o", "+o"},
    "dash": {"-o", "+o"},
    "fish": {"-o", "--init-command"},
}


def _interpreter_reads_stdin(name: str, args: Sequence[str]) -> bool:
    """True when an interpreter would read its program from stdin.

    Mode 2 rejects inline programs (``-c`` / ``-e`` / ``-r``).  Without this
    check a bare ``python3``, ``bash -s`` or ``perl`` could still read the
    program from a pipe, heredoc or here-string and bypass that rule.  A script
    file argument (``python3 script.py``) keeps working as documented.
    """
    if name not in MODE2_INLINE_DENY:
        return False
    value_opts = _INTERPRETER_VALUE_OPTS.get(name, set())
    positional: List[str] = []
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg == "--":
            continue
        if arg.startswith("-") and arg != "-":
            if name in ("bash", "sh", "zsh", "dash"):
                if not arg.startswith("--") and "s" in arg[1:]:
                    return True
                if arg == "--stdin":
                    return True
            if arg in value_opts:
                skip_next = True
            elif arg.startswith("--"):
                base = arg.split("=", 1)[0]
                if base in value_opts and "=" not in arg:
                    skip_next = True
            continue
        positional.append(arg)
    return not positional or positional[0] == "-"


def _option_values(args: Sequence[str], short: Optional[str], longs: Sequence[str] = ()) -> List[str]:
    """Collect values passed to one option in all common spellings.

    Handles ``-o V``, ``-oV``, clustered ``-czf V`` / ``-cVf`` and long forms
    ``--opt V`` / ``--opt=V``.  ``short`` of ``None`` matches long forms only.
    """
    values: List[str] = []
    long_set = tuple(longs)
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            break
        if arg.startswith("--"):
            base, sep, attached = arg.partition("=")
            if base in long_set:
                if sep:
                    values.append(attached)
                elif index + 1 < len(args):
                    values.append(args[index + 1])
                    index += 1
            index += 1
            continue
        if short and arg.startswith("-") and arg != "-":
            body = arg[1:]
            pos = body.find(short)
            if pos >= 0:
                rest = body[pos + 1 :]
                if rest:
                    values.append(rest)
                elif index + 1 < len(args):
                    values.append(args[index + 1])
                    index += 1
        index += 1
    return values


def _sed_scripts(args: Sequence[str]) -> List[str]:
    """Return sed script texts given via -e/--expression or the first operand."""
    scripts: List[str] = []
    explicit = False
    positional: List[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("-e", "--expression") and index + 1 < len(args):
            scripts.append(args[index + 1])
            explicit = True
            index += 2
            continue
        if arg.startswith("--expression="):
            scripts.append(arg.split("=", 1)[1])
            explicit = True
            index += 1
            continue
        if arg.startswith("-e") and not arg.startswith("--") and len(arg) > 2:
            scripts.append(arg[2:])
            explicit = True
            index += 1
            continue
        if arg in ("-f", "--file"):
            explicit = True
            index += 2
            continue
        if arg.startswith("--file="):
            explicit = True
            index += 1
            continue
        if arg.startswith("-") and arg != "-":
            index += 1
            continue
        positional.append(arg)
        index += 1
    if not explicit and positional:
        scripts.append(positional[0])
    return scripts


def _has_recursive_flag(args: Sequence[str]) -> bool:
    for arg in args:
        if arg == "--recursive":
            return True
        if arg.startswith("-") and not arg.startswith("--") and arg != "-":
            body = arg[1:]
            if "r" in body or "R" in body:
                return True
    return False


def contains_sudo(parsed: Parsed) -> bool:
    for segment in parsed.segments:
        words, _ = _strip_assignments(segment.words)
        if not words:
            continue
        if _basename(words[0]) in ("sudo", "su", "doas", "pkexec"):
            return True
    return False


def is_dangerous(command: str) -> bool:
    return any(regex.search(command) for regex in _DANGEROUS_RE)


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


class Policy:
    def __init__(self, mode: int, root: str, cwd: str, home: str) -> None:
        self.mode = int(mode)
        self.root = posixpath.normpath(root or home or "/")
        self.cwd = posixpath.normpath(cwd or self.root)
        self.home = posixpath.normpath(home or self.root)
        self._pending_cd: Optional[str] = None

    # -- helpers -----------------------------------------------------------
    def _deny(self, code: str, message: str, hint: str = "", parsed: Optional[Parsed] = None) -> Decision:
        return Decision(allowed=False, code=code, message=message, hint=hint, parsed=parsed)

    def _check_path(self, raw: str, ctx: str, paths: Optional[List[str]] = None) -> Optional[str]:
        """Validate one path for mode 2; append resolved path for symlink checks."""
        if raw is None or raw == "":
            return "%s 的路径为空" % ctx
        if "\x00" in raw or "\n" in raw or "\r" in raw:
            return "%s 包含非法字符" % ctx
        if "$" in raw or "`" in raw:
            return "%s 包含变量/命令替换，模式2无法安全校验路径" % ctx
        if raw.startswith("~") and not (raw == "~" or raw.startswith("~/")):
            return "%s 使用了不支持的 ~user 写法" % ctx
        glob_at = min([raw.find(ch) for ch in "*?[" if raw.find(ch) >= 0], default=-1)
        if glob_at >= 0:
            if glob_at == 0:
                directory = self.cwd
            else:
                prefix = raw[:glob_at]
                if prefix.endswith("/"):
                    directory = util.normalize_remote(prefix, self.cwd, self.home)
                else:
                    directory = posixpath.dirname(util.normalize_remote(prefix, self.cwd, self.home)) or "/"
            if not util.is_within(directory, self.root):
                return "%s 的通配符目录 %s 不在允许目录 %s 内" % (ctx, directory, self.root)
            return None
        resolved = util.normalize_remote(raw, self.cwd, self.home)
        if not util.is_within(resolved, self.root):
            return "%s 解析为 %s，超出允许目录 %s" % (ctx, resolved, self.root)
        if paths is not None:
            paths.append(resolved)
        return None

    def _check_redirect(self, redirect: Redirect, paths: Optional[List[str]]) -> Optional[str]:
        base = _redir_kind(redirect.op) or redirect.op
        if base in (">", ">>", ">|", "&>", "&>>"):
            target = redirect.target
            if target in _SAFE_SINKS:
                return None
            return self._check_path(target, "重定向目标", paths)
        if base == ">&":
            target = redirect.target.strip()
            if target in ("-", "") or target.isdigit():
                return None
            return self._check_path(target, "描述符重定向目标", paths)
        return None

    def _add_path(self, raw: str, ctx: str, paths: Optional[List[str]]) -> Optional[str]:
        if raw in _SAFE_SINKS:
            return None
        return self._check_path(raw, ctx, paths)

    # -- public ------------------------------------------------------------
    def check(self, command: str, force: bool = False) -> Decision:
        text = (command or "").strip()
        if not text:
            return self._deny("EMPTY_COMMAND", "命令为空")

        try:
            parsed = parse(command)
        except ParseError as exc:
            return self._deny("PARSE_ERROR", "无法解析命令：%s" % exc, "检查引号/重定向是否配对")

        if not parsed.segments:
            return self._deny("EMPTY_COMMAND", "命令为空")

        if self.mode in (1, 2) and parsed.has_substitution:
            return self._deny(
                "POLICY_DENIED",
                "模式%d 不允许 $() 或反引号命令替换（无法安全校验内部命令）" % self.mode,
                "拆成独立命令执行",
                parsed,
            )
        if self.mode in (1, 2) and parsed.has_subshell:
            return self._deny(
                "POLICY_DENIED",
                "模式%d 不允许子 shell/括号分组" % self.mode,
                "拆成独立命令执行",
                parsed,
            )

        write_paths: List[str] = []
        for segment in parsed.segments:
            words, assignments = _strip_assignments(segment.words)
            if self.mode == 1 and assignments:
                return self._deny(
                    "POLICY_DENIED",
                    "模式1 不允许环境变量赋值（%s）" % " ".join(assignments),
                    "赋值会改变后续命令的行为（PATH/GIT_PAGER/LD_PRELOAD 等），只读模式已禁止",
                    parsed,
                )
            if not words:
                continue
            name = _basename(words[0])
            args = words[1:]

            if name in SESSION_KILLERS:
                return self._deny(
                    "POLICY_DENIED",
                    "%s 会关闭当前持久会话，已阻止" % name,
                    "需要断开会话请用 rsh close --session <名字>",
                    parsed,
                )

            if self.mode == 1:
                error = self._check_mode1(name, args, segment, parsed)
            elif self.mode == 2:
                self._pending_cd = None
                error = self._check_mode2(name, args, segment, parsed, write_paths, force)
            else:
                error = self._check_mode34(name, args, parsed, force)
            if error:
                return error
            if self.mode == 2 and self._pending_cd is not None:
                # Later segments in the same command line see the new directory,
                # so ``cd sub && rm x`` resolves ``x`` inside ``sub``.
                self.cwd = util.normalize_remote(self._pending_cd, self.cwd, self.home)
                self._pending_cd = None

        return Decision(
            allowed=True,
            needs_sudo=contains_sudo(parsed),
            dangerous=is_dangerous(command),
            write_paths=write_paths,
            parsed=parsed,
        )

    # -- mode 1 ------------------------------------------------------------
    def _check_mode1(self, name: str, args: List[str], segment: SimpleCommand, parsed: Parsed) -> Optional[Decision]:
        if name in ("sudo", "su", "doas", "pkexec"):
            return self._deny("POLICY_DENIED", "模式1 为只读模式，不允许提权", "使用模式3/4", parsed)
        if name not in READ_COMMANDS:
            return self._deny(
                "POLICY_DENIED",
                "模式1 只允许查看类命令，%r 不在白名单内" % name,
                "查看文件请用 cat/head/tail/grep/ls/find 等；需要修改请让用户切换模式",
                parsed,
            )
        if segment.background:
            return self._deny("POLICY_DENIED", "模式1 不允许后台任务（&）", parsed=parsed)

        for redirect in segment.redirects:
            base = _redir_kind(redirect.op) or redirect.op
            if base in (">", ">>", ">|", "&>", "&>>"):
                if redirect.target in _SAFE_SINKS:
                    continue
                return self._deny(
                    "POLICY_DENIED",
                    "模式1 不允许写文件（重定向 %s）" % redirect.op,
                    "只读模式不能创建/覆盖文件；/dev/null 等安全接收端除外",
                    parsed,
                )
            if base == ">&":
                target = redirect.target.strip()
                if target and not all(ch.isdigit() or ch == "-" for ch in target):
                    return self._deny("POLICY_DENIED", "模式1 不允许该描述符重定向", parsed=parsed)

        error = self._readonly_arg_error(name, args)
        if error:
            return self._deny("POLICY_DENIED", error, "模式1 仅允许只读操作", parsed)
        return None

    def _readonly_arg_error(self, name: str, args: List[str]) -> Optional[str]:
        if name == "find":
            for arg in args:
                if arg in (
                    "-delete",
                    "-exec",
                    "-execdir",
                    "-ok",
                    "-okdir",
                    "-fprint",
                    "-fprint0",
                    "-fprintf",
                    "-fls",
                ):
                    return "find 的 %s 会产生写入/执行，模式1禁止" % arg
        if name == "sort":
            if "-o" in args or any(a == "--output" or a.startswith("--output=") for a in args):
                return "sort -o 会写文件，模式1禁止"
        if name == "uniq":
            positional = [a for a in args if not a.startswith("-")]
            if len(positional) >= 2:
                return "uniq 的第二个参数是输出文件，模式1禁止"
        if name == "tree":
            if "-o" in args or any(a.startswith("--output") for a in args):
                return "tree -o 会写文件，模式1禁止"
        if name == "systemctl":
            sub = next((a for a in args if not a.startswith("-")), "")
            allowed = {
                "status",
                "show",
                "cat",
                "list-units",
                "list-unit-files",
                "list-timers",
                "list-sockets",
                "list-jobs",
                "is-active",
                "is-enabled",
                "is-failed",
                "is-system-running",
            }
            if sub and sub not in allowed:
                return "模式1 只允许 systemctl 查询类子命令（status/list-*/show/cat/is-*）"
        if name == "journalctl":
            for arg in args:
                if arg.startswith("--vacuum") or arg in ("--rotate", "--flush", "--sync", "--relinquish-var", "--setup-keys"):
                    return "journalctl 的维护类参数会修改日志，模式1禁止"
        if name == "dmesg":
            if "-c" in args or "--clear" in args or "-C" in args:
                return "dmesg 清除缓冲区属于写操作，模式1禁止"
        if name == "date":
            if "-s" in args or "--set" in args or any(a.startswith("--set=") for a in args):
                return "date -s 会修改系统时间，模式1禁止"
            if any(not a.startswith("-") for a in args):
                return "date 带位置参数会设置系统时间，模式1禁止"
        if name == "hostnamectl":
            positional = [a for a in args if not a.startswith("-")]
            if positional and positional[0] not in ("status", "show", "info") and positional != ["hostname"]:
                return "hostnamectl 只允许 status/show 查询，修改主机名属于写操作"
        if name == "timedatectl":
            positional = [a for a in args if not a.startswith("-")]
            if positional and positional[0] not in ("status", "show", "timesync-status", "show-timesync", "list-timezones"):
                return "timedatectl 只允许状态查询，修改时间/时区/校时属于写操作"
        if name == "hostname":
            if any(not a.startswith("-") for a in args):
                return "hostname 带参数会修改主机名，模式1禁止"
        if name == "ip":
            modifying = {"add", "del", "delete", "set", "flush", "change", "replace", "up", "down"}
            if any(a in modifying for a in args):
                return "ip 的修改类子命令在模式1禁止"
        if name == "env":
            if args:
                return "env 带参数会执行命令，模式1禁止（可直接用 printenv）"
        if name == "command":
            if not args or args[0] not in ("-v", "-V"):
                return "command 仅允许 -v/-V 查询"
        if name == "yq":
            if "-i" in args or "--inplace" in args:
                return "yq -i 会写文件，模式1禁止"
        if name == "git":
            return self._check_git_readonly(args)
        return None

    def _check_git_readonly(self, args: List[str]) -> Optional[str]:
        """Mode 1: only read-only git, with no pager/config/exec hooks."""
        index = 0
        while index < len(args):
            arg = args[index]
            base = arg.split("=", 1)[0]
            if base in ("-c", "--config-env", "--exec-path", "-p", "--paginate"):
                return "模式1 不允许 git 的 %s 选项（可改变行为或执行外部程序）" % base
            if base == "-C":
                index += 2
                continue
            if base in ("--git-dir", "--work-tree", "--namespace", "--super-prefix"):
                index += 2
                continue
            if arg.startswith("-") and arg != "-":
                index += 1
                continue
            break
        sub = args[index] if index < len(args) else ""
        if not sub:
            if any(a in ("--version", "--help", "-h") for a in args):
                return None
            return "模式1 的 git 命令缺少可识别的子命令"
        if sub not in GIT_READONLY_SUBCOMMANDS:
            return "模式1 只允许 git 查询类子命令"
        rest = args[index + 1 :]
        if sub in ("diff", "show", "log", "grep", "blame", "cat-file"):
            for arg in rest:
                base = arg.split("=", 1)[0]
                if base in (
                    "--output",
                    "--ext-diff",
                    "--textconv",
                    "--filters",
                    "--open-files-in-pager",
                    "-O",
                ):
                    return "模式1 的 git %s 不允许 %s（会写文件或执行外部程序）" % (sub, base)
        if sub in ("branch", "tag"):
            for arg in rest:
                base = arg.split("=", 1)[0]
                if (
                    base in GIT_BRANCH_TAG_MUTATING
                    or arg.startswith("--set-upstream-to=")
                    or base.startswith("--force")
                ):
                    return "模式1 的 git %s 不允许写操作（%s）" % (sub, arg)
            positionals = [a for a in rest if not a.startswith("-")]
            if positionals and not any(a.split("=", 1)[0] in GIT_READ_SELECTORS for a in rest):
                return "模式1 的 git %s 只能查看；创建/删除/改名/打标签属于写操作" % sub
        if sub == "config":
            if not any(a.startswith("--get") or a in ("--list", "-l") for a in rest):
                return "模式1 的 git config 仅允许 --get/--list 查询"
        if sub == "reflog":
            if any(a in ("expire", "delete", "drop") for a in rest):
                return "模式1 的 git reflog 只允许查看，expire/delete/drop 会改写 reflog"
        if sub == "remote":
            if "-v" not in rest and "--verbose" not in rest:
                return "模式1 的 git remote 仅允许 -v"
        return None

    # -- mode 2 ------------------------------------------------------------
    def _parse_cd(self, args: List[str]) -> Tuple[Optional[str], Optional[str]]:
        """Mode 2 ``cd``: one optional target, no options other than a leading ``--``.

        ``cd -- /etc``, ``cd -P /etc`` and ``cd -L /etc`` all change to ``/etc``
        in bash, so flag words must be rejected instead of being treated as a
        relative directory name.
        """
        rest = list(args)
        if rest and rest[0] == "--":
            rest = rest[1:]
        for arg in rest:
            if arg.startswith("-"):
                return None, "模式2 不允许 cd 的选项 %r（-L/-P/-e/- 等）" % arg
        if len(rest) > 1:
            return None, "cd 只接受一个目标目录"
        return (rest[0] if rest else self.home), None

    def _check_mode2(
        self,
        name: str,
        args: List[str],
        segment: SimpleCommand,
        parsed: Parsed,
        write_paths: List[str],
        force: bool = False,
        depth: int = 0,
    ) -> Optional[Decision]:
        if depth > 4:
            return self._deny("POLICY_DENIED", "命令包装层数过多，模式2 已阻止", parsed=parsed)
        if is_dangerous(parsed.raw) and not force:
            return self._deny(
                "DANGEROUS_COMMAND",
                "命令命中高危模式（如删除整个目录），模式2 需要 --force 才执行",
                "确认无误后加 --force",
                parsed,
            )
        if name in ("sudo", "su", "doas", "pkexec", "runuser"):
            return self._deny("POLICY_DENIED", "模式2 不允许提权", "需要 sudo 请让用户切到模式3/4", parsed)
        if name in MODE2_DENY:
            return self._deny(
                "POLICY_DENIED",
                "模式2 禁止执行 %r（可能影响工作目录之外的系统）" % name,
                "模式2 只允许在当前目录内修改；安装/系统操作请切换模式3/4",
                parsed,
            )
        if name.startswith("mkfs"):
            return self._deny("POLICY_DENIED", "模式2 禁止格式化命令", parsed=parsed)
        if name in ("command", "builtin"):
            return self._check_wrapper(name, args, segment, parsed, write_paths, force, depth)
        if _has_inline_option(name, args):
            return self._deny(
                "POLICY_DENIED",
                "模式2 不允许 %s 的内联代码（-c/-e 或组合短选项），无法校验写入路径" % name,
                "把代码写成工作目录里的脚本文件再执行",
                parsed,
            )
        if _interpreter_reads_stdin(name, args):
            return self._deny(
                "POLICY_DENIED",
                "模式2 不允许 %s 从标准输入/管道/heredoc 读取程序，无法校验写入路径" % name,
                "把代码写成工作目录里的脚本文件再执行（如 %s script.py）" % name,
                parsed,
            )
        if name in MODE2_AWK_NAMES:
            has_script_file = any(
                a in ("-f", "--file") or a.startswith("--file=") or (a.startswith("-f") and len(a) > 2 and not a.startswith("--"))
                for a in args
            )
            if not has_script_file:
                return self._deny(
                    "POLICY_DENIED",
                    "模式2 不允许 %s 内联程序（可执行 system() 或写任意文件）" % name,
                    "把 awk 程序写成工作目录里的 script.awk，再用 -f script.awk 执行",
                    parsed,
                )
        if name == "git":
            if any(a == "push" for a in args):
                return self._deny("POLICY_DENIED", "模式2 不允许 git push", parsed=parsed)
            error = self._check_git_write_paths(args, write_paths)
            if error:
                return self._deny("POLICY_DENIED", error, "模式2 只能在 %s 内操作" % self.root, parsed)
        if name in ("pushd", "popd"):
            return self._deny("POLICY_DENIED", "模式2 不允许 pushd/popd（可绕过目录限制）", parsed=parsed)

        for redirect in segment.redirects:
            error = self._check_redirect(redirect, write_paths)
            if error:
                return self._deny("POLICY_DENIED", error, "模式2 只能写入 %s 及其子目录" % self.root, parsed)

        if name == "cd":
            target, cd_error = self._parse_cd(args)
            if cd_error:
                return self._deny("POLICY_DENIED", cd_error, "模式2 只能在 %s 内切换目录" % self.root, parsed)
            assert target is not None
            error = self._check_path(target, "cd 目标")
            if error:
                return self._deny("POLICY_DENIED", error, "模式2 只能在 %s 内切换目录" % self.root, parsed)
            self._pending_cd = target
            return None

        if name in ("rm", "shred") and not force and self._deletes_root(name, args):
            return self._deny(
                "DANGEROUS_COMMAND",
                "命令会删除工作根目录或家目录（%s），模式2 需要 --force 才执行" % self.root,
                "确认要清空工作目录后再加 --force；更推荐删除具体子目录",
                parsed,
            )

        if name in WRITE_PATH_COMMANDS:
            error = self._check_write_command(name, args, write_paths)
            if error:
                return self._deny("POLICY_DENIED", error, "模式2 只能修改 %s 及其子目录" % self.root, parsed)
        return None

    def _check_wrapper(
        self,
        name: str,
        args: List[str],
        segment: SimpleCommand,
        parsed: Parsed,
        write_paths: List[str],
        force: bool,
        depth: int,
    ) -> Optional[Decision]:
        """Unwrap ``command``/``builtin`` so the wrapped word is checked normally."""
        if not args:
            return None
        if args[0] in ("-v", "-V"):
            return None
        index = 0
        while index < len(args):
            arg = args[index]
            if arg == "--":
                index += 1
                break
            if arg.startswith("-") and arg != "-":
                index += 1
                continue
            break
        if index >= len(args):
            return None
        sub = _basename(args[index])
        if sub in ("command", "builtin"):
            return self._deny("POLICY_DENIED", "模式2 不允许嵌套的 command/builtin 包装", parsed=parsed)
        return self._check_mode2(
            sub,
            args[index + 1 :],
            segment,
            parsed,
            write_paths,
            force,
            depth + 1,
        )

    def _check_git_write_paths(self, args: List[str], paths: List[str]) -> Optional[str]:
        """Mode 2: catch git options that write outside the workspace."""
        for index, arg in enumerate(args):
            base = arg.split("=", 1)[0]
            if base in ("-c", "--config-env", "--exec-path"):
                return "模式2 不允许 git 的 %s 选项（可改变配置或执行外部程序）" % base
            for option in ("-C", "--git-dir", "--work-tree", "--separate-git-dir"):
                if arg == option and index + 1 < len(args):
                    error = self._check_path(args[index + 1], "git %s 目录" % option, paths)
                    if error:
                        return error
                elif arg.startswith(option + "="):
                    error = self._check_path(arg.split("=", 1)[1], "git %s 目录" % option, paths)
                    if error:
                        return error
                elif option == "-C" and arg.startswith("-C") and len(arg) > 2 and not arg.startswith("--"):
                    # git accepts the attached form ``-C/path`` as well.
                    error = self._check_path(arg[2:], "git -C 目录", paths)
                    if error:
                        return error

        if "config" in args:
            reading = any(a.startswith("--get") or a in ("--list", "-l") for a in args)
            if not reading and any(a in ("--global", "--system") for a in args):
                return "模式2 不允许修改全局 git 配置（--global/--system）"
            for index, arg in enumerate(args):
                if arg in ("-f", "--file") and index + 1 < len(args):
                    error = self._check_path(args[index + 1], "git config 文件", paths)
                    if error:
                        return error
                elif arg.startswith("--file="):
                    error = self._check_path(arg.split("=", 1)[1], "git config 文件", paths)
                    if error:
                        return error

        def positional_after(word: str) -> List[str]:
            try:
                start = args.index(word)
            except ValueError:
                return []
            return [a for a in args[start + 1 :] if not a.startswith("-") and a != "--"]

        def option_value(names: Sequence[str]) -> Optional[str]:
            for index, arg in enumerate(args):
                if arg in names and index + 1 < len(args):
                    return args[index + 1]
                for option in names:
                    if option.startswith("--") and arg.startswith(option + "="):
                        return arg.split("=", 1)[1]
            return None

        if "clone" in args:
            positional = positional_after("clone")
            if len(positional) >= 2:
                error = self._check_path(positional[-1], "git clone 目标", paths)
                if error:
                    return error
        if "init" in args:
            positional = positional_after("init")
            if positional:
                error = self._check_path(positional[-1], "git init 目标", paths)
                if error:
                    return error
        if "archive" in args:
            raw = option_value(("-o", "--output"))
            if raw:
                error = self._check_path(raw, "git archive 输出", paths)
                if error:
                    return error
        if "format-patch" in args:
            raw = option_value(("-o", "--output-directory"))
            if raw:
                error = self._check_path(raw, "git format-patch 输出目录", paths)
                if error:
                    return error
        if "bundle" in args and "create" in args:
            positional = positional_after("create")
            if positional:
                error = self._check_path(positional[0], "git bundle 输出", paths)
                if error:
                    return error
        if "worktree" in args:
            positional = positional_after("worktree")
            if positional and positional[0] in ("add", "move", "remove") and len(positional) >= 2:
                for raw in positional[1:]:
                    error = self._check_path(raw, "git worktree 路径", paths)
                    if error:
                        return error
        return None

    def _glob_dir(self, raw: str) -> str:
        glob_at = min([raw.find(ch) for ch in "*?[" if raw.find(ch) >= 0], default=-1)
        if glob_at == 0:
            return self.cwd
        if glob_at < 0:
            return self.cwd
        prefix = raw[:glob_at]
        if prefix.endswith("/"):
            return util.normalize_remote(prefix, self.cwd, self.home)
        return posixpath.dirname(util.normalize_remote(prefix, self.cwd, self.home)) or "/"

    def _deletes_root(self, name: str, args: List[str]) -> bool:
        """True when rm/shred would wipe the workspace root or home itself."""
        targets = [a for a in args if not a.startswith("-") and a != "--"]
        if name == "shred":
            for raw in targets:
                if util.normalize_remote(raw, self.cwd, self.home) in (self.root, self.home):
                    return True
            return False

        recursive = _has_recursive_flag(args)
        for raw in targets:
            glob_at = min([raw.find(ch) for ch in "*?[" if raw.find(ch) >= 0], default=-1)
            if glob_at >= 0:
                base = posixpath.basename(raw.rstrip("/"))
                if base in ("*", ".*") and self._glob_dir(raw) in (self.root, self.home):
                    return True
                continue
            resolved = util.normalize_remote(raw, self.cwd, self.home)
            if recursive and resolved in (self.root, self.home):
                return True
        return False

    def _check_write_command(self, name: str, args: List[str], paths: List[str]) -> Optional[str]:
        def positional() -> List[str]:
            return [a for a in args if not a.startswith("-") and a != "--"]

        if name in ("rm", "rmdir", "touch", "mkdir", "truncate", "tee", "ln", "shred", "mkfifo", "mknod"):
            for raw in positional():
                error = self._add_path(raw, "%s 参数" % name, paths)
                if error:
                    return error
            return None

        if name in ("gzip", "gunzip", "bzip2", "bunzip2", "xz", "unxz", "zstd", "unzstd"):
            # These rewrite files in place (and usually delete the source).
            # -c/-t/-l only read and write to stdout, so they stay usable.
            read_only = any(
                a in ("-c", "--stdout", "--to-stdout", "-t", "--test", "-l", "--list")
                or (a.startswith("-") and not a.startswith("--") and any(ch in a[1:] for ch in "ctl"))
                for a in args
            )
            if read_only:
                return None
            for raw in positional():
                error = self._add_path(raw, "%s 文件" % name, paths)
                if error:
                    return error
            return None

        if name in ("chmod", "chown", "chgrp"):
            rest = positional()
            for raw in rest[1:]:
                error = self._add_path(raw, "%s 参数" % name, paths)
                if error:
                    return error
            return None

        if name == "cp":
            targets = _option_values(args, "t", ("--target-directory",))
            for raw in targets:
                error = self._add_path(raw, "cp 目标目录", paths)
                if error:
                    return error
            if targets:
                return None
            positional_args = positional()
            if len(positional_args) >= 2:
                return self._add_path(positional_args[-1], "cp 目标", paths)
            return None

        if name == "mv":
            for raw in positional():
                error = self._add_path(raw, "mv 参数", paths)
                if error:
                    return error
            return None

        if name == "install":
            positional_args = positional()
            target_dir = _option_values(args, "t", ("--target-directory",))
            if target_dir:
                for raw in target_dir:
                    error = self._add_path(raw, "install 目标目录", paths)
                    if error:
                        return error
                return None
            if any(a in ("-d", "--directory") for a in args):
                # ``install -d DIR...`` creates every operand as a directory.
                for raw in positional_args:
                    error = self._add_path(raw, "install -d 目录", paths)
                    if error:
                        return error
                return None
            if len(positional_args) >= 2:
                return self._add_path(positional_args[-1], "install 目标", paths)
            return None

        if name == "dd":
            for arg in args:
                if arg.startswith("of="):
                    return self._add_path(arg[3:], "dd of=", paths)
            return None

        if name == "sed":
            for script in _sed_scripts(args):
                # sed's w/W commands write a file even without -i.
                match = re.search(r"(?:^|[;\n{}])\s*(?:[0-9$,~+!/]+\s*)?[wW]\s+(\S+)", script)
                if match:
                    target = match.group(1).strip("'\"")
                    error = self._add_path(target, "sed w 输出", paths)
                    if error:
                        return error
            inplace = any(
                arg == "-i"
                or arg.startswith("--in-place")
                or (arg.startswith("-") and not arg.startswith("--") and "i" in arg[1:])
                for arg in args
            )
            if not inplace:
                return None
            rest = [a for a in args if not a.startswith("-")]
            for raw in rest[1:]:
                error = self._add_path(raw, "sed -i 文件", paths)
                if error:
                    return error
            return None

        if name == "sort":
            for raw in _option_values(args, "o", ("--output",)):
                error = self._add_path(raw, "sort -o", paths)
                if error:
                    return error
            return None

        if name == "uniq":
            positional_args = positional()
            if len(positional_args) >= 2:
                return self._add_path(positional_args[1], "uniq 输出", paths)
            return None

        if name == "tar":
            for arg in args:
                base = arg.split("=", 1)[0]
                if base in ("--use-compress-program", "--to-command", "--info-script", "-I", "-F") or (
                    arg.startswith("-I") and not arg.startswith("--")
                ):
                    return "tar 的 %s 会执行外部程序，模式2禁止" % base
            for raw in _option_values(args, "f", ("--file",)):
                error = self._add_path(raw, "tar 归档文件", paths)
                if error:
                    return error
            for raw in _option_values(args, "C", ("--directory",)):
                error = self._add_path(raw, "tar -C", paths)
                if error:
                    return error
            return None

        if name == "zip":
            positional_args = positional()
            if positional_args:
                return self._add_path(positional_args[0], "zip 输出", paths)
            return None

        if name == "unzip":
            for index, arg in enumerate(args):
                if arg == "-d" and index + 1 < len(args):
                    return self._add_path(args[index + 1], "unzip -d", paths)
                if arg.startswith("-d") and not arg.startswith("--") and len(arg) > 2:
                    return self._add_path(arg[2:], "unzip -d", paths)
            return None

        if name == "curl":
            targets: List[str] = []
            targets += _option_values(args, "o", ("--output",))
            targets += _option_values(args, "D", ("--dump-header",))
            targets += _option_values(args, "c", ("--cookie-jar",))
            targets += _option_values(args, None, ("--output-dir", "--etag-save", "--trace", "--trace-ascii", "--stderr"))
            for raw in targets:
                error = self._add_path(raw, "curl 输出", paths)
                if error:
                    return error
            return None

        if name == "wget":
            targets: List[str] = []
            targets += _option_values(args, "O", ("--output-document",))
            targets += _option_values(args, "P", ("--directory-prefix",))
            targets += _option_values(args, "o", ("--output-file",))
            targets += _option_values(args, "a", ("--append-output",))
            for raw in targets:
                error = self._add_path(raw, "wget 输出", paths)
                if error:
                    return error
            return None

        if name == "find":
            for arg in args:
                if arg in ("-exec", "-execdir", "-ok", "-okdir"):
                    return "find 的 -exec 在模式2禁止（无法校验被执行命令的写入）"
            starts = [a for a in args if not a.startswith("-")]
            if not starts:
                starts = ["."]
            for raw in starts:
                error = self._add_path(raw, "find 起始目录", paths)
                if error:
                    return error
            return None

        if name == "make":
            for raw in _option_values(args, "C", ("--directory",)):
                error = self._add_path(raw, "make -C", paths)
                if error:
                    return error
            return None

        if name == "cmake":
            targets: List[str] = []
            targets += _option_values(args, "S")
            targets += _option_values(args, "B")
            for raw in targets:
                error = self._add_path(raw, "cmake -S/-B", paths)
                if error:
                    return error
            return None

        return None

    # -- modes 3 / 4 -------------------------------------------------------
    def _check_mode34(self, name: str, args: List[str], parsed: Parsed, force: bool) -> Optional[Decision]:
        if self.mode == 3 and is_dangerous(parsed.raw) and not force:
            return self._deny(
                "DANGEROUS_COMMAND",
                "命令命中高危模式（可能破坏系统），模式3 需要 --force 才执行",
                "确认无误后加 --force，或让用户切到模式4",
                parsed,
            )
        return None


def format_denied(decision: Decision) -> str:
    message = decision.message or "命令被策略拒绝"
    if decision.hint:
        message += "（%s）" % decision.hint
    return message
