# 智能体安装与使用说明（agentssh / rsh）

> **你是智能体**。用户把这个文件夹（或压缩包）交给你，让你自己安装。
> 只需要读本文件，按顺序照着做即可；`说明.md` 是给人看的背景资料，不用读。
> **如果本机已经装过 rsh（`Get-Command rsh` 能找到，或 `%ProgramFiles%\rsh\rsh.exe`（旧版为 `%LOCALAPPDATA%\Programs\rsh\rsh.exe`）、`%USERPROFILE%\.rsh\bin\rsh.cmd` 存在），不要重装，改读 `AGENT_USAGE.md` 直接用。**
>
> **优先用标准安装包（1.4.1 起为 GPLv3 开源）**：双击仓库根目录下的 `Releases\<版本>\rsh-setup-<版本>.exe`，由用户自己阅读并接受 GPLv3 许可证、选择安装目录。安装包已自带 Python 与 paramiko，**不需要本机 Python，也不要再用 `setup\install.ps1` 覆盖**。智能体不能替用户点“我接受协议”。

**一句话原理**：用户双击桌面「rsh 启动器」拉起一个前台守护进程，选择已保存设备或输入设备 IP/密码并选择权限模式；之后你每次只要跑一条本机命令（`rsh exec`），就能在远端执行命令并拿到 JSON 结果。远端会话是持久交互式 shell，`cd`、`export`、后台任务在多次调用之间都保留。**关闭启动器窗口 = 断开 SSH 并停止服务；默认密码不写盘（用户可选加密保存设备），且窗口会实时打印你的每条命令。**

> **你不能自己拉起守护进程、不能自己 open 会话、不能自己切模式。** 这些是用户的动作。

---

## 0. 你拿到了什么

```
<仓库根目录>/
  README.md          ← 项目说明
  LICENSE            ← GPLv3 许可证
  setup/
    启动rsh.cmd      ← 用户双击入口（仅源码布局；安装包版在安装目录与开始菜单）
    install.ps1      ← 源码安装（仅当没有安装包时使用）
    uninstall.ps1    ← 源码安装的卸载/还原
  docs/
    AGENT_GUIDE.md   ← 本文件（智能体安装+使用说明）
    AGENT_USAGE.md   ← 已装好机器用的使用说明
    说明.md / SECURITY.md / CHANGELOG.md / README.txt / THIRD_PARTY_NOTICES.md / SOURCE.txt
  Releases/<版本>/   ← 预构建安装包 rsh-setup-<版本>.exe（若仓库/发布页提供）
  packaging/
    build-inno.ps1   ← 正式发布：PyInstaller + Inno Setup（inno/rsh.iss 向导定义）
    wheels/          ← 离线 paramiko 依赖（Windows x64 / CPython 3.14；其他版本需联网）
  scripts/           ← 程序本体（rsh.py / launcher.py / rsh_mcp.py / agent_ssh/）
  tests/             ← 自测脚本（可选）
```

支持：Windows 10/11（PowerShell 5.1+，推荐 PowerShell 7）。
目标设备：任何能 SSH 登录的 Linux（树莓派、Ubuntu、Debian、OpenWrt 等，POSIX shell）。

> 如果你拿到的是 `.zip`：先解压到一个**纯英文路径**（例如 `C:\agentssh`），再 `cd` 进去。中文路径在部分 PowerShell/安装场景会出问题。

---

## 1. 最短路径（有经验的智能体直接照抄）

```powershell
# 0) 进入安装包目录（换成实际路径）
cd C:\agentssh

# 1) 安装（Python 用系统里 3.9+ 的解释器路径，见第 3 节）
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup\install.ps1 -Python "C:\Users\<你>\AppData\Local\Programs\Python\Python314\python.exe"

# 2) 自检（python/paramiko/app_home 应 OK；daemon 未运行是正常的，等用户拉起）
rsh doctor --host <IP>

# 3) 请用户双击桌面「rsh 启动器」，输入 IP/用户名/密码并选择模式（你不能替做）

# 4) 用户拉起后，执行
rsh exec "uname -a; whoami; pwd"
```

> 当前已打开的终端/DSH 进程可能还没刷新 PATH：标准安装包的完整路径是 `& "$env:ProgramFiles\rsh\rsh.cmd"`，源码安装是 `& "$env:USERPROFILE\.rsh\bin\rsh.cmd"`。新开的终端可以直接写 `rsh ...`。

---

## 2. 先确认环境

```powershell
python --version
py -3 --version
(Get-Command python).Source
```

要求 **Python 3.9+**。如果 `python` 打开的是应用商店占位页，就用 `py -3` 或 `Get-Command py` 的路径，或直接找 `C:\Users\<你>\AppData\Local\Programs\Python\Python3xx\python.exe`。

