# 智能体安装与使用说明（agentssh / rsh）

> **你是智能体**。用户把这个文件夹（或压缩包）交给你，让你自己安装、自己连设备、自己执行命令。
> 只需要读本文件，按顺序照着做即可；`README.md` 是给人看的项目说明，不用读。
> **如果本机已经装过 rsh（`%USERPROFILE%\.rsh\bin\rsh.cmd` 存在），不要重装，改读 `agent-usage.md` 直接用。**

**一句话原理**：`rsh` 会在本机后台常驻一个 SSH 会话，你每次只要跑一条本机命令，就能在远端执行命令并拿到 JSON 结果。远端会话是持久交互式 shell，`cd`、`export`、后台任务在多次调用之间都保留。

---

## 0. 你拿到了什么

```
<项目根目录>/
  README.md          ← 项目说明（人看）
  install.ps1        ← Windows 一键安装
  uninstall.ps1      ← 卸载/还原
  src/               ← 程序本体（rsh.py / rsh_mcp.py / agent_ssh/）
  dist/wheels/       ← 离线 paramiko 依赖（Windows x64）
  tests/             ← 自测脚本（可选）
  docs/              ← 本文件与 agent-usage.md
```

支持：Windows 10/11（PowerShell 5.1+，推荐 PowerShell 7）。
目标设备：任何能 SSH 登录的 Linux（树莓派、Ubuntu、Debian、OpenWrt 等，POSIX shell）。

> 如果你拿到的是 `.zip`：先解压到一个**纯英文路径**（例如 `C:\agentssh`），再 `cd` 进去。中文路径在部分 PowerShell/安装场景会出问题。

---

## 1. 最短路径（有经验的智能体直接照抄）

把 `<...>` 换成用户给你的值：

```powershell
# 0) 进入安装包目录（换成实际路径）
cd C:\agentssh

# 1) 安装（Python 用系统里 3.9+ 的解释器路径，见第 3 节）
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Python "C:\Users\<你>\AppData\Local\Programs\Python\Python314\python.exe"

# 2) 自检（应全部 OK；daemon 未运行是正常的）
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" doctor --host <IP>

# 3) 存一次密码（如果 vault list 已有就跳过）
"<密码>" | & "$env:USERPROFILE\.rsh\bin\rsh.cmd" vault set --host <IP> --user <USER> --password-stdin

# 4) 开会话（模式见第 6 节）
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" open --host <IP> --user <USER> --mode 2 --session <名字>

# 5) 执行
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session <名字> "uname -a; whoami; pwd"
```

> 当前已打开的终端/智能体进程可能还没刷新 PATH，所以上面都用完整路径。
> 新开的终端可以直接写 `rsh ...`。

---

## 2. 先确认环境

```powershell
# 看 Python
python --version
py -3 --version
# 找出真实路径（不要用 WindowsApps 下的占位程序）
(Get-Command python).Source
```

要求 **Python 3.9+**。如果 `python` 打开的是应用商店占位页，就用 `py -3` 或 `Get-Command py` 的路径，或直接找 `C:\Users\<你>\AppData\Local\Programs\Python\Python3xx\python.exe`。

如果用户机器上没有 Python：**停下来告诉用户需要安装 Python 3.9+**，不要自己下载安装包乱装。

---

## 3. 安装

```powershell
cd <安装包目录>
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Python "<python.exe 的绝对路径>"
```

也可以不带 `-Python`，脚本会自动找 `python` / `py -3`。

**成功标志**（最后几行）：

```
[OK] python     ...
[OK] paramiko   5.x
[OK] app_home   C:\Users\<你>\.rsh
[OK] vault      ... 加密方式 dpapi
安装完成。
```

安装脚本做的事（了解即可，出问题有用）：

1. 复制 `src/` → `%USERPROFILE%\.rsh\app`；
2. 建虚拟环境 `%USERPROFILE%\.rsh\venv`；
3. 优先用 `dist\wheels` 离线装 paramiko，失败再走 PyPI；
4. 生成 `%USERPROFILE%\.rsh\bin\rsh.cmd`、`rsh_mcp.cmd`；
5. 把 `%USERPROFILE%\.rsh\bin` 追加到**用户 PATH**（只改 HKCU 的 Path，可还原）；
6. 跑 `rsh doctor` 自检。重装/升级时脚本会自动停掉正在运行的守护进程，装完下次 `exec` 会自动重连（cwd 回到 root）。

**安装失败怎么办**：

