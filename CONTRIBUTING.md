# 贡献指南

## 环境

- Windows 10/11 + PowerShell 7（脚本兼容 5.1），或 Linux/macOS 做源码运行
- Python 3.9+
- 一台可以随便折腾的 Linux 测试机（跑端到端测试需要）

```powershell
git clone <repo-url> agentssh
cd agentssh
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt   # 或沿用 dist\wheels 离线安装
```

## 本地检查

```powershell
python -m unittest discover -s tests -p "test_policy.py"   # 必过
python src\rsh.py --help
python src\rsh.py doctor
```

涉及真实设备的改动请额外跑：

```powershell
$env:RSH_E2E_HOST="192.0.2.10"; $env:RSH_E2E_USER="pi"; $env:RSH_E2E_PASS="<password>"
python tests\e2e_remote.py
```

## 提 PR 时

1. 一个 PR 只做一件事；行为变化要同步改 `docs/`（尤其 `docs/architecture.md` 的错误码表）。
2. 新增策略规则必须配 `tests/test_policy.py` 用例，正例反例都要。
3. **不要提交真实主机、账号、密码、内网 IP、绝对路径**。示例统一用 RFC 5737 文档地址（`192.0.2.10`）和 `pi` 这类通用用户名。
4. 新依赖要说明理由；核心路径（CLI 与 MCP）尽量保持零第三方依赖，paramiko 只在守护进程侧。
5. 版本号改动请同时更新 `src/agent_ssh/__init__.py`、`pyproject.toml` 和 `CHANGELOG.md`。

## 安全相关

改策略引擎、保险库、守护进程鉴权的 PR，请说明威胁模型与绕过方式，并在描述里**不要**贴可直接复现的攻击步骤。

## 许可

本项目以 GPL-3.0-or-later 发布。提交 PR 即视为你同意该贡献在 GPL-3.0-or-later 下授权，且你有权这样做。涉及第三方代码或资源时，请在 PR 里注明来源与许可证。
