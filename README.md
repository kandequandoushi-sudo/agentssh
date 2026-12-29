# rsh / agentssh

> 让 AI 智能体安全地操作你的远程 Linux 机器：**持久 shell、四种权限模式、全程人工可见**。

仓库：<https://github.com/kandequandoushi-sudo/agentssh>

`rsh` 是一个 Windows 端的 SSH 桥。用户在图形启动器里亲手输入设备与密码、选定权限模式后，智能体才能通过本地守护进程执行命令、上传下载文件。密码默认只存在启动器内存里；每条命令都会实时打印在启动器窗口并写入审计日志。

当前版本：**1.5.4**（见 [`CHANGELOG.md`](docs/CHANGELOG.md)）

图形启动器采用壁纸 + 磨砂玻璃三栏界面，内置默认壁纸；标题栏「更换壁纸」可换成本机任意 JPG / PNG / WebP / BMP / GIF 图片，设置保存在 `%USERPROFILE%\.rsh\ui.json`，「恢复默认」一键切回内置壁纸（自定义壁纸存放在 `%USERPROFILE%\.rsh\wallpapers\`）。

---

## 它解决什么问题

普通 SSH 工具是给人用的：一次一条命令、交互式输密码、没有权限边界。智能体需要的是：

- **持久会话**：`cd`、环境变量、后台进程在多次调用之间保持；
- **可审计**：用户能实时看到智能体到底执行了什么；
- **可限权**：只读、限定目录、sudo 人工解锁、完全放开，四档可选；
- **不托管密码**：密码不落盘，或只存 DPAPI 加密后的密文。

`rsh` 把这四件事做成了一个本地守护进程 + CLI + MCP 服务器 + Tk 启动器。

## 四种权限模式

| 模式 | 能力 | 典型场景 |
|---|---|---|
| 1 只读 | 只允许白名单查看命令；禁止写文件、`put` 上传、环境变量赋值、`sudo`、命令替换 | 先看，不改 |
| 2 工作目录 | 写操作必须落在 `--root` 内；`readlink -f` 与上传 `lstat` 防符号链接逃逸；`cd` 只接受普通目录并跟踪切换；禁止 `sudo`/`apt`/`ssh`/解释器内联代码与 stdin 脚本；高危删除须用户在启动器弹窗批准 | 只改一个项目目录 |
| 3 受控 | 什么都能干，但 sudo 需用户在自己终端 `rsh unlock --ask-pass` 手动输密码；高危命令须用户在启动器弹窗批准 | 日常运维 |
| 4 完全 | 什么都能干；仅当命令包含 sudo 段时自动喂密码，每条命令最多一次 | 一次性测试机 |

模式 2 的 `--root` 默认是远端 HOME。**HOME 里有 `~/.ssh`、`~/.bashrc`**，想真正“只改项目”，请把工作目录填成项目子目录。

## 快速开始

### 方式一：图形安装包（推荐）

`Releases\<版本>\rsh-setup-<版本>.exe` 是标准的 Inno Setup 安装向导：

1. 阅读并**必须接受** [`LICENSE`](LICENSE)（GPL-3.0-or-later）才能继续；
2. 选择安装目录，默认 `C:\Program Files\rsh`（需要管理员权限，安装/卸载时会弹出 UAC 确认），也可以装到其他有写权限的目录；
3. 可选“创建桌面快捷方式”“加入用户 PATH”（建议保留）；
4. 安装程序完全离线，不下载 Python 或任何依赖。

升级时会自动静默卸载所有已注册的旧版 rsh（包括 1.4.3 及更早版本装在 `%LOCALAPPDATA%\Programs\rsh` 的当前用户安装，以及装在其他自定义目录的旧版），清理旧的卸载项、快捷方式和 PATH，再安装到新目录，避免留下重复条目。

程序装到所选目录，运行时数据仍然放在 `%USERPROFILE%\.rsh`（设备、日志、`known_hosts`）。升级时保留这些数据。交互式卸载时会询问是否保留用户数据（已保存的设备 IP、用户名和加密密码）：选“是”保留，选“否”删除，选“取消”暂不卸载；静默卸载默认保留。

仓库不包含 `rsh-setup-*.exe`（已被 `.gitignore` 排除）。需要时自行构建：

```powershell
pwsh -File packaging\build-inno.ps1
# 输出：Releases\<版本>\rsh-setup-<版本>.exe + SHA256SUMS.txt
```

构建需要本机安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php)（`winget install JRSoftware.InnoSetup`）。

### 方式二：源码安装（开发/无安装包时）

```powershell
cd D:\path\to\agentssh-1.0.0
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup\install.ps1
```

也可以直接双击 `setup\启动rsh.cmd`（未安装时会自动调用 `setup\install.ps1`）。要求 Windows + Python 3.9+。`packaging\wheels` 里的离线依赖只适配 **CPython 3.14**，其他版本安装时会回退到 PyPI（需要联网）。源码安装固定装到 `%USERPROFILE%\.rsh`。

### 使用

1. 双击桌面「rsh 启动器」（或安装目录下的 `rsh-gui.cmd`）；
2. 选择已保存设备，或输入 IP / 用户名 / 密码，选权限模式，点「连接」；
3. 保持启动器运行（可挂到系统托盘后台），让智能体读 [`AGENT_USAGE.md`](docs/AGENT_USAGE.md) 后直接用 `rsh exec`。

启动器窗口支持横向自由拉伸，左侧设备/日志栏与右侧连接设置栏会随窗口宽度同步变宽；两栏与中间壁纸区之间各有一条可左右拖动的分隔条，可单独调整左栏、右栏宽度，设置保存在 `%USERPROFILE%\.rsh\ui.json`。首次点击右上角 × 时会询问「挂到托盘后台运行」（SSH 会话与守护进程继续，双击托盘图标恢复）还是「直接退出」，选择会记住并可在「⚙ 设置 → 关闭窗口时」随时修改。

```powershell
rsh list
rsh exec "ls -la" --session pi
rsh exec --background "apt-get update && apt-get upgrade -y"   # 返回 job_id
rsh job status job-1
rsh job log job-1 --offset 0
rsh job wait job-1 --timeout 300
rsh put .\deploy.sh /home/pi/deploy.sh
rsh get /home/pi/app.log .\app.log
rsh doctor --human
```

## 架构

```
智能体 / MCP 客户端
        │  JSON-RPC（127.0.0.1 随机端口 + token）
        ▼
   rsh daemon（单会话、纯内存）── paramiko ──► 远程 Linux
        ▲
        │ 用户亲手启动、实时审计
   启动器（Tk GUI / 控制台向导）
