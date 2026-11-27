# Changelog

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [1.0.0] - 2026-11-18

首个公开版本。

### 新增

- 持久 SSH 会话：守护进程持有远端 pty，`cd` / `export` / 后台任务跨调用保留。
- 四种权限模式：只读白名单、工作目录 jail、sudo 人工解锁、完全放行。
- 自写 shell lexer/parser 的策略引擎，支持引号、管道、重定向与 heredoc。
- 密码保险库：Windows DPAPI 加密，非 Windows 退化为 0600 文件。
- CLI（`rsh`）与 MCP stdio 服务器（8 个工具）。
- Windows 一键安装脚本（独立 venv + 离线 wheels + 用户 PATH）与卸载脚本。
- 策略单元测试、MCP 冒烟测试、可配置的端到端测试。

### 已知问题

- 模式 2 只做路径级校验，无法阻止被调用脚本自身写到工作目录之外。
- 全屏交互程序（`vim`、`top`、`less`）会占住会话，只能靠超时中断。
