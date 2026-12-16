# tests

## 自动测试（无需真机，CI 会跑）

```powershell
py -m unittest discover -s tests -v
```

- `test_policy.py`：四种模式的命令策略、路径/重定向/包装器/内联代码边界。
- `test_devices.py`：设备簿加密、表单校验、审计事件。
- `test_mode_guards.py`：模式1 上传拦截、模式2 上传路径与 fail-closed、list 不被长命令阻塞。
- `test_hardening.py`：1.4.2 策略绕过回归、sudo 提示正则、MCP 通知/协议版本、DPAPI 失败不降级。

## 手动测试（需要一台真实 Linux 设备）

这两个脚本不会被执行 `discover` 自动运行。

```powershell
$env:RSH_TEST_HOST="192.168.1.50"
$env:RSH_TEST_USER="pi"
$env:RSH_TEST_PASS="******"
$env:RSH_TEST_SANDBOX="/home/pi/rsh_sandbox"
py tests\e2e_pi.py
py tests\manual_mcp.py
```

注意：`e2e_pi.py` 会临时移动远端 `/etc/sudoers.d` 里的 NOPASSWD 文件来验证
模式3 的 unlock 流程，并在 finally 中恢复；请只在一次性测试机上运行。
