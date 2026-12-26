"""Passport Voice 命令行入口。"""

from __future__ import annotations

import argparse
import threading

from .app import PassportVoiceApp
from .web.desktop import launch_desktop
from .web.server import LocalServer


def main() -> None:
    parser = argparse.ArgumentParser(description="Passport Voice — 无账号、纯本地 AI 麦克风软件")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（传 0.0.0.0 可开启局域网跨端访问）")
    parser.add_argument("--port", type=int, default=0, help="本地界面服务端口（0 表示读取配置）")
    parser.add_argument("--browser", action="store_true", help="强制在系统浏览器中打开界面")
    parser.add_argument("--headless", action="store_true", help="仅启动本地服务，不打开窗口或浏览器")
    parser.add_argument("--simulate", action="store_true", help="以模拟 AI Passport 设备模式启动")
    args = parser.parse_args()

    app = PassportVoiceApp(use_simulator=args.simulate)
    port = args.port or app.config_store.get().server_port
    server = LocalServer(app, port=port, host=args.host)

    app.start()
    url = server.start()
    try:
        if args.headless:
            print(f"Passport Voice 无头服务已启动：{url}")
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass
        else:
            launch_desktop(app, url, force_browser=args.browser)
    finally:
        server.stop()
        app.stop()


if __name__ == "__main__":
    main()
