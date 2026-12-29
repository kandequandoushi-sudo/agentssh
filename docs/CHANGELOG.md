# Changelog

本文件记录用户可见的变化。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Fixed

- **CI 测试兼容**：`test_gui_behavior` 在无显示环境（Linux CI 无 `DISPLAY`）自动跳过 GUI 用例，在未安装 Pillow 时跳过背景缓存合成用例，修复 GitHub Actions 四个矩阵作业全部失败。

### Changed

- **发布包仓库规范**：本地只在 `Releases\<当前版本>\` 保留最新版发布包 exe（`*.exe` 全部忽略、不 `git add`、不进版本库），本地不保留旧版 exe；历史版本发布包随以往提交保留在 GitHub 仓库历史中；`Releases\<版本>\SHA256SUMS.txt` 随仓库跟踪。

## [1.5.4] - 2026-12-29

隐藏分隔条把手，界面更干净。

### Changed

- **分隔条默认不可见**：左右面板与中间壁纸区之间的两个把手不再常驻显示，界面保持干净；鼠标移到原分隔位置时仍会变为左右双向箭头并显示一条极淡的细线提示，按住拖动可正常调整左右面板宽度。

## [1.5.3] - 2026-12-29

修复分隔条拖动失灵并消除保存/重绘卡顿。

### Fixed

- **左侧拖动后右侧拖不动**：分隔条按下时用 `grab_set` 捕获鼠标，松手必定结束拖动并复位 hover 状态；若 `<ButtonRelease-1>` 丢失，鼠标移动时检测按键状态自动收尾；命中热区扩大到 ±16px。
- **保存 `ui.json` 卡顿**：`ui.json` 改为不做 `icacls` 加固；`atomic_write` 只加固临时文件（`os.replace` 后保留权限），保存从约 180–300ms 降到约 5ms，松手收尾、切换设置页选项、换壁纸都不再卡。
- **窗口操作卡顿**：拖动/缩放帧隐藏原生 Entry/Text 子窗口、占位面板改普通矩形、圆角多边形平滑段数 24→8、拖动期间暂停 GC；移动窗口时 1–2px 尺寸抖动不再触发重排；缩放时直接缩放缓存底图；退出不再等待守护线程 5 秒（0.3 秒）。

## [1.5.2] - 2026-12-29

启动器拖动与界面响应性能优化。

### Changed

- **背景分层缓存**：壁纸缩放 + 暗角底图按窗口尺寸缓存；磨砂玻璃与阴影改为 1/4 降采样模糊后再放大，整帧高质量合成由约 100ms 降到约 10–15ms，结果按布局签名复用。
- **拖动/缩放轻量帧**：拖动分隔条和窗口时改用「静态壁纸底图 + Canvas 占位面板」快速帧，并按 15ms 合并鼠标事件；松手或停止约 220ms 后再补高质量磨砂。分隔条拖动约 20–24ms/帧（原来约 119ms/帧），2560×1600 大窗口同样流畅。
- **其他**：设置页切换先快后精；「智能体活动」日志只保留最近 600 行，长会话不卡；窗口缩放时字体仅在实际变化时重设。

## [1.5.1] - 2026-12-29

左右面板可独立拖动调整宽度。

### Added

- **可拖动分隔条**：左栏（已保存设备 / 智能体活动）与右栏（连接设置）靠壁纸区一侧各新增一条竖直手柄，悬停显示左右双向箭头，拖动即可单独调整左栏、右栏宽度，中间壁纸区自动适配；两栏比例保存在 `%USERPROFILE%\.rsh\ui.json`，下次打开沿用，窗口横向拉伸时按当前比例同步缩放。

## [1.5.0] - 2026-12-29

安全加固与长任务支持：高危命令改由用户亲自审批、审计日志脱敏、后台任务与托盘运行。

### Added

- **关闭窗口可挂到托盘后台运行**：首次点击右上角 × 时弹窗询问「挂到托盘后台运行」还是「直接退出」（可取消），选择后写入 `%USERPROFILE%\.rsh\ui.json` 并记住；「⚙ 设置」页新增「关闭窗口时」三选一（每次询问 / 挂到托盘 / 直接退出），可随时修改。挂到托盘后窗口隐藏，SSH 会话、守护进程与智能体调用保持运行；双击托盘图标恢复窗口，右键菜单可「显示窗口」或「断开并退出」。退出时若有命令正在执行，会二次确认并建议挂到托盘等待。托盘用 Windows 原生 `Shell_NotifyIcon` 实现，无新增依赖（见 `scripts/agent_ssh/tray.py`）。
- **启动器横向弹性布局**：窗口最小宽度从 1080 降到 900，去掉左右面板宽度上限；横向拉伸窗口时左侧设备/日志栏与右侧连接设置栏按比例同步变宽，中间保留壁纸展示区。
- **高危命令人工审批**：模式 2/3 命中高危模式时，由启动器弹窗（或控制台向导）向用户展示脱敏后的完整命令与原因，**用户点「允许执行本次」才执行**，拒绝或 180 秒超时即返回 `DANGEROUS_DENIED`；审批只对当前一条命令生效。CLI `--force` 已停用、MCP 移除 `force` 字段，守护进程不再接受客户端传入的 `force`，智能体无法自行放行。
- **后台长任务**：`rsh exec --background` / `ssh_exec(background=true)` 在独立 SSH channel 上执行命令并立即返回 `job_id`，不占用持久会话；新增 `rsh job list|status|log|wait|kill`（MCP `ssh_job` 对齐），输出支持分页读取，上限 4MB。需要 sudo 的命令不能后台执行。
- **审计 JSONL 导出**：启动器「智能体活动」面板新增「导出」按钮，可把结构化审计记录导出为 JSONL（含时间、操作、状态、耗时、脱敏摘要、会话）。

### Security

- **审计日志脱敏**：`scripts/agent_ssh/redact.py` 对 `daemon.log`、启动器窗口与审批弹窗中的 `Authorization: Bearer/Basic`、`--password/--token/--api-key`、敏感环境变量赋值、常见 token 前缀（GitHub/OpenAI/AWS/Slack/JWT）、URL 凭据与数据库 `-p` 密码统一打码为 `***`，不影响 `PATH=...` 等无关参数。
- **MCP 工具面收敛**：移除永远返回停用提示的 `ssh_open` / `ssh_unlock` 占位工具；`ssh_upload` 补齐与 CLI 一致的 `recursive` 参数。

### Changed

- **默认超时放宽**：exec 默认超时由 30 秒提高到 120 秒（CLI / MCP / daemon 一致），长任务推荐 `--background`。
- **仓库目录整理**：`说明.md`、`AGENT_GUIDE.md`、`AGENT_USAGE.md`、`CHANGELOG.md`、`SECURITY.md`、`THIRD_PARTY_NOTICES.md`、`README.txt`、`SOURCE.txt` 统一移入 `docs/`；离线 wheels 从 `dist/wheels/` 移到 `packaging/wheels/`；`启动rsh.cmd`、`install.ps1`、`uninstall.ps1` 移入 `setup/`；根目录遗留的 `rsh-setup-1.3.0.exe` 归档到 `Releases/1.3.0/` 并补齐 `SHA256SUMS.txt`。安装器、源码安装脚本和打包脚本的引用已同步更新，功能不变。

## [1.4.10] - 2026-12-26

设置页「给智能体的提示词」中的备用完整路径改为按实际安装位置动态生成。

### Changed

- **提示词不再写死默认路径**：`_rsh_command_hint()` 优先取当前 `rsh-gui.exe` 所在目录下的 `rsh.cmd` / `rsh.exe`（自定义安装目录安装后即为该目录），源码运行时取 `%USERPROFILE%\.rsh\bin\rsh.cmd`，都找不到才回退 `C:\Program Files\rsh\rsh.cmd`；设置页显示与「复制提示词」都使用实际路径。

## [1.4.9] - 2026-12-26

启动器窗口与任务栏图标换成全新的 rsh 品牌图标，不再显示 Python/Tk 默认羽毛。

### Changed

- **全新 rsh 图标**：重绘多尺寸 `rsh.ico`（青绿磨砂渐变圆角方块 + 白色 `>` + 金色 `_` 光标 + 右上角薄荷绿连接点），与启动器壁纸界面风格统一，覆盖 16–256px 全部常用尺寸；安装包、桌面/开始菜单快捷方式、`rsh.exe`、`rsh-gui.exe` 均使用该图标。
- **窗口图标真正生效**：启动器创建 Tk 窗口时显式加载 `agent_ssh/assets/rsh.ico`（随 PyInstaller 一起打包），修复标题栏和任务栏仍显示 Python/Tk 默认羽毛的问题。

## [1.4.8] - 2026-12-26

标题栏的三个入口合并为单一「设置」页，集中管理壁纸、使用说明与智能体提示词。

### Changed

- **单一「设置」入口**：主界面右上角原来的「更换壁纸」「恢复默认」和版本号合并为一个「⚙ 设置」按钮；版本号移入设置页右上角，按 `Esc` 或点「← 返回」回到主界面。
- **设置页 · 壁纸**：居中玻璃面板展示当前壁纸缩略图、当前是内置默认还是自定义壁纸，提供「更换壁纸…」「恢复默认」按钮与支持的格式/自动保存说明；更换后缩略图和主界面背景立即同步。
- **设置页 · 使用说明**：四步说明（选择设备、选择权限、保持窗口、断开连接），并附 1 只读 / 2 工作目录 / 3 受控 / 4 完全四种权限模式速查。
- **设置页 · 给智能体的提示词**：内置一段可直接发给智能体的提示词（`rsh list` 检查会话、`DAEMON_NOT_RUNNING` 时请用户拉起启动器、`rsh exec / put / get` 用法、权限与 `rsh unlock` 流程），点「复制提示词」一键写入剪贴板；设置页同样随窗口全屏等比缩放并居中显示，切换页面时输入框与日志自动隐藏/恢复。

## [1.4.7] - 2026-12-26

启动器在全屏/高分辨率窗口下按比例整体缩放，修复最大化后三栏比例失衡的问题。

### Changed

- **启动器响应式比例缩放**：布局改为基于 1220×850 虚拟画布，窗口放大或全屏时按 `min(宽/1220, 高/850)`（上限 1.55）同步放大面板、圆角、描边、图标、输入框与字体，左右面板与连接设置不再停在小尺寸、中间壁纸区域也不再被拉得过宽；在 2560×1600 最大化窗口下三栏比例协调、标题与控件清晰可读。
- **连接设置纵向自适应**：面板变高时，名称 / IP / 用户名 / 密码 / 权限模式 / 模式 2 目录各段间距与说明框高度自动展开，状态行与连接按钮仍贴合面板底部，不再在表单底部留下大片空白。
- **面板宽度与设备列表适配**：左侧设备区与右侧连接设置的最大宽度随虚拟画布放宽，设备列表高度上限提高，高分辨率下可一次显示更多已保存设备；壁纸仍按窗口铺满裁剪，磨砂玻璃圆角与阴影随缩放放大。

## [1.4.6] - 2026-12-26

启动器界面重做为壁纸 + 磨砂玻璃三栏布局，并支持用户自选壁纸。

### Changed

- **壁纸启动器界面**：窗口改为全幅壁纸 + 磨砂玻璃卡片三栏布局（设备列表、壁纸展示区、连接设置），重做标题栏、设备卡片、权限模式选择、自定义按钮/复选框、状态指示与日志面板；不再使用 ttk Treeview/默认灰白控件。
- **内置默认壁纸**：随安装包内置用户指定的默认壁纸（`scripts/agent_ssh/assets/wallpaper.jpg`），由 Pillow 负责缩放、裁剪与磨砂合成；PyInstaller 构建自动携带 `agent_ssh/assets` 资源与 Pillow。
- **用户可自行更换壁纸**：标题栏「更换壁纸」支持选择 JPG / PNG / WebP / BMP / GIF（自动处理 EXIF 旋转与透明背景），保存到 `%USERPROFILE%\.rsh\wallpapers\custom.jpg` 并在 `%USERPROFILE%\.rsh\ui.json` 记录设置，下次打开自动沿用；「恢复默认」一键回到内置壁纸并清理自定义设置。自定义壁纸丢失时自动回退默认壁纸。
- **保留原有连接行为**：设备选择/双击连接、新建/删除、密码加密保存与复用校验、权限模式 2 目录禁用、密码显示切换、审计日志与关窗停止守护进程均保持不变。

## [1.4.5] - 2026-12-26

安装/升级/卸载行为补强：升级时自动清理任意目录的旧版本，卸载时可选择是否保留用户数据。

### Changed

- **升级清理任意位置的旧版**：`PrepareToInstall` 通过 `uninstall-old.ps1` 扫描 HKLM/HKCU（含 WOW6432Node）中同一 AppId 的卸载项，静默运行旧版卸载器并清理残留卸载项；即使旧版装在自定义目录、或从旧版按当前用户安装迁移到 `C:\Program Files\rsh`，也不会留下第二套程序、重复的“应用和功能”条目或陈旧 PATH。
- **开始菜单入口可搜索且可清净卸载**：安装时创建 `rsh` 开始菜单组（“rsh 启动器”“卸载 rsh”），并清理旧版 `rsh 远程 SSH` 等残留分组；卸载时 `[UninstallDelete]` 删除开始菜单分组，避免卸载后仍能搜到残留入口。
- **卸载时询问是否保留用户数据**：交互式卸载（“应用和功能”/控制面板或开始菜单“卸载 rsh”）弹出“是/否/取消”：选“是”保留 `%USERPROFILE%\.rsh` 中已保存的设备 IP、用户名、加密密码、known_hosts 与日志；选“否”全部删除；选“取消”不卸载。静默卸载（含升级时自动卸载旧版）默认保留用户数据。
- **控制面板卸载项信息补全**：`UninstallDisplayName=rsh {版本}`、发布者/支持/更新地址与卸载图标指向 `rsh-gui.exe`。

## [1.4.4] - 2026-12-26

安装向导界面重做，并把默认安装目录改为 `C:\Program Files\rsh`。

### Changed

- **安装向导向 Proteus 蓝白风格靠拢**：新增简体中文语言文件 `packaging/inno/ChineseSimplified.isl`，欢迎页、许可协议、目标位置、附加任务、准备安装和完成页全部中文化；采用 Inno 浅色现代主题、蓝白波浪页脚、蓝色加粗标题、左侧 rsh 品牌插画与右上角图标。
- **默认安装位置改为 `C:\Program Files\rsh`**：`DefaultDirName={autopf}\rsh`、`PrivilegesRequired=admin`、`ArchitecturesInstallIn64BitMode=x64compatible`；安装与卸载时由 UAC 确认管理员权限，仍可在向导里自选其他目录。
- **旧版当前用户安装自动迁移**：从 1.4.3 及更早版本（`%LOCALAPPDATA%\Programs\rsh`）升级时，安装程序先静默卸载旧版并清理旧快捷方式、卸载项与 PATH，再安装到新目录，避免「应用和功能」出现重复条目。
- **统一品牌图标**：新增 `packaging/inno/rsh.ico`，用于安装包、`rsh.exe` 与 `rsh-gui.exe`；卸载项图标指向 `rsh-gui.exe`。

## [1.4.3] - 2026-12-23

修复双击 GUI 启动器时出现空白终端窗口的问题。

### Fixed

- **GUI 启动不再弹终端**：新增 windowed（GUI 子系统）入口 `rsh-gui.exe`，桌面/开始菜单快捷方式、「启动rsh.cmd」和 `rsh-gui.cmd` 改为启动它；双击打开图形启动器时不再先创建/闪出一个空白控制台。`rsh.exe` 保持控制台子系统，CLI、`rsh mcp` 和 `doctor` 不受影响。
- **`rsh.exe gui` 的隐藏逻辑**：以正确的 `HWND` 原型调用 `GetConsoleWindow`/`ShowWindow`，并在当前进程独占控制台时调用 `FreeConsole` 结束控制台会话（Windows 11 默认 Windows Terminal / ConPTY 下仅 `ShowWindow` 无法隐藏终端窗口）；从已有终端启动时仍不会关掉用户终端。
- 构建脚本 `build.ps1` 同时产出 `rsh.exe` 与 `rsh-gui.exe`，Inno 安装包同时安装两者并更新快捷方式与包装脚本。

## [1.4.2] - 2026-12-16

安全加固版本：修复审查发现的模式1/2 策略绕过、sudo 提示误判与密码喂入范围、GUI 不安全默认值，以及升级/卸载不停旧进程的问题。

### Security

- **模式1 收紧**：`hostnamectl` 仅允许查看类子命令（`status/show/info`）；`timedatectl` 仅允许查看类子命令；`date` 禁止 `-s/--set` 及任何时间操作数；`git reflog` 禁止 `expire/delete/drop`。
- **模式2 `cd` 加固**：只接受可选前导 `--` 加至多一个普通目录参数，拒绝 `-P/-L/-e/-` 等选项；`cd sub && ...` 后续命令按切换后的 cwd 判定。
- **模式2 解释器与外部程序拦截**：拒绝解释器从 stdin/heredoc/管道读程序（`python3 <<EOF`、`python3 -`、`bash -s`、`echo ... | python3`）；`awk/gawk/mawk/nawk` 必须用 `-f/--file`；`tar` 拒绝 `--use-compress-program`/`--to-command`/`--info-script`/`-I`/`-F`。
- **模式2 输出路径补全**：`curl`（含 `-D/-c/--output-dir/--trace` 等）、`wget`（含 `-P/-o/-a`）、`unzip -d<dir>`、`install -d/-t`、`gzip/gunzip/bzip2/xz/zstd`、`sort -o`、`sed` 的 `w/W` 写文件、`make -C`、`cmake -S/-B`、`cp -t`、`git -C<path>` 均按 `--root` 校验；`git -c/--config-env/--exec-path` 在模式2 禁止。
- **SFTP 上传防符号链接**：模式2 递归上传逐级 `lstat`，拒绝穿过已有符号链接目录或覆盖符号链接文件；`enter_root` 改用 `cd -P -- ... && pwd -P`，工作根是符号链接时不再整体误拒。
- **sudo 提示识别**：`SUDO_PROMPT` 改为只匹配真正结尾的提示（`[ \t]*\Z`），`Password:\r\n` 或 `Password:\n` 不再误判；提示需稳定约 0.15 秒才输入密码；模式4 每条命令最多喂一次密码，只回应带用户名的 sudo 提示，无用户名的 `Password:` 仅对 `su`/`passwd` 命令生效；第二条提示不再当密码错误处理。
- **会话与协议**：单请求超过 16MB 返回 `REQUEST_TOO_LARGE` 而不是无响应；MCP 无 `id` 的消息与所有 `notifications/*` 不再返回错误；`initialize` 只协商返回受支持的协议版本；`max_output` 上限 4MB。
- **GUI 默认值与密码复用**：默认模式改为 3（受控）；「记住设备」「保存密码」默认不勾选；修改 host/端口/用户名后不再复用旧设备已存密码；Windows DPAPI 加密失败时不再静默降级为 Base64 保存（直接不保存并警告）。
- **终端可见性**：`rsh.exe gui` 仅在当前进程独占控制台时隐藏它，从已有终端启动不会隐藏用户终端。
- **升级/卸载停旧进程**：安装向导在 `PrepareToInstall`（复制文件前）和卸载删文件前运行 `stop-old-daemon.ps1`；脚本只在进程可确认是 `rsh.exe` 或 python 运行的 `agent_ssh`/`rsh_app` 时才结束它；`rsh daemon stop` 和启动器替换旧实例前先优雅关闭，强杀前用带 token 的 ping 确认 pid 身份。

### Changed

- 版本统一到 1.4.2；`说明.md`、`AGENT_GUIDE.md`、`AGENT_USAGE.md`、`README.md`、`README.txt`、`SECURITY.md`、`packaging/README-build.md` 的安装路径、版本号、大小与权限说明（`icacls`/0600、签名参数 `-Sign`、模式4 行为）同步更新。
- 回归测试新增策略绕过、sudo 提示正则、MCP 通知、DPAPI 失败不降级等覆盖。

## [1.4.1] - 2026-12-07

许可证与发布版本：项目正式改为 GPL-3.0-or-later。

### Changed

- 新增 `LICENSE`（GNU GPL v3 官方全文），项目按 **GPL-3.0-or-later** 发布。
- 安装向导的协议页从旧的专有 `EULA.txt` 改为 `LICENSE`；用户仍须阅读并接受才能继续，但协议内容不再限制商用、分发或反向工程。
- 新增 `SOURCE.txt`，提供对应源码仓库与 `v1.4.1` 标签地址，满足 GPLv3 的源码提供要求。
- README、SECURITY、THIRD_PARTY_NOTICES、说明.md 的许可证说明同步为 GPLv3。
- 安装包文档目录改为携带 `LICENSE` 与 `SOURCE.txt`。

### Removed

- 删除与 GPL 冲突的专有 `EULA.txt`（1.4.0 及更早版本的 EULA 不再适用于 1.4.1）。

## [1.4.0] - 2026-12-07

安装体验版本：改用 Inno Setup 生成标准 Windows 安装向导。

### Added

- 新增 `EULA.txt`（最终用户许可协议）。

### Changed

- 安装包改用 **Inno Setup** 构建（`packaging/inno/rsh.iss` + `packaging/build-inno.ps1`）。
- 安装向导强制显示许可协议页，必须选择“我接受协议”才能继续。
- 安装向导允许用户自选安装目录，默认 `%LOCALAPPDATA%\Programs\rsh`。
- 安装/卸载自动维护用户 PATH；安装时把新目录放在 PATH 最前，避免被旧版 `%USERPROFILE%\.rsh\bin` 抢先。
- 注册标准的“应用和功能”卸载项，卸载时删除快捷方式、PATH 条目和程序文件；`%USERPROFILE%\.rsh` 中的设备、日志默认保留。
- 安装包内不再包含旧的自制 tkinter 安装器逻辑；运行时仍然完全离线，不下载任何依赖。

### Fixed

- 安装到自定义目录后，`rsh.cmd`、`rsh-gui.cmd`、`rsh_mcp.cmd` 会按实际安装路径生成，不再写死 `%USERPROFILE%\.rsh\bin`。

## [1.3.1] - 2026-12-07

安全与一致性修复版本。无新增功能，重点是堵住权限策略绕过、修掉会误导调用方的退出码和安装/升级问题。

### Security

- **模式 1 禁止 `put`**：此前只读模式仍可通过 SFTP 上传写任意文件（含 `~/.ssh/authorized_keys`），现在直接返回 `POLICY_DENIED`。
- **模式 1 禁止环境变量赋值**：`GIT_PAGER=... git log`、`PATH=...`、裸 `FOO=bar` 均被拒绝，避免借 `PAGER`/`GIT_*` 执行命令。
- **模式 1 git 子命令重写**：拒绝 `-c`/`--config-env`/`--exec-path`/`-p`/`--paginate`；`branch -D`、`tag v1` 等写操作被拦；`diff/show/log` 的 `--output`、`--ext-diff`、`--textconv` 等外部程序入口被拦；`config` 只允许读取，`remote` 只允许 `-v`。
- **模式 1 重定向判定修正**：`2>&1`、`>/dev/null` 恢复放行；`> file` 仍拒绝。
- **模式 2 解释器内联代码**：识别 `python3 -c'...'`、`python3 -c"..."`、`bash -lc`、`sh -ec`、`perl -we`、`ruby -e`、`node --eval=`、`php -r`、`pwsh -Command` 等组合/紧贴写法。
- **模式 2 包装器解包**：`command cd /etc`、`builtin cd /etc`、`command rm -rf /etc/x`、`builtin eval '...'` 均被拦；`command -v` 放行。
- **模式 2 git 写路径**：检查 `-C`/`--git-dir`/`--work-tree`/`--separate-git-dir`、`git config --global/--system`、`config -f`、`clone`/`init`/`archive -o`/`format-patch -o`/`bundle create`/`worktree add` 的目标路径。
- **模式 2 删除工作根/家目录**：`rm -rf ~`、`rm -rf .`、`rm -rf /home/u`、`rm -f *`、`shred -u ~` 在无 `--force` 时拒绝；`rm -f *.log`、`rm -rf build` 不受影响。
- **路径校验 fail-closed**：远端 `readlink -f` 不可用、命令失败、行数不匹配或返回非绝对路径时，模式 2 拒绝写入，不再静默跳过符号链接检查。
- **sudo 密码喂入条件收紧**：只有命令段以 `sudo`/`su`/`doas` 开头时才向模式 4 的提示写密码；`ssh host 'sudo ...'`、`bash -c "sudo ..."` 不会再拿到本机保存的密码。
- **危险命令补充**：`find ... -delete`、`shred`、`mkfifo`、`mknod` 纳入检查。

### Fixed

- **CLI 退出码**：`ok:false` 或远端非 0 退出码现在返回 1（此前恒为 0），脚本和智能体可以正确判断失败。
- **CLI 多参数 exec**：多个位置参数会用 `shlex.join` 重新引用，`rsh exec printf '%s\n' 'a b'` 不再丢空格/引号。
- **`rsh open` / `rsh mode`**：直接返回 `USER_LAUNCH_REQUIRED`，不再先连守护进程导致误报 `DAEMON_NOT_RUNNING`。
- **GUI 孤儿守护进程**：连接过程中关窗会立即停掉刚建立的守护进程，不再在后台遗留 SSH 连接。
- **日志轮转**：`daemon.log` 超过 2MB 自动轮转为 `daemon.log.1`（此前轮转函数从未被调用）。
- **安装器升级**：安装/卸载前先结束正在运行的 rsh 守护进程；文件被占用时提示“先关闭启动器和 MCP 客户端”，不再抛裸 `OSError`；卸载不存在的安装给出友好提示。
- **安装脚本**：Python 非 3.14 时明确提示会回退 PyPI；新增 `bin\rsh-gui.cmd` 入口。
- **`启动rsh.cmd`**：改为纯 ASCII 批处理，优先走 GUI 入口，未安装时先安装再重试。

### Changed

- 表单校验从 `gui.py` 抽到 `agent_ssh/form.py`，测试不再依赖 tkinter。
- `list`/`status` 改读内存快照，长命令执行期间状态查询不再被全局锁阻塞。
- 测试不再硬编码真实设备 IP、用户名和密码；真机测试改用 `RSH_TEST_HOST` / `RSH_TEST_USER` / `RSH_TEST_PASS` / `RSH_TEST_SANDBOX`。
- `tests/test_mcp.py` 重命名为 `tests/manual_mcp.py`，明确它是手动冒烟测试。
- 离线单测从 25 项增至 42 项，新增策略绕过、模式守卫、上传拦截、非阻塞状态等回归覆盖。

### Docs

- 新增 `README.md`、`SECURITY.md`、`THIRD_PARTY_NOTICES.md`、`tests/README.md`、`requirements.txt`、CI 工作流。
- `说明.md`、`AGENT_USAGE.md`、`AGENT_GUIDE.md`、`README.txt` 的版本号、测试计数、路径与安全边界说明同步到 1.3.1。

## [1.3.0] - 2026-12-07

- 初始导入：持久 SSH shell、四种权限模式、本地守护进程 + CLI + MCP + Tk 启动器、DPAPI 设备库、离线 wheels 安装器。
