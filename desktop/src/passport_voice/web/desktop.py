"""桌面窗口（pywebview）与系统托盘（pystray）启动封装。"""

from __future__ import annotations

import importlib.util
import threading
import webbrowser
from typing import Any

from ..app import PassportVoiceApp
from .capsule import FloatingCapsule


def _create_tray_icon(app: PassportVoiceApp, on_show: callable, on_quit: callable) -> Any | None:
    if importlib.util.find_spec("pystray") is None or importlib.util.find_spec("PIL") is None:
        return None
    try:
        import pystray
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(20, 125, 121, 255))
        draw.rounded_rectangle((24, 14, 40, 38), radius=8, fill=(255, 255, 255, 255))
        draw.arc((18, 22, 46, 46), start=0, end=180, fill=(255, 255, 255, 255), width=4)
        draw.line((32, 46, 32, 53), fill=(255, 255, 255, 255), width=4)
        draw.line((24, 53, 40, 53), fill=(255, 255, 255, 255), width=4)

        def _toggle_auto_paste(icon: Any, item: Any) -> None:
            del icon, item
            cur = app.config_store.get().auto_paste
            app.update_config({"auto_paste": not cur})

        menu = pystray.Menu(
            pystray.MenuItem("显示主窗口", lambda _icon, _item: on_show(), default=True),
            pystray.MenuItem(
                "自动上屏到光标",
                _toggle_auto_paste,
                checked=lambda _item: app.config_store.get().auto_paste,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda _icon, _item: on_quit()),
        )
        icon = pystray.Icon("passport-voice", img, "Passport Voice", menu)
        threading.Thread(target=icon.run, name="tray-icon", daemon=True).start()
        return icon
    except Exception:
        return None


def launch_desktop(app: PassportVoiceApp, url: str, *, force_browser: bool = False) -> None:
    """优先使用 pywebview 原生桌面窗口 + 不抢焦点悬浮字幕胶囊，否则自动在浏览器中打开。"""
    capsule = FloatingCapsule(app)
    capsule.start()

    has_webview = (not force_browser) and (importlib.util.find_spec("webview") is not None)
    if not has_webview:
        print(f"Passport Voice 已启动：{url}")
        print("（按 Ctrl+C 退出；安装 pywebview 后可启用原生桌面窗口）")
        try:
            webbrowser.open(url)
        except Exception:
            pass
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            return
        finally:
            capsule.stop()
        return

    import webview

    window = webview.create_window(
        title="Passport Voice — 本地 AI 麦克风",
        url=url,
        width=980,
        height=720,
        min_size=(760, 560),
    )

    tray_icon = None

    def _show_window() -> None:
        try:
            window.show()
            window.restore()
        except Exception:
            pass

    def _quit_app() -> None:
        nonlocal tray_icon
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:
                pass
            tray_icon = None
        try:
            window.destroy()
        except Exception:
            pass

    tray_icon = _create_tray_icon(app, _show_window, _quit_app)
    try:
        webview.start()
    finally:
        capsule.stop()
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:
                pass
