本机已经装好 rsh 了 —— 给新智能体只发同目录下的 AGENT_USAGE.md，不要重装。

★ 使用方式（v1.4.10）：每一次都要用户亲自拉起。
  1) 双击桌面「rsh 启动器」（或安装目录下的 启动rsh.cmd / rsh-gui.cmd）。
     打开的是图形窗口：左边是已保存设备，右边填 IP / 用户名 / 密码，下面选权限模式（默认 3 受控）。
     - 双击左边某台设备 = 直接连（密码已加密保存时不用再输）。
     - 第一次用：填 IP、登录用户名、密码，点「连接」；需要下次复用再勾“记住这台设备”，并自行决定是否勾“保存密码”。
  2) 保持窗口打开，智能体就能用 rsh exec 执行命令、拿结果。
     窗口底部「智能体活动」会实时打印智能体的每一条命令（时间/退出码/耗时/命令原文），
     同样的记录也写进 %USERPROFILE%\.rsh\daemon.log。
  3) 点「断开并停止」临时断开；关闭窗口 = 立即断开 SSH 并停止服务。
     没勾“保存密码”时，密码只在窗口内存里，不写盘。
     勾了保存，则只把 DPAPI 加密的密文写进 devices.json（换 Windows 账号解不开）。
  想用回控制台向导：rsh start --console（或 bin\rsh-start.cmd）。
  查看/删除记住的设备：rsh devices  /  rsh devices --delete 1  /  rsh devices --forget-all

- 已在用的电脑：把 AGENT_USAGE.md 发给智能体，对它说：
  “rsh 已装好，先读 AGENT_USAGE.md，按里面的命令直接用，不要重新安装。”

- 全新电脑（第一次）：安装包不在 Git 仓库里（约 19MB，`.gitignore` 已排除）。
  先运行 `packaging\build-inno.ps1`，产物在 `Releases\1.4.10\rsh-setup-1.4.10.exe`，再双击安装。
  向导会要求同意 GPLv3 许可证，并允许自选安装目录（默认 `C:\Program Files\rsh`，安装/卸载时需要管理员权限）；装完是所选目录下的 rsh.exe + 开始菜单/桌面快捷方式 + PATH，并在“应用和功能”里注册卸载项。
  也可以直接用源码安装：在仓库根目录运行 `powershell -NoProfile -ExecutionPolicy Bypass -File setup\install.ps1`（或双击 `setup\启动rsh.cmd`）。
  卸载用“应用和功能”里的 rsh 或开始菜单的「卸载 rsh」；交互式卸载会询问是否保留用户数据（设备 IP、用户名和加密密码），静默卸载默认保留。
  重新打包：pwsh -File packaging\build-inno.ps1（需要 Inno Setup 6）。

- 同一台电脑、同一个 Windows 用户：装一次就够，所有智能体共用。
  换电脑或换 Windows 用户才需要再装。

卸载/还原（如果装过）：
  安装包版：设置 → 应用 → rsh → 卸载（或开始菜单「卸载 rsh」）。
  源码安装版：在仓库根目录运行 powershell -NoProfile -ExecutionPolicy Bypass -File setup\uninstall.ps1
