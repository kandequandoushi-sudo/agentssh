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

1. 读取 `scripts\agent_ssh\__init__.py` 的版本号（语义化版本，如 `1.4.0`）；
2. 调用 `packaging\build.ps1 -ExeOnly`，用 PyInstaller 打出独立的 `packaging\build\pyi\rsh.exe`（含 GUI/CLI/MCP 与 paramiko）；
3. 校验 `rsh.exe --version` 与版本号一致；
4. 调用 Inno Setup 编译 `packaging\inno\rsh.iss`；
5. 把 `rsh-setup-<版本>.exe` 复制到 `Releases\<版本>\`，并生成 `SHA256SUMS.txt`。

安装包本体被 `*.exe` 规则排除，不进 Git；`SHA256SUMS.txt` 入库。

## 安装向导行为

- `LicenseFile=EULA.txt`：必须选择“我接受协议”才能继续；
- `DefaultDirName={localappdata}\Programs\rsh`，`DisableDirPage=no`：用户可自选安装目录；
- `PrivilegesRequired=lowest`：按当前用户安装，不弹 UAC；请选择当前用户有写权限的目录；
- 可选任务：桌面快捷方式、加入用户 PATH（`path-add.ps1` 会把新目录放到 PATH 最前）；
- 安装时调用 `stop-old-daemon.ps1` 停掉旧版守护进程；
- 卸载时调用 `path-remove.ps1` 删除 PATH 条目，并删除快捷方式、程序文件；`%USERPROFILE%\.rsh` 中的设备、日志、`known_hosts` **默认保留**；
- 安装包完全离线，不下载 Python 或任何依赖。

## 旧的自制安装器（备用）

`packaging\build.ps1` 仍可单独运行，生成旧的自制 tkinter 安装器（固定装到 `%USERPROFILE%\.rsh`，无协议页、无目录选择）。该路径只用于兼容/调试，正式发布请用 `build-inno.ps1`。

只改了 `packaging\installer.py` 时可以跳过重打 rsh.exe：

```powershell
pwsh -File .\packaging\build.ps1 -InstallerOnly
```

## 注意

- 构建用 Python **必须带完整 tkinter**（有 `tcl\` 目录）。默认用
  `C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe`；
  用精简运行时会丢失 GUI。
- `rsh.exe` 用 console 子系统：GUI 启动时自己隐藏控制台，`rsh mcp` 的 stdio 才能正常工作。
- 安装包未做代码签名，Windows SmartScreen 可能提示“未知发布者”。
- Inno Setup 6.7 官方安装包没有简体中文语言文件，向导按钮是英文；协议正文、任务说明是中文。
