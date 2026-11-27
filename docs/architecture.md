# 实现说明

给维护者看的内部资料：进程结构、协议、状态文件、策略实现与错误码。第一次使用请先看 [README](../README.md)。

---

## 1. 进程与数据流

```
智能体 / 用户
   │  rsh exec --session pi "uname -a"
   ▼
rsh.py → agent_ssh/cli.py
   │  ① 读状态文件，发现守护进程没起或版本不一致 → 拉起
   │  ② 连 127.0.0.1:<port>，带 token，发一行 JSON
   ▼
rshd（agent_ssh/daemon.py，后台常驻，detached）
   │  ③ Policy.check() 判定模式与路径
   │  ④ 转发到对应 session 的 SshSession
   ▼
SshSession（agent_ssh/ssh_session.py）
   │  paramiko invoke_shell() 得到的持久 pty
   ▼
远端 bash
```

- 守护进程**只为命令行/MCP 服务**，不对外网暴露：监听 `127.0.0.1:0`（随机端口），token 随机生成并写入 `daemon.json`（0600）。
- 一次 `exec` 一条 TCP 连接、一次请求、一次响应，然后关闭。状态全在守护进程内存里。
- 守护进程被重启后，会话 spec（host/user/mode/root）从 `sessions.json` 恢复；下一次 `exec` 用保险库里的密码自动重连，`cwd` 回到 root。

---

## 2. 状态文件

全部在 `%USERPROFILE%\.rsh`（可用环境变量 `RSH_HOME` 覆盖）：

| 文件 | 内容 | 权限 |
|---|---|---|
| `app/` | 安装时的程序副本（`rsh.py`、`agent_ssh/`） | 用户可写 |
| `venv/` | 独立虚拟环境（只有 paramiko） | 用户可写 |
| `bin/rsh.cmd`、`bin/rsh_mcp.cmd` | 启动器 | 用户可写 |
| `daemon.json` | 守护进程 pid、端口、token、版本 | 0600 |
| `sessions.json` | 会话 spec（不含密码） | 0600 |
| `vault.json` | 密码条目（dpapi 密文 / 0600 明文退化） | 0600 |
| `known_hosts` | 首次连接时记录的主机密钥 | 0600 |
| `daemon.log` | 守护进程日志 | 0600 |

---

## 3. 命令协议（marker 机制）

远端 shell 里 `PS1` 被清空，所以不能用提示符判断命令结束。每条命令都包成这样：

```sh
{ <用户命令>
}; printf '\n<marker>:%s:%s:<token>\n' "$?" "$PWD"
```

- `<marker>` 是每次命令随机生成的字符串，输出里第一次出现该 marker 即为结束；
- `$?` 与 `$PWD` 一起回传，所以 JSON 里的 `exit_code` / `cwd` 是远端真实值；
- 启动时执行 `stty -echo -echoctl -onlcr`、`PS1=''`、`LC_ALL=C.UTF-8`，让 sudo 提示固定为英文便于正则识别，同时避免回显把密码打进输出。
- **超时或 sudo 提示无法处理时**：发两次 `Ctrl-C` 中断，再发一条独立的 sync marker 重新对齐——因为 `Ctrl-C` 会把原来的 marker 一起打断。
- 输出按 `--max-output`（默认 256 KB）截断，保留头尾、中间标注省略字节数。

---

## 4. 策略引擎（policy.py）

自写的 shell lexer/parser，没有第三方依赖：

- 处理引号、转义、`; && || | &`、重定向、heredoc（heredoc 正文跳过，不参与策略判断，避免把脚本文本当命令解析）；
- 提取每段的命令名 + 参数 + 重定向目标 + 提交的写路径；
- **模式 1**：命令白名单 + 参数级拦截（`find -delete`、`sort -o`、`systemctl restart`、`journalctl --vacuum*` 等）；
- **模式 2**：收集所有写路径，逐个校验是否落在 `root` 内；`cd` 也按目录做越界检查；含 `$变量` 的路径直接拒绝；对已存在的符号链接再用远端 `readlink -m` 解析后二次校验；
- **模式 3/4**：放行，但标记 `needs_sudo`；高危命令（`rm -rf /`、`mkfs*`、`dd` 写盘等）要求 `--force`；
- 所有模式都拦截 `exit` / `logout`（会杀掉会话 shell）。

---

## 5. 密码保险库（vault.py）

- Windows：`CryptProtectData`（DPAPI，当前用户作用域），条目 `{"scheme": "dpapi", "data": <base64>}`；
- 其它平台：退化成本机 0600 文件，条目 `{"scheme": "file0600", "data": <base64>}`；
- 守护进程需要密码自动重连，所以运行期密码会在进程内存里；但没有命令把它交给智能体读取。
- 模式 4 的 sudo 密码同样只保存在守护进程内存。

---

## 6. MCP 服务器（mcp.py）

手写 JSON-RPC 2.0 over stdio，无第三方依赖，支持 `initialize`、`tools/list`、`tools/call`：

| 工具 | 作用 |
|---|---|
| `ssh_open` | 建立/复用会话 |
| `ssh_exec` | 执行命令 |
| `ssh_list` | 列出会话 |
| `ssh_close` | 关闭会话 |
| `ssh_unlock` | 返回“请用户手动 unlock”的提示（不代输密码） |
| `ssh_upload` / `ssh_download` | SFTP 传文件 |
| `ssh_status` | 守护进程状态 |

策略错误以 `isError: true` + 文本返回，客户端能看到 `POLICY_DENIED` 等原因。

---

## 7. 错误码

| code | 含义 | 调用方该做什么 |
|---|---|---|
| `POLICY_DENIED` | 当前模式不允许 | 读 message/hint；要更高权限请用户切模式 |
| `SUDO_PASSWORD_REQUIRED` | 模式 3 需要用户 unlock | 请用户在自己的终端跑 `rsh unlock --session X` |
| `SUDO_AUTH_FAILED` | 保存的 sudo 密码错 | 让用户 `rsh vault set ... --ask-pass` |
| `PASSWORD_REQUIRED` | 本机没有该设备密码 | 让用户 `rsh vault set ... --ask-pass` |
| `AUTH_FAILED` | SSH 用户名/密码/密钥不对 | 核对凭据，不要反复试错 |
| `TIMEOUT` / `timed_out: true` | 命令超时被中断 | 会话仍可用，加 `--timeout` |
| `SESSION_NOT_FOUND` | 会话没建 | 先 `rsh open` |
| `SESSION_DEAD` | 远端 shell 被命令杀掉 | 下次调用自动重连（cwd 回 root） |
| `SESSION_AMBIGUOUS` | 有多个会话但没指定 | 加 `--session` |
| `HOST_KEY_MISMATCH` | 主机密钥变了 | 确认后删 `known_hosts` 对应条目 |
| `UNSUPPORTED_SHELL` | 远端默认 shell 不是 POSIX 系 | 让用户改默认 shell |
| `DANGEROUS_COMMAND` | 模式 2/3 命中高危命令 | 确认后加 `--force` |
| `DAEMON_START_FAILED` | 守护进程起不来 | 看 `daemon.log`，多半是 paramiko 没装好 |

---

## 8. 升级与兼容

- `daemon.json` 里带版本号；CLI 发现版本不一致时重启守护进程，会话自动重连。
- 重装时 `install.ps1` 会先停掉正在跑的守护进程（Windows 会锁住 app 目录）；停不掉就覆盖不了文件。
