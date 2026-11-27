# agentssh（命令行 `rsh`）

**给 AI 智能体用的持久化 SSH 桥。** 智能体只要会跑一条本机命令，就能连上一台 Linux 设备、保持一个常驻交互式 shell、执行命令并拿到结构化输出。

> A persistent SSH shell bridge for AI agents: one local command per remote step, JSON in and JSON out.

智能体客户端调用本地 shell 通常是一次性进程，没法在密码提示符上停住等用户输入：直接 `ssh user@host` 会卡在密码交互，`sshpass` 在 Windows 上又基本不可用。`agentssh` 把这些麻烦收到一个后台守护进程里：它替你登录、替你保持会话、按模式拦截危险命令，对智能体只暴露 `open / exec / put / get / list` 这几个简单动作。

- 版本：1.0.0
- 支持：Windows 10/11（PowerShell 5.1+，推荐 7）；目标设备为任何 POSIX shell 的 Linux（树莓派、Ubuntu、Debian、OpenWrt 等）
- 依赖：Python 3.9+、[paramiko](https://www.paramiko.org/)（离线 wheel 已随仓库提供）

---

## 特性

- **持久会话**：守护进程持有远端 pty，`cd`、`export`、别名、后台任务在多次调用之间都保留。命令用随机 marker 分隔，不靠猜提示符。
- **密码只输一次**：`rsh vault set --ask-pass` 存一次；Windows 上用 DPAPI 加密，只有当前 Windows 用户能解开。
- **结构化输出**：默认返回 JSON（`ok` / `exit_code` / `output` / `cwd`），任何能跑 shell 的智能体都能解析；`--human` 切换成给人看的文本。
- **四种权限模式**：只读白名单、工作目录 jail、sudo 需人工解锁、完全放行。见下文。
- **MCP 支持**：内置 stdio 服务器，支持 MCP 的客户端直接拿到 8 个工具。
- **只监听本机**：守护进程绑定 `127.0.0.1` 随机端口 + 随机 token，状态文件 0600。

---

## 架构

```
智能体 --(rsh exec, 一行命令)--> 本机守护进程 rshd --(paramiko, 持久 pty)--> 远端 bash
                                    │
                                    ├─ 4 种权限模式（策略引擎）
                                    ├─ 密码保险库（Windows DPAPI 加密）
                                    └─ 127.0.0.1 + 随机 token（仅本机可访问）
```

细节（协议、状态文件、策略实现）见 [docs/architecture.md](docs/architecture.md)。

---

## 安装

### Windows（推荐）

```powershell
git clone https://github.com/kandequandoushi-sudo/agentssh.git
cd agentssh
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

脚本会：

1. 把 `src\` 复制到 `%USERPROFILE%\.rsh\app`（纯 ASCII 路径，避免中文路径问题）；
2. 用本机 Python 3.9+ 建独立虚拟环境 `%USERPROFILE%\.rsh\venv`；
3. 优先从 `dist\wheels` **离线**安装 paramiko，失败再走 PyPI；
4. 生成 `%USERPROFILE%\.rsh\bin\rsh.cmd` 与 `rsh_mcp.cmd`；
5. 把该 `bin` 目录追加到**用户 PATH**（`-NoPath` 可跳过）；
6. 跑 `rsh doctor` 自检。

指定解释器：`.\install.ps1 -Python "C:\Python313\python.exe"`。

> 已经打开的终端进程持有旧 PATH，`rsh` 可能要新开终端才可用。旧进程里用完整路径：
> `& "$env:USERPROFILE\.rsh\bin\rsh.cmd" ...`

### Linux / macOS（免安装脚本）

```bash
python3 -m venv ~/.rsh/venv
~/.rsh/venv/bin/pip install paramiko
mkdir -p ~/.rsh/app && cp -r src/* ~/.rsh/app/
python3 ~/.rsh/app/rsh.py doctor --host 192.0.2.10
```

想更顺手可以加别名：`alias rsh='python3 ~/.rsh/app/rsh.py'`。
非 Windows 上密码保险库退化为 0600 文件（`~/.rsh/vault.json`），注意本机权限。

### 卸载

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\uninstall.ps1
# 只删程序、保留已存密码和会话：-KeepData
```

脚本只改了 `HKCU\Environment` 的用户 PATH，并新增 `%USERPROFILE%\.rsh`；卸载会移除 PATH 条目并删除该目录。没有动系统 PATH、注册表其它项或远端设备。

---

## 快速开始

```powershell
# 1) 首次连接，交互式输入一次密码
rsh open --host 192.0.2.10 --user pi --mode 2 --session pi --ask-pass

# 2) 执行命令（默认 JSON，加 --human 给人看）
rsh exec --session pi "uname -a"
rsh exec --session pi "cd /tmp && echo hi > a.txt && cat a.txt"

# 3) 会话管理
rsh list
rsh mode 3 --session pi
rsh close --session pi

# 4) 文件传输（SFTP，复用同一条 SSH 连接）
rsh put .\deploy.sh /home/pi/deploy.sh --session pi
rsh get /home/pi/app.log .\app.log --session pi
```

`--host` 用 [RFC 5737](https://www.rfc-editor.org/rfc/rfc5737) 文档地址占位（`192.0.2.0/24`），换成你自己的设备即可。只有一个会话时 `--session` 可以省略。

### 返回格式

```json
{"ok": true, "session": "pi", "mode": 2, "exit_code": 0,
 "output": "hello\n", "cwd": "/home/pi", "duration_ms": 12,
 "truncated": 0, "timed_out": false, "root": "/home/pi"}
```

被拒绝时：

```json
{"ok": false, "session": "pi",
 "error": {"code": "POLICY_DENIED", "message": "模式1 只允许查看类命令...", "hint": "..."}}
```

完整错误码表见 [docs/architecture.md](docs/architecture.md)。

---

## 四种权限模式

| 模式 | 行为 | 典型用途 |
|---|---|---|
| **1 只读** | 只允许白名单里的查看命令（`ls/cat/head/tail/grep/find/stat/ps/df/systemctl status/journalctl` 等）；禁止重定向写文件、`find -delete/-exec`、`tee`、`sudo`、命令替换 | 让智能体先“看”，不改任何东西 |
| **2 工作目录** | 命令随便跑，但**所有写操作**（`rm/mv/cp/touch/mkdir/chmod/sed -i/重定向/tar/unzip/...`）的路径必须落在 `--root` 内；`cd` 不能出去；禁止 `sudo`、`apt`、`ssh/scp`、`python -c` 等；符号链接逃逸会用远端 `readlink -m` 再校验一次 | “只改这个项目目录”（默认推荐） |
| **3 受控** | 什么都能干，但**首次 sudo 需要用户在自己的终端执行 `rsh unlock --session 名字` 手动输密码**（sudo 缓存 15 分钟）；智能体拿不到密码 | 日常运维，sudo 由人把关 |
| **4 完全** | 什么都能干；SSH/sudo 密码第一次输入后，守护进程在检测到 sudo 提示时自动输入 | 一次性的测试机、自动化折腾 |

模式 2 的 `--root` 默认是远端 HOME；模式 1/3/4 也会记录 `root=HOME` 便于展示，但只有模式 2 用它做路径校验。

> 模式是**防呆护栏，不是防恶意的安全沙箱**。智能体和守护进程以同一个本机用户运行，任何能执行 `rsh` 的智能体理论上都能绕过策略。它的目标是防手滑、防提示词注入、防“智能体自作主张删库”，不是防一个已经拿到你 Windows 账户的攻击者。详见 [docs/security.md](docs/security.md)。

---

## 给智能体接入

### 方式 A：命令行（通用）

全新机器：把整个目录交给智能体，让它先读 **[docs/agent-guide.md](docs/agent-guide.md)** 自己安装。
已装好的机器：只发 **[docs/agent-usage.md](docs/agent-usage.md)**，让它直接用、不要重装。这两份文件是专门写给智能体看的：安装、自检、存密码、选模式、连设备、处理错误全在里面。

### 方式 B：MCP stdio

```json
{
  "mcpServers": {
    "agentssh": {
      "command": "C:\\Users\\<you>\\.rsh\\bin\\rsh_mcp.cmd",
      "args": []
    }
  }
}
```

工具：`ssh_open`、`ssh_exec`、`ssh_list`、`ssh_close`、`ssh_unlock`、`ssh_upload`、`ssh_download`、`ssh_status`。
`ssh_unlock` 不会替用户输密码，只返回“请用户在自己的终端执行 `rsh unlock`”的提示。

### 方式 C：直接调本机 HTTP 接口（一般不需要）

守护进程在 `127.0.0.1:<随机端口>` 上收 newline-delimited JSON，端口和 token 在 `%USERPROFILE%\.rsh\daemon.json`（0600）。CLI/MCP 已经封装好，不建议直接碰。

---

## 目录结构

```
agentssh/
├── README.md                项目说明（本文件）
├── LICENSE                  GPL-3.0
├── CHANGELOG.md             版本记录
├── CONTRIBUTING.md          贡献指南
├── pyproject.toml           打包元数据（pip install . 可用）
├── install.ps1              Windows 安装：venv + 离线 wheels + 启动器 + 用户 PATH
├── uninstall.ps1            卸载/还原
├── docs/
│   ├── agent-guide.md       给智能体的安装+使用说明（全新机器读这个）
│   ├── agent-usage.md       给智能体的“已装好，直接用”说明
│   ├── architecture.md      实现细节、协议、状态文件、错误码
│   └── security.md          安全模型、边界与红线
├── src/
│   ├── rsh.py               CLI 入口（源码目录直接运行）
│   ├── rsh_mcp.py           MCP stdio 入口
│   └── agent_ssh/
│       ├── __init__.py      版本
│       ├── __main__.py      python -m agent_ssh
│       ├── cli.py           命令行
│       ├── client.py        守护进程客户端（自动拉起/重试）
│       ├── daemon.py        本地守护进程（会话管理/策略执行/JSON-RPC）
│       ├── mcp.py           MCP 服务器（手写 JSON-RPC 2.0）
│       ├── policy.py        四种模式的命令策略（自写 shell lexer/parser）
│       ├── ssh_session.py   paramiko 持久 shell + marker 协议 + sudo 提示处理
│       ├── util.py          路径/JSON/DPAPI/截断等工具
│       └── vault.py         密码保险库
├── tests/
│   ├── test_policy.py       策略单元测试（无需设备）
│   ├── test_mcp.py          MCP 冒烟测试（需设备）
│   └── e2e_remote.py        端到端测试（需可随意折腾的测试机）
└── dist/wheels/             离线 paramiko 依赖（Windows x64）
```

---

## 开发与测试

```powershell
# 策略单元测试（纯本地，无需设备）
python -m unittest discover -s tests -p "test_policy.py"

# 从源码直接跑
python src\rsh.py --help
python src\rsh.py doctor

# 端到端测试（会临时改测试机的 sudoers，且会删自己建的沙箱目录）
$env:RSH_E2E_HOST="192.0.2.10"; $env:RSH_E2E_USER="pi"; $env:RSH_E2E_PASS="<password>"
python tests\e2e_remote.py
```

端到端覆盖：四种模式、cwd/env 持久化、`cd` 越界、重定向越界、符号链接逃逸、SFTP 上传/下载、超时中断后会话仍可用、大输出截断、守护进程重启后自动重连、模式 3 的“拒绝 sudo → unlock → sudo 成功”全流程、模式 4 的 sudo 自动输入。

也可以 `pip install -e .` 后使用 `rsh` / `rsh-mcp` 控制台命令（需要能访问 PyPI 或本地已装 paramiko）。

---

## 已知限制

- **全屏交互程序**（`vim`、`top`、`less` 等）不适合智能体：会一直占着会话，只能靠超时 `Ctrl-C` 打断。模式 1 已把 `less/more/top` 排除在白名单外。
- **模式 2 不是内核级 jail**：在工作目录里执行 `bash script.sh`、`make`、`git` 等，脚本自己仍可能写到目录外（`readlink` 二次校验只覆盖策略能识别的路径）。要更强隔离请用容器/虚拟机，或只给模式 1。
- **只支持 POSIX 系 shell**（bash/sh/zsh/dash/ksh）；远端默认 shell 是 fish 等会直接报 `UNSUPPORTED_SHELL`。
- **主机密钥**采用 `accept-new` 策略并记录到 `%USERPROFILE%\.rsh\known_hosts`；设备重装导致密钥变化时报 `HOST_KEY_MISMATCH`，确认后删对应条目即可。
- 一个 Windows 用户装一次即可，所有智能体共用；换电脑或换 Windows 用户需要重装。

---

## 安全

请先读 [docs/security.md](docs/security.md)。一句话：这工具的定位是**给智能体加护栏，不是给不可信代码做沙箱**。不要把它暴露到公网，不要在里头存生产环境的高权限账号。

---

## 许可证

[GNU General Public License v3.0](LICENSE)（GPL-3.0-or-later），Copyright (c) 2026 agentssh contributors。

你可以自由使用、修改、分发，包括商用；但分发衍生作品时必须同样以 GPL-3.0 开源并保留版权声明。如果要在闭源产品里使用，需要另行联系作者取得授权。

`dist/wheels/` 里是第三方依赖（paramiko、cryptography 等）的原始 wheel，遵循各自许可证，本项目不对它们重新授权。

欢迎 issue / PR，见 [CONTRIBUTING.md](CONTRIBUTING.md)。