如果用户机器上没有 Python：**停下来告诉用户需要安装 Python 3.9+**，不要自己下载安装包乱装。

---

## 3. 安装

```powershell
cd <安装包目录>
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup\install.ps1 -Python "<python.exe 的绝对路径>"
```

也可以不带 `-Python`，脚本会自动找 `python` / `py -3`。

**成功标志**（最后几行）：

```
[OK] python     ...
[OK] paramiko   5.x
[OK] app_home   C:\Users\<你>\.rsh
[!!] daemon     未运行（请用户双击桌面「rsh 启动器」或运行 rsh start 拉起）
安装完成。
```

（daemon 那行是提示，不是失败。）

安装脚本做的事（了解即可，出问题有用）：

1. 复制 `scripts/` → `%USERPROFILE%\.rsh\app`；
2. 建虚拟环境 `%USERPROFILE%\.rsh\venv`；
3. 优先用 `packaging\wheels` 离线装 paramiko，失败再走 PyPI（wheels 只适配 CPython 3.14，其他版本会直接走 PyPI）；
4. 生成 `%USERPROFILE%\.rsh\bin\rsh.cmd`、`rsh_mcp.cmd`、`启动rsh.cmd`、`rsh-start.cmd`；
5. 把 `%USERPROFILE%\.rsh\bin` 追加到**用户 PATH**（只改 HKCU 的 Path，可还原）；
6. 跑 `rsh doctor` 自检。重装/升级时脚本会自动停掉正在运行的守护进程。

**安装失败怎么办**：

| 报错 | 处理 |
|---|---|
| `找不到 Python 3` | 用 `-Python "真实路径"` 重试 |
| `paramiko 安装失败` | 看 `packaging\wheels` 是否被拷全；换与本机同版本的 Python（wheels 是 win_amd64/cp314），或联网后手动 `pip install paramiko` |
| `无法加载文件 ... 因为在此系统上禁止运行脚本` | 命令前加 `powershell -NoProfile -ExecutionPolicy Bypass -File ...` |
| 中文路径报错 | 整个文件夹复制到 `C:\agentssh` 再装 |

---

## 4. 自检

```powershell
rsh doctor --host <IP>
```

逐项看：

- `python` / `paramiko` / `app_home` 必须 OK；
- `daemon` 显示“未运行”是**正常**的——要等用户双击启动器拉起；
- `tcp:<IP>:22` 必须 OK。不通就 ping 一下，确认同网段、防火墙、IP 没变。

---

## 5. 让用户拉起启动器（关键步骤，你不能替做）

告诉用户：

> 请双击桌面「rsh 启动器」（或安装目录下的「启动rsh.cmd」）。
> 在窗口右侧填 IP、SSH 端口（默认 22）、用户名、密码，选权限模式（默认 3 受控；模式 2 再填工作目录），点「连接」。
> 如果以前存过设备，左侧点选它即可（密码已加密保存时留空沿用）；「记住这台设备」「保存密码」默认不勾选，由用户自己决定。
> 看到“已连接”后保持启动器运行（可挂到系统托盘后台，不要点「断开并停止」），我就能执行命令了。

如果用户更习惯控制台向导，也可以在自己的终端运行 `rsh start --console`（同样的连接流程，逐项输入 IP/端口/用户名/密码/模式）。

- **密码由用户亲自输入**，默认只存在启动器窗口内存里；只有用户选择“保存设备”时，才写入 DPAPI 加密的 `devices.json`（换 Windows 账号解不开）。
- 不要替用户输入密码、不要猜密码、不要自己起进程、不要尝试解密 `devices.json`。
- 用户在启动器窗口能实时看到你的每条命令（也写进 `daemon.log`），不要做不想被看到的事。
- 用户拉起后，`rsh list` 会返回 `ok:true` 和会话信息；这时再继续。

---

## 6. 权限模式（用户在启动器里选）

| 模式 | 能力 | 什么时候用 |
|---|---|---|
| **1 只读** | 只能查看（`ls/cat/head/tail/grep/find/ps/df/systemctl status/journalctl` 等），不能写、不能 sudo | 只想让智能体“先看看”，绝对不改东西 |
| **2 工作目录** | 命令随便跑，但写操作必须在工作目录内；不能 `cd` 出去；不能 sudo/apt/pip | 改代码、跑构建、部署到项目目录 |
| **3 受控** | 什么都能干；遇到需要 sudo 时，要**用户在自己的终端**执行 `rsh unlock --ask-pass` 手动输密码 | 日常运维、装软件，sudo 由人把关 |
| **4 完全** | 什么都能干，仅当命令包含 sudo 段时自动输入 sudo 密码（每条命令最多一次） | 只对用户明确说的“测试机/不重要设备”用 |