| 报错 | 处理 |
|---|---|
| `找不到 Python 3` | 用 `-Python "真实路径"` 重试 |
| `paramiko 安装失败` | 看 `dist\wheels` 是否被拷全；换与本机同版本的 Python（wheels 是 win_amd64/cp314），或联网后手动 `pip install paramiko` |
| `无法加载文件 ... 因为在此系统上禁止运行脚本` | 命令前加 `powershell -NoProfile -ExecutionPolicy Bypass -File ...` |
| 中文路径报错 | 整个文件夹复制到 `C:\agentssh` 再装 |

---

## 4. 自检

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" doctor --host <IP>
```

逐项看：

- `python` / `paramiko` / `app_home` / `vault` 必须 OK；
- `daemon` 显示“未运行”是**正常**的，第一次 `open` 会自动拉起；
- `tcp:<IP>:22` 必须 OK。不通就 ping 一下，确认同网段、防火墙、IP 没变。

---

## 5. 存密码（只做一次）

先看有没有：

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" vault list
```

- 已经有 `<IP>` + `<USER>` 的条目 → **跳过本节**。
- 没有 → 用用户给你的密码存一次（密码只在一条命令里出现，不要写进脚本/文档/回答）：

```powershell
"<密码>" | & "$env:USERPROFILE\.rsh\bin\rsh.cmd" vault set --host <IP> --user <USER> --password-stdin
```

再 `vault list` 确认出现条目，`scheme` 应为 `dpapi`（Windows 上加密存储；只有当前 Windows 用户能解开）。

**如果用户没给你密码**：不要猜、不要试常见密码。让用户自己执行一次：

```powershell
rsh vault set --host <IP> --user <USER> --ask-pass
# 或
rsh open --host <IP> --user <USER> --mode 3 --ask-pass
```

---

## 6. 选模式并开会话

| 模式 | 能力 | 什么时候用 |
|---|---|---|
| **1 只读** | 只能查看（`ls/cat/head/tail/grep/find/ps/df/systemctl status/journalctl` 等），不能写、不能 sudo | 只想让智能体“先看看”，绝对不改东西 |
| **2 工作目录** | 命令随便跑，但写操作必须在 `--root`（默认远端 HOME）内；不能 `cd` 出去；不能 sudo/apt/pip | 改代码、跑构建、部署到项目目录（**默认推荐**） |
| **3 受控** | 什么都能干；遇到需要 sudo 时，要**用户在自己的终端**执行 `rsh unlock --session <名字>` 手动输密码 | 日常运维、装软件，sudo 由人把关 |
| **4 完全** | 什么都能干，sudo 密码由守护进程自动输入 | 只对用户明确说的“测试机/不重要设备”用 |

选择规则：

1. 用户明确说了模式 → 用用户指定的。
2. 用户没说 → 先问一句“要只读/项目目录/可 sudo/完全权限？”；如果用户让你自己决定，用**模式 2**，`--root` 指向项目目录。
3. 绝对不要为了绕过限制自己把模式改成 3/4；那是用户的决定。

开会话：

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" open --host <IP> --user <USER> --mode <1|2|3|4> [--root <远端目录>] [--session <名字>]
```

- 会话名默认由 IP 生成（如 `192.0.2.10`），建议起短名：`--session pi`。
- 只有一个会话时，后续命令的 `--session` 可以省略。
- 成功返回 JSON：`{"ok": true, "session": "pi", "mode": 2, "cwd": "...", ...}`。
- 已有同名会话且参数相同 → 直接复用；参数不同 → 自动重开。

---

## 7. 执行命令

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session <名字> "<命令>"
```

返回 JSON（默认）：

```json
{"ok": true, "session": "pi", "mode": 2, "exit_code": 0,
 "output": "...", "cwd": "/home/pi/project", "duration_ms": 12,
 "truncated": 0, "timed_out": false, "root": "/home/pi"}
```

判断方式：`ok` 为 true 且 `exit_code` 为 0 才算成功；`output` 是合并后的终端输出；`cwd` 是执行完后的目录。

### 引号与多行

