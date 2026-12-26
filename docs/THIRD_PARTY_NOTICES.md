# 第三方组件与许可证

本项目按 **GPL-3.0-or-later** 发布（见 `LICENSE`）。以下列出随源码、离线 wheels 或安装包一起分发的第三方组件及其许可证；它们均与 GPLv3 兼容。分发安装包前请保留各组件许可证文本，并履行相应义务。

## 运行时依赖

| 组件 | 版本（`packaging/wheels`） | 许可证 | 用途 |
|---|---|---|---|
| [paramiko](https://github.com/paramiko/paramiko) | 5.1.0 | **LGPL-2.1-or-later** | SSH 客户端 |
| [cryptography](https://github.com/pyca/cryptography) | 49.0.0 | Apache-2.0 或 BSD-3-Clause | 加密原语 |
| [bcrypt](https://github.com/pyca/bcrypt) | 5.0.0 | Apache-2.0 | 密码哈希 |
| [PyNaCl](https://github.com/pyca/pynacl) | 1.6.2 | Apache-2.0 | libsodium 绑定 |
| [cffi](https://github.com/python-cffi/cffi) | 2.1.0 | MIT | C 扩展绑定 |
| [pycparser](https://github.com/eliben/pycparser) | 3.0 | BSD-3-Clause | C 解析器 |
| [invoke](https://github.com/pyinvoke/invoke) | 3.0.3 | BSD-2-Clause | 任务执行（paramiko 的可选依赖） |
| [Pillow](https://python-pillow.org/) | 13.0（构建时安装） | HPND | 启动器壁纸加载、裁剪与磨砂背景合成（随安装包内嵌） |

离线 wheels 只适配 **CPython 3.14 / Windows x64**；其他 Python 版本安装时会回退 PyPI 获取对应轮子。

## Python 运行时与标准库

| 组件 | 许可证 | 说明 |
|---|---|---|
| Python | PSF-2.0 | 安装包内嵌 CPython 时需附带 PSF 许可证 |
| Tcl/Tk（tkinter） | BSD 风格（Tcl/Tk License） | Windows 官方 Python 自带；GUI 启动器依赖 |

## 构建工具（不随运行时逻辑分发）

| 组件 | 许可证 | 说明 |
|---|---|---|
| [PyInstaller](https://pyinstaller.org/) | GPL-2.0-or-later，附 bootloader 例外 | 用于生成 `rsh-setup-*.exe`；其例外允许分发打包后的商业程序 |
| [Inno Setup](https://jrsoftware.org/isinfo.php) | Inno Setup License（免费，允许商用分发安装包） | 生成标准 Windows 安装向导 |

## 分发注意事项

1. **paramiko 是 LGPL-2.1-or-later**。以安装包形式分发时，建议：
   - 随包提供 paramiko 的许可证文本与获取源码的说明；
   - 保留用户替换/重新链接 LGPL 组件的能力（例如同时提供源码安装方式，本仓库已提供 `setup/install.ps1` 与源码）。
2. Apache-2.0 组件需保留 `NOTICE`（如有）与许可证文本。
3. MIT / BSD 组件需保留版权声明与许可证文本。
4. 本项目使用 GPL-3.0-or-later；上表中的 LGPL-2.1、Apache-2.0、MIT、BSD 均与 GPLv3 兼容。分发二进制时仍需履行各组件自身的许可证义务。
5. 本文件不是法律意见；商用或大规模分发前请做一次合规复核。

## 许可证文本位置

构建安装包时，建议把 `packaging/wheels` 中各 wheel 内的 `LICENSE*` / `METADATA` 一并收进 `packaging/build/payload/licenses/`。当前 `packaging/build.ps1` 尚未自动收集，发布前请手动补齐。
