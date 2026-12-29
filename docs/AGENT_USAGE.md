# 给智能体的使用说明（rsh 已安装，直接用）

> **本机已经装好 rsh，不要再安装、不要改 `%USERPROFILE%\.rsh` 里的任何文件。**
> **守护进程必须由用户亲自拉起。** 用户双击桌面「rsh 启动器」（或在自己终端运行 `rsh start`），
> 在窗口里选择已保存设备或输入设备 IP/密码并选择权限模式后，你才能用 `rsh exec` 等命令。
> **你不能自己启动守护进程、不能自己 `open` 会话、不能自己切换模式。** 密码由用户输入，默认只存在启动器窗口内存里；
> 用户若选择「记住这台设备」并勾选“保存密码”，只有 DPAPI 加密后的密文写进 `devices.json`，你也不要尝试解密或复制它。
> **用户在启动器窗口里能看到你的每一条命令**（时间/退出码/耗时/命令原文，并同步写进 `daemon.log`）。
> **模式1 是只读：`put` 上传会被拒绝**；需要上传请让用户切换到模式2/3/4。
> **安装位置**：标准安装包默认装在 `%ProgramFiles%\rsh`（需要管理员权限），安装时已加入用户 PATH（可选）。当前进程 PATH 没刷新时，完整路径用 `& "$env:ProgramFiles\rsh\rsh.cmd"`；源码安装的完整路径是 `& "$env:USERPROFILE%\.rsh\bin\rsh.cmd"`。

---

## 0. 先确认能用的就绪检查

```powershell
rsh doctor --human
```

看到 `python / paramiko / app_home` 都是 OK 就说明装好了。
`daemon` 显示“未运行”表示**用户还没拉起启动器**——这不是错误，按第 2 节请用户拉起。
如果提示命令不存在或 Python 报错，说明这台机器还没装，让用户按 `AGENT_GUIDE.md` 装一次。

---

## 1. 入口命令

```powershell
rsh <子命令> ...
```

- 优先用 `rsh ...`；如果当前进程的 PATH 还没刷新导致找不到，用上面的完整路径（标准安装 `%ProgramFiles%\rsh\rsh.cmd`，源码安装 `%USERPROFILE%\.rsh\bin\rsh.cmd`）。
- 所有命令默认输出 JSON：`ok`、`exit_code`、`output`、`cwd`、`error{code,message,hint}`。
- 判断成功：`ok == true` 且 `exit_code == 0`。

---

## 2. 先看有没有现成会话

```powershell
rsh list
```

- 返回 `ok:true` 且有你需要的设备 → 直接跳到第 3 节执行。
- 返回 `error.code = DAEMON_NOT_RUNNING` → **用户还没拉起启动器**。停下来，请用户：

  > 请双击桌面「rsh 启动器」（或安装目录下的「启动rsh.cmd」），
  > 在窗口右侧填设备 IP、用户名、密码并选权限模式（默认 3 受控；1 只读 / 2 工作目录 / 3 受控 / 4 完全），点「连接」；
  > 如果左侧已有保存的设备，点选它即可（密码已加密保存时留空沿用）。
  > 保持那个窗口打开，我再继续。

  用户也可以在自己的终端运行 `rsh start`（控制台向导用 `rsh start --console`）。**不要替用户输入密码、不要自己起进程。**
  用户问起有哪些设备时，可以告诉他运行 `rsh devices` 查看清单（不会显示密码）。
- 返回 `USER_LAUNCH_REQUIRED`（比如你试了 `open`/`mode`）→ 同样请用户在启动器里操作。
- 用完**不要随便 close**；close 之后会话就没了，要再用得请用户重新拉起启动器。

---

## 3. 执行命令

```powershell
rsh exec "<命令>"
```

只有一个会话时 `--session` 可省略；需要时加 `--session <名字>`。

例：

```powershell
rsh exec "uname -a; whoami; pwd; uptime"
```

- **持久会话**：`cd /tmp`、`export FOO=1` 会保留到下一次 `exec`（只要启动器窗口还开着）。
- 命令里可以有 `; && || | > >> <<EOF`、多行、引号。
- PowerShell 引号：外层双引号时 `$变量` 会先被 PowerShell 展开；含 `$` 的命令改用**单引号**或 here-string。
- 默认超时 120 秒；更长的命令用 `rsh exec --background "<命令>"` 启动后台任务，立即拿到 `job_id`，再用 `rsh job status/log/wait/kill <job_id>` 查询或控制；大输出加 `--max-output 1048576`（默认 256KB）或用后台任务分页读取 `rsh job log <job_id> --offset N`。
- 也可以用 `--file <脚本路径>` 或 `--stdin` 传整段命令，避免多层引号转义。
- 常驻服务用 `nohup ... &` 或 `systemctl`；不要用 `vim/top/less` 这类全屏程序（会占住会话）。

**文件传输（SFTP，走同一条连接）：**

```powershell
rsh put .\deploy.sh /home/pi/deploy.sh
rsh get /home/pi/app.log .\app.log
rsh put .\dist /home/pi/dist --recursive
```

---

## 4. 四种模式（由用户在启动器里选定，你必须尊重）

