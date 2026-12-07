# 打包说明（单文件安装包）

产物：`Releases\<版本>\rsh-setup-<版本>.exe`（附 `SHA256SUMS.txt`），一个 exe 完成安装 / 升级 / 卸载，装完不需要 Python。

## 一键构建

```powershell
cd D:\path\to\agentssh-1.0.0
pwsh -NoProfile -ExecutionPolicy Bypass -File .\packaging\build.ps1
```

脚本会：

1. 在 `packaging\build\venv` 建构建环境，装 `pyinstaller` + `paramiko`
2. 用 PyInstaller 打 `bin\rsh.exe`（onefile、console；GUI/CLI/MCP 同一个 exe）
3. 组装 payload：`bin\rsh.exe` + `docs\*.md` + `version.txt` → `payload.zip`
4. 把 payload 内嵌进 Tk 安装器，产出 `packaging\dist\rsh-setup-<版本>.exe`
5. 按版本归档到 `Releases\<版本>\`：复制 exe 并生成 `SHA256SUMS.txt`（安装包本体被 `.gitignore` 排除，校验和入库）

只改了 `packaging\installer.py`（安装界面/逻辑）时可以跳过重打 rsh.exe：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\packaging\build.ps1 -InstallerOnly
```

## 注意

- 构建用 Python **必须带完整 tkinter**（有 `tcl\` 目录）。默认用
  `C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe`；
  用精简运行时会出现 `tkinter installation is broken. It will be excluded`，装出来的包没有界面。
- `rsh.exe` 用 console 子系统：GUI 启动时自己 `ShowWindow(hwnd, 0)` 隐藏控制台，
  这样 `rsh mcp` 的 stdio 才能正常工作。快捷方式用最小化窗口启动，不会闪黑框。
- 重新构建前先关掉正在运行的安装器，否则 `dist\rsh-setup-*.exe` 被占用会报 PermissionError。
- 安装器写快捷方式走 PowerShell `-EncodedCommand`（避免中文路径/引号在命令行被吞），
  桌面目录用 `SHGetFolderPathW(CSIDL_DESKTOPDIRECTORY)` 取真实位置（桌面可能被重定向到 D:）。

## 版本号

取自 `scripts\agent_ssh\__init__.py` 的 `__version__`，改版本号后重新构建即可。