模式由用户在启动器里选定，**你不能改**。需要不同模式时，请用户关闭启动器窗口、重新双击并选择。

---

## 7. 执行命令

```powershell
rsh exec "<命令>"
```

返回 JSON（默认）：

```json
{"ok": true, "session": "192.168.1.50", "mode": 2, "exit_code": 0,
 "output": "...", "cwd": "/home/pi/project", "duration_ms": 12,
 "truncated": 0, "timed_out": false, "root": "/home/pi"}
```

判断方式：`ok` 为 true 且 `exit_code` 为 0 才算成功；`output` 是合并后的终端输出；`cwd` 是执行完后的目录。

### 引号与多行

- 命令**整体作为一个参数**传进去，内部可以有 `; && || | > >> <<EOF`、多行、引号。
- PowerShell 里外层用双引号时，`$` 会被 PowerShell 先展开。含 `$变量` 的命令，外层改用**单引号**，或写成 here-string。
- 也可以用 `--file <脚本路径>` 或 `--stdin` 传整段命令，避免多层引号转义（CRLF 自动转 LF）。

### 持久性

- `cd /tmp`、`export FOO=bar`、`alias` 会保留到下一次 `exec`（只要启动器窗口还开着）。
- 不要在命令里写 `exit`/`logout`（会被拦截）。
- 默认超时 120 秒；更长的命令用 `rsh exec --background "<命令>"` 启动后台任务，返回 `job_id`，再用 `rsh job status/log/wait/kill <job_id>` 查询/分页读取/终止；大输出加 `--max-output 1048576`（默认 256KB，超出保留头尾并标注省略字节数）。
- 需要常驻的服务用 `nohup ... &` 或 `systemctl`/`systemd-run`，不要在前台傻等。

### 文件传输（SFTP）

```powershell
& ... put .\deploy.sh /home/pi/deploy.sh
& ... get /home/pi/app.log .\app.log
& ... put .\dist /home/pi/dist --recursive      # 递归上传目录
& ... put .\run.sh /home/pi/run.sh --mode 755   # 指定远端权限
```

### 模式 3 的 sudo

```powershell
& ... exec "sudo apt update"
# 返回 ok=false, error.code=SUDO_PASSWORD_REQUIRED
```

这时**停下来**，告诉用户：

> 请在您自己的终端执行：`rsh unlock --ask-pass`，输入 sudo 密码后我再继续。

用户确认后重试同一条命令。不要自己猜密码、不要把密码塞进命令。

### 模式 2 的路径规则

- 写操作（`rm/mv/cp/touch/mkdir/chmod/sed -i/重定向/tar/unzip/curl/wget/install/gzip/...`）只能落在工作目录内。
- `cd /etc`、`cd ..`（出目录）、`cd -- /etc`、`cd -P /etc`、`echo x > /tmp/y` 都会被拒；`cd` 只能带一个普通目录参数，之后的命令按切换后的目录判定。
- 不要让解释器从 stdin/heredoc/管道读程序（`python3 <<EOF`、`python3 -`、`bash -s`、`echo ... | python3` 等都会被拒），把脚本写成工作目录内的文件再 `python3 script.py` / `bash script.sh`；`awk` 必须用 `-f script.awk`。
- 不要用符号链接绕过：远端会二次解析并拒绝；目录上传也会逐级检查，不会穿过已存在的符号链接目录或文件。
- 需要装软件/改系统 → 让用户重新拉起选模式 3/4，不要自己绕。

---

## 8. 错误码与处理

| error.code | 含义 | 你该做什么 |
|---|---|---|
| `DAEMON_NOT_RUNNING` | 用户没拉起启动器（或窗口已关） | 请用户双击桌面「rsh 启动器」输入 IP/密码/模式后再试 |
| `USER_LAUNCH_REQUIRED` | 你试了 open/mode/daemon start 等用户专属操作 | 改请用户在启动器里做 |
| `POLICY_DENIED` | 当前模式不允许 | 把 message/hint 转述给用户；需要更高权限请用户重新拉起选模式 |
| `SUDO_PASSWORD_REQUIRED` | 模式 3 需要用户 unlock | 让用户在自己终端跑 `rsh unlock --ask-pass`，然后重试 |
| `SUDO_AUTH_FAILED` | sudo 密码错 | 请用户核对后重新拉起启动器输入正确密码 |
| `AUTH_FAILED` | SSH 用户名/密码/密钥不对 | 请用户在启动器里核对重输；不要反复试错以免触发封禁 |
| `TIMEOUT` / `timed_out: true` | 命令超时被 Ctrl-C | 会话仍可用；需要更久就加 `--timeout` |
| `SESSION_NOT_FOUND` | 会话不存在（已 close 或启动器退出） | 请用户重新拉起启动器 |
| `SESSION_DEAD` | 远端 shell 被命令杀掉 | 再执行一次会用启动时的密码自动重连（窗口需保持打开） |
| `HOST_KEY_MISMATCH` | 设备重装/换了主机密钥 | 确认是用户重装过设备后，删除 `%USERPROFILE%\.rsh\known_hosts` 中对应条目再连 |
| `UNSUPPORTED_SHELL` | 远端默认 shell 不是 POSIX 系 | 让用户把默认 shell 改成 bash |
| `DANGEROUS_DENIED` | 模式 2/3 命中高危命令，用户未批准 | 请让用户在启动器弹窗点「允许执行本次」；不能自行加 `--force` 放行 |

