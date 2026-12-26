# 打包说明（Windows 安装包）

正式发布用 **Inno Setup**，产物是标准 Windows 安装向导，支持许可协议页和自选安装目录。

## 一键构建（推荐）

前置：本机装好 Inno Setup 6。

```powershell
winget install JRSoftware.InnoSetup
```

然后在仓库根目录：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\packaging\build-inno.ps1
```

脚本会：

1. 读取 `scripts\agent_ssh\__init__.py` 的版本号（语义化版本，如 `1.4.10`）；
2. 调用 `packaging\build.ps1 -ExeOnly`，用 PyInstaller 打出独立的控制台版 `packaging\build\pyi\rsh.exe`（GUI/CLI/MCP）和窗口版 `rsh-gui.exe`（双击启动 GUI 不创建控制台），均含 paramiko 并带 `rsh.ico` 图标；
3. 校验 `rsh.exe --version` 与版本号一致；
4. 调用 Inno Setup 编译 `packaging\inno\rsh.iss`；
5. 把 `rsh-setup-<版本>.exe` 复制到 `Releases\<版本>\`，并生成 `SHA256SUMS.txt`。

安装包本体被 `*.exe` 规则排除，不进 Git；`SHA256SUMS.txt` 入库。

## 安装向导行为

- `LicenseFile=LICENSE`：必须选择“我接受协议”才能继续（GPL-3.0-or-later）；
- `DefaultDirName={autopf}\rsh`（64 位系统即 `C:\Program Files\rsh`），`DisableDirPage=no`：用户可自选安装目录；
- `PrivilegesRequired=admin` + `ArchitecturesInstallIn64BitMode=x64compatible`：按机器安装，安装与卸载会请求管理员权限（UAC）；
- 中文界面：`Languages` 使用仓库自带的 `ChineseSimplified.isl`；`WizardStyle=modern light windows11`，配合 `wizard-bg.png`（蓝白波浪页脚）、`rsh-side.png`（欢迎页插画）、`rsh-logo-small.png`（右上角图标）与 `rsh.ico`；
- 升级迁移：`PrepareToInstall` 先停旧进程，再由 `uninstall-old.ps1` 扫描 HKLM/HKCU（含 WOW6432Node）中同一 AppId 的旧版卸载项，静默运行旧版卸载器（不限于默认目录，也覆盖旧版当前用户安装到自定义目录的情况），清理旧卸载项/快捷方式/PATH，然后安装到新目录；
- 可选任务：桌面快捷方式、加入用户 PATH（`path-add.ps1` 会把新目录放到 PATH 最前）；
- 安装前（`PrepareToInstall`，复制文件之前）用临时解压出的 `stop-old-daemon.ps1` 停掉旧版守护进程/启动器（只结束经进程路径或命令行确认属于 rsh/python agent_ssh 的 pid，校验不通过不杀）；
- 开始菜单：安装时创建 `rsh` 分组下的「rsh 启动器」「卸载 rsh」快捷方式；卸载时删除分组并清理旧版 `rsh 远程 SSH` 残留；
- 卸载时（删除文件之前）同样先停旧进程，再调用 `path-remove.ps1` 删除 PATH 条目，并删除快捷方式、程序文件；交互式卸载会弹窗询问是否保留用户数据（已保存的设备 IP、用户名和加密密码）：选“是”保留 `%USERPROFILE%\.rsh`，选“否”删除，选“取消”不卸载；静默卸载（包括升级时自动卸载旧版本）默认保留；
- 安装包完全离线，不下载 Python 或任何依赖。

## 旧的自制安装器（备用）

`packaging\build.ps1` 仍可单独运行，生成旧的自制 tkinter 安装器（固定装到 `%USERPROFILE%\.rsh`，无协议页、无目录选择）。该路径只用于兼容/调试，正式发布请用 `build-inno.ps1`。

只改了 `packaging\installer.py` 时可以跳过重打 rsh.exe：

```powershell
pwsh -File .\packaging\build.ps1 -InstallerOnly
```

## 代码签名（可选）

需要 Windows SDK 的 `signtool.exe`，以及一张装进当前用户证书库的代码签名证书（USB Token / 云 HSM 均可）。

```powershell
$env:RSH_SIGN_THUMBPRINT = "证书指纹（去掉空格）"
pwsh -NoProfile -ExecutionPolicy Bypass -File .\packaging\build-inno.ps1 -Sign
```

`-Sign` 会先签 `packaging\build\pyi\rsh.exe`，再签最终安装包；每次都带 SHA256 时间戳（`http://timestamp.digicert.com`）。证书不在默认位置时，也可以直接调用 `packaging\sign.ps1 -Path <文件> -Thumbprint <指纹>`。没有配 `-Sign` 时构建流程完全不变。

注意：签名只证明“这个文件由证书持有人发布”，不等于 SmartScreen 立刻放行；新证书需要积累下载信誉。安装包内的卸载器默认不签名，如需签名要在 Inno 的 `[Setup]` 里额外配置 `SignTool` + `SignedUninstaller=yes`。

## 注意

- 构建用 Python **必须带完整 tkinter**（有 `tcl\` 目录）。默认用
  `C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe`；
  用精简运行时会丢失 GUI。
- `rsh.exe` 用 console 子系统：GUI 启动时只在当前进程独占该控制台（例如双击新窗口）时才隐藏它，从已有终端启动不会隐藏用户终端；`rsh mcp` 的 stdio 能正常工作。
- 安装包默认不签名，Windows SmartScreen 可能提示“未知发布者”；需要签名时用上面的 `-Sign`。
- Inno Setup 6.7 官方安装包没有简体中文语言文件，因此仓库自带 `packaging\inno\ChineseSimplified.isl`（与 `Default.isl` 建议保持一致；升级 Inno 大版本后若新增消息键需同步补充）。
