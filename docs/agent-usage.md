# 给智能体的使用说明（rsh 已安装，直接用）

> **本机已经装好 rsh，不要再安装、不要改 `%USERPROFILE%\.rsh` 里的任何文件。**
> 你只需要用下面的命令连设备、执行命令、拿结果。
> （只有“换了一台电脑”或“换了 Windows 用户”才需要重新安装，见文末。）

---

## 0. 先确认能用的就绪检查

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" doctor --human
```

看到 `python / paramiko / app_home / vault` 都是 OK 就能用。
`daemon` 显示“未运行”是正常的：第一次 `exec` 会自动拉起。
如果提示命令不存在或 Python 报错，说明这台机器还没装，让用户按 `agent-guide.md` 装一次（每台机器只装一次）。

---

## 1. 入口命令

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" <子命令> ...
```

- 推荐一直用这个**完整路径**：当前进程的 PATH 可能没刷新，直接写 `rsh` 可能找不到。
- 新开的终端里也可以直接用 `rsh ...`。
- 所有命令默认输出 JSON：`ok`、`exit_code`、`output`、`cwd`、`error{code,message,hint}`。
- 判断成功：`ok == true` 且 `exit_code == 0`。

---

## 2. 先看有没有现成会话

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" list
```

- 会话是**本机共享**的：别的智能体开过的会话你也能直接用。
- 看到你要的设备（比如 `pi`）→ 直接跳到第 4 节。
- 没有 → 第 3 节开一个。
- 用完**不要随便 close 别人的会话**；要关先确认是你自己开的。

---

## 3. 没有会话时：开一个

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" open --host <IP> --user <用户名> --mode <1|2|3|4> --session <短名字>
```

例：

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" open --host 192.0.2.10 --user pi --mode 2 --session pi
```

- **密码已经加密保存在本机保险库，通常不用再输**，`open` 会自动用。
- 如果报 `PASSWORD_REQUIRED`：本机没存该设备的密码，让用户在他的终端执行一次
  `rsh vault set --host <IP> --user <用户名> --ask-pass`，然后重试。
- 模式怎么选：
  - 用户指定了 → 用指定的；
  - 用户没指定 → 默认 **2**（只能改项目目录）；
  - 要装软件/改系统/重启服务 → 让用户切 **3** 或 **4**，不要自己改；
  - **4** 只对用户明确说的测试机用。

---

## 4. 执行命令

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session <名字> "<命令>"
```

例：

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session pi "uname -a; whoami; pwd; uptime"
```

- **持久会话**：`cd /tmp`、`export FOO=1` 会保留到下一次 `exec`（同一个会话）。
- 命令里可以有 `; && || | > >> <<EOF`、多行、引号。
- PowerShell 引号：
  - 外层用双引号时，命令里的 `$变量` 会先被 PowerShell 展开；含 `$` 的命令改用**单引号**。
  - 多行/heredoc 用 here-string：

```powershell
$cmd = @'
cd /home/pi/app && for f in *.log; do echo "$f"; done
'@
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session pi $cmd
```

- 长命令加 `--timeout 120`（默认 30 秒）；大输出加 `--max-output 1048576`（默认 256KB）。
- 常驻服务用 `nohup ... &` 或 `systemctl`，不要前台傻等；不要用 `vim/top/less` 这类全屏程序（会占住会话）。

**文件传输（SFTP，走同一条连接）：**

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" put .\deploy.sh /home/pi/deploy.sh --session pi
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" get /home/pi/app.log .\app.log --session pi
```

---

## 5. 四种模式（必须尊重）

| 模式 | 能做什么 | 被拦住时 |
|---|---|---|
| **1 只读** | 只能查看：`ls/cat/head/tail/grep/find/ps/df/systemctl status/journalctl` 等；不能写、不能 sudo | `POLICY_DENIED` |
| **2 工作目录** | 命令随便跑，但写操作必须在 `--root`（默认远端 HOME）内；不能 `cd` 出去；不能 sudo/apt/pip | `POLICY_DENIED` |
| **3 受控** | 全部能干；需要 sudo 时**用户手动 unlock** | `SUDO_PASSWORD_REQUIRED` |
| **4 完全** | 全部能干；sudo 密码由守护进程自动输入 | — |

**模式 3 的 sudo 流程（重要）：**