其它排查：

- `rsh` 命令找不到 → 标准安装用 `& "$env:ProgramFiles\rsh\rsh.cmd"`，源码安装用 `& "$env:USERPROFILE\.rsh\bin\rsh.cmd"`；PATH 要新终端才生效。
- 连不上（TCP 不通）→ ping、确认 IP/网段/防火墙、确认 SSH 端口。
- 输出乱码 → 工具统一 UTF-8；如果你在旧控制台看，属显示问题，JSON 内容是对的。

---

## 9. 会话维护

```powershell
& ... list                                  # 看会话（在线/模式/目录）
& ... close                                 # 关闭会话（之后要再用需用户重新拉起）
& ... daemon status                         # 守护进程状态
& ... daemon stop                           # 停止守护进程
& ... doctor --host <IP>                    # 自检
```

- `daemon start` / `daemon restart` / `rsh mode` / `rsh open` 已停用，只返回引导提示。
- 日志在 `%USERPROFILE%\.rsh\daemon.log`；**不要手动改/删** `.rsh` 下的文件，除非用户明确要求。
- 守护进程监听 `127.0.0.1` 随机端口，token 在 `daemon.json`（Windows `icacls` 仅当前用户 / POSIX 0600）；不需要也不能从外部连。
- 卸载（用户要求时）：标准安装包版在“设置 → 应用”里卸载 rsh（或开始菜单「卸载 rsh」）；源码安装运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\setup\uninstall.ps1`。

---

## 10. 安全红线（必须遵守）

1. 不要执行 `rm -rf /`、`mkfs*`、`dd` 写磁盘、`chmod -R 777 /`、关机/重启等命令，除非用户明确要求且当前模式允许；`--force` 已停用，高危命令必须由用户在启动器弹窗批准。
2. **不要自己拉起守护进程、不要自己 open 会话、不要自己切模式、不要读取任何密码文件。** 这些全是用户的动作。
3. 不要把密码、token、私钥写进命令、脚本、日志或最终回答。
4. 改远端配置前先备份（`cp x x.bak`）；不确定路径先 `ls`/`cat` 确认。
5. 不要操作与任务无关的设备/目录；不要上传包含密钥/隐私的文件。
6. 用户说“测试机”才可以放宽；生产设备默认用模式 3，且大动作先说明。

---

## 11. 完成后向用户汇报（模板）

> 已安装。请您双击桌面「rsh 启动器」，选择已保存设备或输入设备 IP/密码并选择模式后告诉我。
> 拉起后我会验证：`uname -a`，然后就可以直接执行命令了。
> （保持启动器运行，可挂到托盘后台；点「断开并停止」或托盘右键「断开并退出」才会断开。窗口会实时显示我执行的每条命令；密码默认不落盘，您也可以选择加密保存。）

---

## 12. Linux / macOS 手动安装（不在 Windows 时）

没有 setup\install.ps1 也能用，只需 Python 3.9+ 和网络：

```bash
python3 -m venv ~/.rsh/venv
~/.rsh/venv/bin/pip install paramiko
mkdir -p ~/.rsh/app && cp -r scripts/* ~/.rsh/app/
# 用户在自己的终端交互式拉起（输入 IP/密码/模式）
python3 ~/.rsh/app/rsh.py start
# 另开终端执行
python3 ~/.rsh/app/rsh.py exec "uname -a"
```

想更顺手可以加别名：`alias rsh='python3 ~/.rsh/app/rsh.py'`。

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

工具：`ssh_exec`、`ssh_job`、`ssh_list`、`ssh_close`、`ssh_upload`、`ssh_download`、`ssh_status`。
规则与上面完全一致；`ssh_exec` 支持 `background=true` 启动长任务后由 `ssh_job` 管理，`ssh_upload` 支持 `recursive`。高危命令由用户在启动器审批，MCP 不提供 `force` 字段。

---

**开始吧：先做第 2、3 步装好，把 `doctor` 的输出核对一遍，然后请用户双击启动器拉起，再继续执行命令。**