- 命令**整体作为一个参数**传进去，内部可以有 `; && || | > >> <<EOF`、多行、引号。
- PowerShell 里外层用双引号时，`$` 会被 PowerShell 先展开。含 `$变量` 的命令，外层改用**单引号**，或写成 here-string：

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session pi 'cd /home/pi/app && echo $PATH'
```

```powershell
$cmd = @'
cat > /tmp/x.sh <<'EOF'
#!/bin/sh
echo hello $USER
EOF
sh /tmp/x.sh
'@
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session pi $cmd
```

### 持久性

- `cd /tmp`、`export FOO=bar`、`alias` 会保留到下一次 `exec`（同一个会话）。
- 不要在命令里写 `exit`/`logout`（会被拦截）；要断开会话用 `rsh close`。
- 长命令加 `--timeout 120`（默认 30 秒）；大输出加 `--max-output 1048576`（默认 256KB，超出保留头尾并标注省略字节数）。
- 需要常驻的服务用 `nohup ... &` 或 `systemctl`/`systemd-run`，不要在前台傻等。

### 常用例子

```powershell
# 看系统
& ... exec --session pi "uname -a; cat /etc/os-release | head -2; df -h"

# 改项目并跑构建
& ... exec --session pi "cd /home/pi/app && git pull && make -j4"

# 写脚本再执行（heredoc）
& ... exec --session pi "cat > /tmp/deploy.sh <<'EOF'
#!/bin/sh
set -e
echo deploy
EOF
sh /tmp/deploy.sh"

# 后台跑
& ... exec --session pi "cd /home/pi/app && nohup ./server > /tmp/server.log 2>&1 & echo started"

# 看日志（不要用 less/top/vim 这类全屏程序）
& ... exec --session pi "tail -n 100 /var/log/syslog"