```powershell
& ... exec --session pi "sudo apt update"
# 返回 ok=false, error.code=SUDO_PASSWORD_REQUIRED
```

这时停下来告诉用户：

> 请在您自己的终端执行：`rsh unlock --session pi`，输入 sudo 密码后我再继续。

用户确认后重试同一条命令。**不要自己猜密码、不要把密码塞进命令、不要改模式绕过。**

**模式 2 的路径规则：** 写文件/删除/移动/重定向只能落在 `--root` 内；`cd /etc`、`cd ..` 出 root、`echo x > /tmp/y` 都会被拒。需要超出就请用户切模式 3/4。

---

## 6. 错误码速查

| code | 你该做什么 |
|---|---|
| `POLICY_DENIED` | 当前模式不允许；把 message/hint 转述给用户，需要更高权限让用户 `rsh mode 3 --session <名字>` |
| `SUDO_PASSWORD_REQUIRED` | 让用户在自己的终端 `rsh unlock --session <名字>`，然后重试 |
| `SUDO_AUTH_FAILED` | 密码错；让用户 `rsh vault set ... --ask-pass` 更新 |
| `PASSWORD_REQUIRED` | 本机没存该设备密码；让用户 `rsh vault set ... --ask-pass` |
| `AUTH_FAILED` | 用户名/密码错；核对后找用户确认，不要反复试 |
| `TIMEOUT`（`timed_out: true`） | 命令超时被 Ctrl-C；会话仍可用，加 `--timeout` 或改非交互写法 |
| `SESSION_NOT_FOUND` | 先 `open`，或 `list` 看会话名 |
| `SESSION_DEAD` | 远端 shell 被命令杀掉了；再执行一次会自动重连（cwd 回到 root） |
| `HOST_KEY_MISMATCH` | 设备重装/换密钥；确认后让用户删 `%USERPROFILE%\.rsh\known_hosts` 里对应条目 |
| `DANGEROUS_COMMAND` | 模式 2/3 命中高危命令；确认用户真要执行再加 `--force` |
| `SESSION_AMBIGUOUS` | 有多个会话；加 `--session` |

其它：`rsh` 找不到就用完整路径；TCP 不通就 ping / 确认 IP、端口、防火墙。

---

## 7. 红线

1. 不要重新安装、不要改/删 `%USERPROFILE%\.rsh` 下的文件（vault、daemon.json、sessions.json、known_hosts）。
2. 不要为了绕过限制自己改模式、自己起 SSH/守护进程、或读取密码文件。
3. 不要执行 `rm -rf /`、`mkfs*`、`dd` 写磁盘、`chmod -R 777 /`、关机/重启，除非用户明确要求；不要用 `--force` 绕。
4. 不要把密码/token/私钥写进命令、脚本、日志或回答。
5. 改远端配置前先备份；不确定路径先 `ls/cat` 确认。

---

## 8. 会话维护

```powershell
& ... list                       # 看会话（在线/模式/目录）
& ... mode 3 --session pi        # 用户授权后切模式
& ... close --session pi         # 关闭（先确认是自己的会话）
& ... daemon status              # 守护进程状态
& ... daemon restart             # 重启（会话下次 exec 自动重连）
```

---

## 9. 完整示例

```powershell
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" list
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" open --host 192.0.2.10 --user pi --mode 2 --session pi
& "$env:USERPROFILE\.rsh\bin\rsh.cmd" exec --session pi "uname -a; uptime; df -h /"
```

会话显示 `connected: false` 也没关系：下一次 `exec` 会自动重连。
其他设备把 `--host/--user` 换成实际值即可。

---

## 10. 干完活怎么汇报

> 已连上：`<用户名>@<IP>`，会话 `<名字>`，模式 `<N>`。
> 验证：`uname -a` 返回 `<...>`。
> 接下来可直接执行：`rsh exec --session <名字> "..."`。

---

## 附：什么时候才需要重新安装

- 换了一台 Windows 电脑 → 把项目目录（或发布包）拷过去，让智能体按 `agent-guide.md` 装一次。
- 同一台电脑换了另一个 Windows 用户 → 该用户没有 `~/.rsh`，也需要装一次。
- 同一台电脑、同一个 Windows 用户 → **装一次就够，所有智能体共用**，不需要再装。
