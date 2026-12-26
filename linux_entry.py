#!/usr/bin/env python3
"""
Linux 统一入口（同时支持桌面 GUI 与无头服务器 CLI）：
- 传入 login / refresh / serve / status / -h / --help 时，以 CLI 模式运行（不依赖 X11/Wayland）
- 传入 --smoke-test / --minimized 或无参数（有桌面 DISPLAY/WAYLAND_DISPLAY 时）启动 GUI
- 无参数且无桌面显示环境时，自动打印 CLI 用法提示
"""

import os
import sys

CLI_COMMANDS = {"login", "refresh", "serve", "status", "configure-clients", "restore-clients", "-h", "--help"}


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in CLI_COMMANDS:
        import cli

        return cli.main()

    if len(sys.argv) == 1 and sys.platform.startswith("linux"):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            import cli

            sys.argv.append("--help")
            return cli.main()

    import app

    app.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