| 模式 | 能做什么 | 被拦住时 |
|---|---|---|
| **1 只读** | 只能查看：`ls/cat/head/tail/grep/find/ps/df/systemctl status/journalctl` 等；不能写、不能 sudo | `POLICY_DENIED` |
| **2 工作目录** | 命令随便跑，但写操作必须在用户指定的工作目录内；不能 `cd` 出去；不能 sudo/apt/pip | `POLICY_DENIED` |
| **3 受控** | 全部能干；需要 sudo 时**用户手动 unlock** | `SUDO_PASSWORD_REQUIRED` |
| **4 完全** | 全部能干；仅当命令包含 sudo 段时自动输入 sudo 密码（每条命令最多一次） | — |

**模式在用户拉起启动器时就定好了，你不能改。** 需要更高/更低权限时，请用户关闭启动器窗口、重新双击并选择新模式；不要自己 `rsh mode`（会被拒）。

**模式 3 的 sudo 流程：**

```powershell
& ... exec "sudo apt update"
# 返回 ok=false, error.code=SUDO_PASSWORD_REQUIRED
```

停下来告诉用户：

> 请在您自己的终端执行：`rsh unlock --ask-pass`，输入 sudo 密码后我再继续。

用户确认后重试同一条命令。**不要自己猜密码、不要把密码塞进命令。**

**模式 2 的路径规则：** 写文件/删除/移动/重定向只能落在工作目录内；`cd /etc`、`cd ..`、`cd -- /etc`、`cd -P /etc` 出目录、`echo x > /tmp/y` 都会被拒；`cd` 只能带一个普通目录参数，后续命令按切换后的目录判定。不要在命令里让解释器从 stdin/heredoc/管道读代码（`python3 <<EOF`、`python3 -`、`bash -s`、`echo ... | python3`），把脚本写到工作目录内再执行；`awk` 必须用 `-f script.awk`。需要超出就请用户重新拉起并选模式 3/4。

---

## 5. 错误码速查

| code | 你该做什么 |
|---|---|
| `DAEMON_NOT_RUNNING` | 用户没拉起启动器（或窗口已关）。请用户双击桌面「rsh 启动器」输入 IP/密码/模式后再试 |
| `USER_LAUNCH_REQUIRED` | 你试了 `open`/`mode`/`daemon start` 等用户专属操作。改请用户在启动器里做 |
| `POLICY_DENIED` | 当前模式不允许；把 message/hint 转述给用户，需要更高权限请用户重新拉起选模式 |
| `SUDO_PASSWORD_REQUIRED` | 让用户在自己终端 `rsh unlock --ask-pass`，然后重试 |
| `SUDO_AUTH_FAILED` | sudo 密码错；请用户核对后重新拉起启动器输入正确密码 |
| `AUTH_FAILED` | 用户名/密码错；请用户在启动器里核对重输，不要反复试 |
| `TIMEOUT`（`timed_out: true`） | 命令超时被 Ctrl-C；会话仍可用，加 `--timeout` 或改非交互写法 |
| `SESSION_NOT_FOUND` | 会话不存在（可能已 close 或启动器退出）；请用户重新拉起 |
| `SESSION_DEAD` | 远端 shell 被命令杀掉；再执行一次会用启动时的密码自动重连（窗口需保持打开） |
| `HOST_KEY_MISMATCH` | 设备重装/换密钥；确认后让用户删 `%USERPROFILE%\.rsh\known_hosts` 里对应条目 |
| `DANGEROUS_DENIED` | 模式 2/3 命中高危命令，用户未批准；请让用户在启动器弹窗确认，不能自行用 `--force` 放行 |

其它：`rsh` 找不到就用完整路径；TCP 不通就 ping / 确认 IP、端口、防火墙。

---

## 6. 红线

1. 不要重新安装、不要改/删 `%USERPROFILE%\.rsh` 下的文件（daemon.json、known_hosts 等）。
2. **不要自己拉起守护进程、不要自己 `open` 会话、不要自己切模式、不要读取任何密码文件。** 这些全是用户的动作。
3. 不要执行 `rm -rf /`、`mkfs*`、`dd` 写磁盘、`chmod -R 777 /`、关机/重启，除非用户明确要求；`--force` 已停用，高危命令必须由用户在启动器弹窗批准。
4. 不要把密码/token/私钥写进命令、脚本、日志或回答。
5. 改远端配置前先备份；不确定路径先 `ls/cat` 确认。

---

## 7. 会话维护

```powershell
& ... list                       # 看会话（在线/模式/目录）
& ... close                      # 关闭会话（之后要再用需用户重新拉起启动器）
& ... daemon status              # 守护进程状态
& ... daemon stop                # 停止守护进程
```

`daemon start` / `daemon restart` / `rsh mode` / `rsh open` 都已停用，只会返回引导提示。

---

## 8. 干完活怎么汇报

> 已连上：`<用户名>@<IP>`，模式 `<N>`（由您在启动器中选定）。
> 验证：`uname -a` 返回 `<...>`。
> 接下来可直接执行：`rsh exec "..."`。保持启动器运行即可（可挂到系统托盘后台，不要点「断开并停止」）；托盘右键「断开并退出」或选择直接退出才会断开。

---

## 附：什么时候才需要重新安装

- 换了一台 Windows 电脑 → 双击 `rsh-setup-<版本>.exe` 安装包（或让智能体按 `AGENT_GUIDE.md` 装一次）。
- 同一台电脑换了另一个 Windows 用户 → 该用户没有 `~/.rsh`，也需要装一次。
- 同一台电脑、同一个 Windows 用户 → **装一次就够**，不需要再装。