# 文件传输（SFTP，走同一条 SSH 连接）
& ... put .\deploy.sh /home/pi/deploy.sh --session pi
& ... get /home/pi/app.log .\app.log --session pi
```

### 模式 3 的 sudo

```powershell
& ... exec --session pi "sudo apt update"
# 返回 ok=false, error.code=SUDO_PASSWORD_REQUIRED
```

这时**停下来**，告诉用户：

> 请在您自己的终端执行：`rsh unlock --session pi`，输入 sudo 密码后我再继续。

用户确认后重试同一条命令。不要自己猜密码、不要把密码塞进命令。

### 模式 2 的路径规则

- 写操作（`rm/mv/cp/touch/mkdir/chmod/sed -i/重定向/tar/unzip/...`）只能落在 `--root` 内。
- `cd /etc`、`cd ..`（出 root）、`echo x > /tmp/y` 都会被拒。
- 不要用 `ln -s /etc/passwd link` 之类的符号链接绕过：远端会二次解析并拒绝。
- 需要装软件/改系统 → 让用户切模式 3/4，不要自己绕。

---

## 8. 错误码与处理

| error.code | 含义 | 你该做什么 |
|---|---|---|
| `POLICY_DENIED` | 当前模式不允许 | 把 message/hint 转述给用户；需要更高权限就让用户 `rsh mode 3 --session <名字>`，**不要自己改** |
| `SUDO_PASSWORD_REQUIRED` | 模式 3 需要用户 unlock | 让用户在自己的终端跑 `rsh unlock --session <名字>`，然后重试 |
| `SUDO_AUTH_FAILED` | 保存的 sudo 密码错 | 让用户 `rsh vault set ... --ask-pass` 更新 |
| `PASSWORD_REQUIRED` | 本机没有该设备的密码 | 让用户执行 `rsh vault set ... --ask-pass`，或把密码给你后按 §5 存 |
| `AUTH_FAILED` | SSH 用户名/密码/密钥不对 | 核对 `--user` 和密码；不要反复试错以免触发封禁 |
| `TIMEOUT` / `timed_out: true` | 命令超时被 Ctrl-C | 会话仍可用；需要更久就加 `--timeout`；确认命令是否需要交互输入 |
| `SESSION_NOT_FOUND` | 会话不存在 | 先 `rsh open`，或 `rsh list` 看名字 |
| `SESSION_DEAD` | 远端 shell 被命令杀掉 | 再执行一次会自动重连（cwd 回到 root）；避免 `kill -9 $$` 这类命令 |
| `HOST_KEY_MISMATCH` | 设备重装/换了主机密钥 | 确认是用户重装过设备后，删除 `%USERPROFILE%\.rsh\known_hosts` 中对应条目再连 |
| `UNSUPPORTED_SHELL` | 远端默认 shell 不是 POSIX 系 | 让用户把默认 shell 改成 bash |
| `DANGEROUS_COMMAND` | 模式 2/3 命中高危命令 | 确认用户确实要执行后加 `--force`；否则停下来问 |
| `DAEMON_START_FAILED` | 守护进程起不来 | 看 `%USERPROFILE%\.rsh\daemon.log` 最后几行；多半是 paramiko 没装好，重跑安装脚本 |
| `SESSION_AMBIGUOUS` | 有多个会话但没指定 | 加 `--session` |

其它排查：

- `rsh` 命令找不到 → 用完整路径 `& "$env:USERPROFILE\.rsh\bin\rsh.cmd"`；PATH 要新终端才生效。
- 连不上（TCP 不通）→ ping、确认 IP/网段/防火墙、确认 SSH 端口（`--port`）。
- 输出乱码 → 工具统一 UTF-8；如果你在旧控制台看，属显示问题，JSON 内容是对的。

---

## 9. 会话维护

```powershell
& ... list                                  # 看所有会话（在线/模式/目录）
& ... mode 3 --session pi                   # 用户授权后切模式
& ... close --session pi                    # 关闭会话
& ... daemon status                         # 守护进程状态
& ... daemon restart                        # 重启（会话会自动重连）
& ... doctor --host <IP>                    # 自检
```

- 会话信息、密码、日志都在 `%USERPROFILE%\.rsh`；**不要手动改/删**，除非用户明确要求。
- 守护进程监听 `127.0.0.1` 随机端口，token 在 `daemon.json`（0600）；不需要也不能从外部连。
- 卸载（用户要求时）：`powershell -NoProfile -ExecutionPolicy Bypass -File .\uninstall.ps1`。

---

## 10. 安全红线（必须遵守）

1. 不要执行 `rm -rf /`、`mkfs*`、`dd` 写磁盘、`chmod -R 777 /`、关机/重启等命令，除非用户明确要求且当前模式允许；不要用 `--force` 绕过。
2. 不要为了“做成事”自己改权限模式、自己起 SSH/守护进程、或尝试读取 `~/.rsh/vault.json` 明文。
3. 不要把密码、token、私钥写进命令、脚本、日志或最终回答；`--password` 只在必要时用一次。
4. 改远端配置前先备份（`cp x x.bak`）；不确定路径先 `ls`/`cat` 确认。
5. 不要操作与任务无关的设备/目录；不要上传包含密钥/隐私的文件。
6. 用户说“测试机”才可以放宽；生产设备默认用模式 3，且大动作先说明。

---

## 11. 完成后向用户汇报（模板）

> 已安装并连通：
> - 设备：`<USER>@<IP>`，会话名 `<名字>`，模式 `<N>`
> - 自检：python/paramiko/daemon/TCP 全部 OK；密码已加密保存（或：需要您执行一次 `rsh vault set ... --ask-pass`）
> - 验证命令：`uname -a` 返回 `<...>`
> 接下来我可以直接执行命令了，例如：`rsh exec --session <名字> "..."`。

---

## 12. Linux / macOS 手动安装（不在 Windows 时）

没有 install.ps1 也能用，只需 Python 3.9+ 和网络：

```bash
python3 -m venv ~/.rsh/venv
~/.rsh/venv/bin/pip install paramiko
mkdir -p ~/.rsh/app && cp -r src/* ~/.rsh/app/
# 以后这样调用（不需要 PATH）
python3 ~/.rsh/app/rsh.py doctor --host <IP>
"<密码>" | python3 ~/.rsh/app/rsh.py vault set --host <IP> --user <USER> --password-stdin
python3 ~/.rsh/app/rsh.py open --host <IP> --user <USER> --mode 2 --session pi
python3 ~/.rsh/app/rsh.py exec --session pi "uname -a"
```

想更顺手可以加别名：`alias rsh='python3 ~/.rsh/app/rsh.py'`。
Linux 上密码保险库退化为 0600 文件（`~/.rsh/vault.json`），不是 DPAPI，注意本机权限。

---

## 13. 附：MCP（可选）

如果用户用的客户端支持 MCP stdio，可以直接配：

```json
{
  "mcpServers": {
    "agentssh": {
      "command": "C:\\Users\\<你>\\.rsh\\bin\\rsh_mcp.cmd",
      "args": []
    }
  }
}
```

工具：`ssh_open`、`ssh_exec`、`ssh_list`、`ssh_close`、`ssh_unlock`、`ssh_upload`、`ssh_download`、`ssh_status`。
规则与上面完全一致：`ssh_unlock` 不会替你输密码，只返回“请用户在自己的终端执行 rsh unlock”。

---

**开始吧：先做第 2、3 步，装完把 `doctor` 的输出贴出来（或自己核对），再继续存密码和连设备。**