```

- CLI 和 MCP 服务器只依赖标准库；只有守护进程需要 `paramiko`。
- 守护进程拒绝 `open`/`set_mode`，会话只能由用户在启动器里创建。
- 状态文件写入时限制为仅当前用户可读写（Windows 用 `icacls`，POSIX 为 0600）；会话密码只存在内存，不写 `sessions.json`。

## 目录结构

见 [`说明.md` 第八节](docs/说明.md#八文件清单)。文档统一放在 `docs/`，核心代码在 `scripts/agent_ssh/`。

## 测试

```powershell
pwsh -File scripts\run_tests.ps1
```

离线单测覆盖策略、设备库、模式守卫、安全加固回归、审计脱敏、人工审批、后台任务与启动器行为，共 75 项；真机端到端测试见 [`tests/README.md`](tests/README.md)。CI 在 Windows/Linux × Python 3.12/3.14 上运行同一套测试。

## 安全

请先读 [`SECURITY.md`](docs/SECURITY.md)。一句话版本：

- 模式 1/2 是**策略层**防护，不是内核级沙箱；不可信代码请用容器/虚拟机。
- 智能体始终看不到 SSH/sudo 密码明文（模式 4 的 sudo 密码仅存在于守护进程内存，且只对包含 sudo 段的命令生效，每条命令最多输入一次）。
- 启动器窗口是审计面：智能体的每条命令都会显示并落盘，敏感片段自动脱敏，可导出 JSONL；
- 模式 2/3 的高危命令必须由用户在启动器弹窗批准，`--force` 已停用，智能体不能自行放行。

发现漏洞请私下联系维护者，不要直接开公开 issue。

## 版本管理

- 语义化版本：`MAJOR.MINOR.PATCH`，版本号唯一来源是 `scripts/agent_ssh/__init__.py`；
- 每个版本对应一个 annotated tag（如 `v1.5.4`）和 `docs/CHANGELOG.md` 条目；
- **发布包规范**：本地只保留**最新版**发布包 exe 在 `Releases\<当前版本>\` 文件夹内（`*.exe` 已被 `.gitignore` 忽略，**不 `git add`、不进版本库**）；历史版本发布包随以往提交保留在 GitHub 仓库历史中，本地不保留旧版 exe；各版本 `Releases\<版本>\SHA256SUMS.txt` 随仓库跟踪；
- 中间构建产物（`packaging/build/`、`packaging/dist/`、`packaging/dist-inno/`）不进 Git。

## 许可证

本项目按 **GNU General Public License v3.0 or later（GPL-3.0-or-later）** 发布，完整条款见 [`LICENSE`](LICENSE)。

- 你可以自由使用、修改、分发，包括商用；
- 分发修改版或二进制时，必须同样以 GPLv3 提供源码并保留版权声明；
- 安装包内附 [`SOURCE.txt`](docs/SOURCE.txt)，指向对应源码仓库与版本标签；
- 第三方组件仍遵循各自许可证，见 [`THIRD_PARTY_NOTICES.md`](docs/THIRD_PARTY_NOTICES.md)。

Copyright (c) 2026 agentssh contributors.
