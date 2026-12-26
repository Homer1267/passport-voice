"""桌面端不抢焦点的实时语音悬浮字幕胶囊（Windows Win32 WS_EX_NOACTIVATE + tkinter）。"""

from __future__ import annotations

import ctypes
import importlib.util
import queue
import sys
import threading
import time
from typing import Any

from ..app import PassportVoiceApp


class FloatingCapsule:
    """独立 daemon 线程运行的底部悬浮实时转写胶囊，平时隐藏，说话时浮现且绝不抢占焦点。"""

    def __init__(self, app: PassportVoiceApp) -> None:
        self.app = app
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sub: queue.Queue[dict[str, Any]] | None = None

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if importlib.util.find_spec("tkinter") is None:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._sub = self.app.events.subscribe()
        self._thread = threading.Thread(target=self._run_loop, name="floating-capsule", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sub is not None:
            self.app.events.unsubscribe(self._sub)
            self._sub = None

    @staticmethod
    def _apply_no_activate_style(root: Any) -> int:
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_TOPMOST = 0x00000008
        WS_EX_NOACTIVATE = 0x08000000
        HWND_TOPMOST = -1
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020

        user32 = ctypes.windll.user32
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_bool

        child_hwnd = root.winfo_id()
        hwnd = user32.GetParent(child_hwnd) or child_hwnd
        cur = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        wanted = cur | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, wanted)
        user32.SetWindowPos(
            hwnd,
            ctypes.c_void_p(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        return int(hwnd)

    def _run_loop(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            return

        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        transparent_key = "#010203"
        root.configure(bg=transparent_key)
        try:
            root.attributes("-transparentcolor", transparent_key)
            root.attributes("-alpha", 0.94)
        except Exception:
            pass
        root.withdraw()

        height = 44
        min_width = 240
        max_width = 580
        canvas = tk.Canvas(
            root,
            width=min_width,
            height=height,
            bg=transparent_key,
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(fill="both", expand=True)

        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()

        def _round_rect(w: int, h: int, r: int, fill: str, outline: str) -> None:
            canvas.delete("all")
            pts = [
                r, 1, w - r, 1, w - 1, 1, w - 1, r,
                w - 1, h - r, w - 1, h - 1, w - r, h - 1,
                r, h - 1, 1, h - 1, 1, h - r,
                1, r, 1, 1,
            ]
            canvas.create_polygon(pts, smooth=True, fill=fill, outline=outline, width=1)

        def _place(w: int) -> None:
            x = max(16, int((screen_w - w) / 2))
            y = max(16, screen_h - 112)
            root.geometry(f"{w}x{height}+{x}+{y}")
            canvas.configure(width=w, height=height)

        def _render(dot_color: str, main_text: str, badge_text: str) -> None:
            trimmed = (main_text or "").replace("\n", " ").strip()
            if len(trimmed) > 30:
                trimmed = "…" + trimmed[-29:]
            badge = badge_text.strip()
            # 粗略按中文字符宽估算胶囊宽度，保证单行舒展不截断
            est = 44
            for ch in trimmed:
                est += 14 if ord(ch) > 127 else 8
            badge_w = 0
            if badge:
                for ch in badge:
                    badge_w += 11 if ord(ch) > 127 else 7
                badge_w += 22
                est += badge_w + 12
            width = max(min_width, min(max_width, est))
            _place(width)
            _round_rect(width, height, 21, "#111827", "#334155")
            canvas.create_oval(16, 17, 26, 27, fill=dot_color, outline="")
            canvas.create_text(
                36,
                height // 2,
                text=trimmed or "正在聆听…",
                anchor="w",
                fill="#F8FAFC",
                font=("Microsoft YaHei UI", 11),
            )
            if badge:
                bx2 = width - 12
                bx1 = bx2 - badge_w
                by1, by2 = 10, height - 10
                canvas.create_rectangle(bx1, by1, bx2, by2, fill="#1E293B", outline="#334155")
                canvas.create_text(
                    (bx1 + bx2) / 2,
                    height // 2,
                    text=badge,
                    fill="#94A3B8",
                    font=("Microsoft YaHei UI", 9),
                )

        hwnd = 0
        visible = False
        hide_at: float | None = None
        last_scene_label = "私人聊天"
        last_partial = ""
        is_recording = False
        is_processing = False

        def _show_no_activate() -> None:
            nonlocal visible, hwnd
            if not visible:
                root.deiconify()
                visible = True
            hwnd = self._apply_no_activate_style(root) or hwnd
            try:
                user32 = ctypes.windll.user32
                SWP_NOMOVE = 0x0002
                SWP_NOSIZE = 0x0001
                SWP_NOACTIVATE = 0x0010
                SWP_SHOWWINDOW = 0x0040
                HWND_TOPMOST = -1
                if hwnd:
                    user32.SetWindowPos(
                        hwnd,
                        ctypes.c_void_p(HWND_TOPMOST),
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                    )
            except Exception:
                pass

        def _hide() -> None:
            nonlocal visible, hide_at
            hide_at = None
            if visible:
                root.withdraw()
                visible = False

        def _tick() -> None:
            nonlocal hide_at, last_scene_label, last_partial, is_recording, is_processing
            if self._stop_event.is_set():
                try:
                    root.destroy()
                except Exception:
                    pass
                return

            sub = self._sub
            if sub is not None:
                while True:
                    try:
                        event = sub.get_nowait()
                    except queue.Empty:
                        break
                    etype = event.get("type")
                    data = event.get("data") or {}
                    if etype == "partial":
                        active = bool(data.get("active"))
                        text = str(data.get("text") or "")
                        if data.get("sceneLabel"):
                            last_scene_label = str(data["sceneLabel"])
                        if active:
                            hide_at = None
                            last_partial = text
                            _render("#F97316", text or "正在聆听…", last_scene_label)
                            _show_no_activate()
                        elif not is_processing and hide_at is None:
                            _hide()
                    elif etype == "state":
                        is_recording = bool(data.get("isRecording"))
                        is_processing = bool(data.get("isProcessing"))
                        if data.get("activeSceneLabel"):
                            last_scene_label = str(data["activeSceneLabel"])
                        if is_recording:
                            hide_at = None
                            _render("#F97316", last_partial or "正在聆听…", last_scene_label)
                            _show_no_activate()
                        elif is_processing:
                            hide_at = None
                            _render("#14B8A6", last_partial or "正在整理标点…", last_scene_label)
                            _show_no_activate()
                    elif etype == "capsule_done":
                        pasted = bool(data.get("pasted"))
                        label = str(data.get("sceneLabel") or last_scene_label)
                        last_partial = ""
                        msg = f"✓ 已输入" if pasted else "已识别（未自动上屏）"
                        _render("#10B981" if pasted else "#F59E0B", msg, label)
                        _show_no_activate()
                        hide_at = time.monotonic() + 1.35

            if hide_at is not None and time.monotonic() >= hide_at:
                _hide()

            root.after(45, _tick)

        root.after(45, _tick)
        try:
            root.mainloop()
        except Exception:
            pass
