"""桌面端 HiDPI 抗锯齿、可自由拖拽且不抢焦点的悬浮实时字幕胶囊（Win32 UpdateLayeredWindow + Pillow）。"""

from __future__ import annotations

import ctypes
import importlib.util
import math
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

from ..app import PassportVoiceApp

_SCENE_COLORS: dict[str, tuple[int, int, int]] = {
    "private_chat": (227, 93, 122),
    "work_chat": (82, 168, 153),
    "email": (222, 176, 87),
    "document": (127, 156, 212),
    "agent": (148, 163, 184),
}


def _load_font(size_px: int, *, bold: bool = False) -> Any:
    from PIL import ImageFont

    win_fonts = Path(r"C:\Windows\Fonts")
    candidates = ("msyhbd.ttc", "msyh.ttc", "simhei.ttf") if bold else ("msyh.ttc", "msyhl.ttc", "simhei.ttf")
    for name in candidates:
        p = win_fonts / name
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size_px)
            except Exception:
                continue
    return ImageFont.load_default()


def _truncate_text_to_width(draw: Any, text: str, font: Any, max_width: int) -> str:
    clean = (text or "").replace("\r", " ").replace("\n", " ").strip()
    if not clean:
        return ""
    bbox = draw.textbbox((0, 0), clean, font=font)
    if (bbox[2] - bbox[0]) <= max_width:
        return clean
    lo, hi = 1, len(clean)
    best = "…"
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = "…" + clean[-mid:]
        b = draw.textbbox((0, 0), cand, font=font)
        if (b[2] - b[0]) <= max_width:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def render_capsule_rgba(
    *,
    mode: str,
    text: str,
    scene_id: str,
    scene_label: str,
    scale: float = 1.0,
    phase: float = 0.0,
    hovered: bool = False,
) -> tuple[Any, int, int]:
    """渲染 2× 超采样抗锯齿 RGBA 胶囊图像，返回 (PIL.Image RGBA, 逻辑宽度px, 逻辑高度px)。"""
    from PIL import Image, ImageDraw, ImageFilter

    ss = 2
    s = max(1.0, float(scale))
    pad = int(round(14 * s))
    pill_h = int(round(46 * s))
    min_pill_w = int(round(270 * s))
    max_pill_w = int(round(580 * s))

    font_main = _load_font(int(round(13.5 * s * ss)), bold=(mode in ("done", "preview")))
    font_badge = _load_font(int(round(11.0 * s * ss)), bold=True)

    probe = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    pd = ImageDraw.Draw(probe)

    display_text = (text or "").strip() or (
        "正在聆听…" if mode == "recording" else "正在高精度识别与润色…" if mode == "processing" else "按住拖动调整位置"
    )
    badge_text = (scene_label or "私人聊天").strip()

    # 测量右侧场景胶囊宽度
    bb = pd.textbbox((0, 0), badge_text, font=font_badge)
    badge_text_w = bb[2] - bb[0]
    badge_dot_r = int(round(3.5 * s * ss))
    badge_pad_x = int(round(10 * s * ss))
    badge_gap = int(round(6 * s * ss))
    badge_w_ss = badge_pad_x + badge_dot_r * 2 + badge_gap + badge_text_w + badge_pad_x
    badge_h_ss = int(round(26 * s * ss))

    # 左侧：拖动手柄 + 状态图标/声波
    grip_left_ss = int(round(14 * s * ss))
    icon_x_ss = int(round(34 * s * ss))
    text_x_ss = int(round(64 * s * ss))
    right_gap_ss = int(round(12 * s * ss))
    badge_right_margin_ss = int(round(11 * s * ss))

    tb = pd.textbbox((0, 0), display_text, font=font_main)
    raw_text_w_ss = tb[2] - tb[0]

    desired_w_ss = text_x_ss + raw_text_w_ss + right_gap_ss + badge_w_ss + badge_right_margin_ss
    pill_w = max(min_pill_w, min(max_pill_w, int(math.ceil(desired_w_ss / ss))))

    max_text_w_ss = pill_w * ss - text_x_ss - right_gap_ss - badge_w_ss - badge_right_margin_ss
    clipped_text = _truncate_text_to_width(pd, display_text, font_main, max(40, max_text_w_ss))

    out_w = pill_w + pad * 2
    out_h = pill_h + pad * 2
    w_ss = out_w * ss
    h_ss = out_h * ss

    x0 = pad * ss
    y0 = pad * ss
    x1 = (pad + pill_w) * ss
    y1 = (pad + pill_h) * ss
    radius = (pill_h * ss) // 2

    # 1. 柔和环境阴影层
    shadow_layer = Image.new("RGBA", (w_ss, h_ss), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow_layer)
    sd.rounded_rectangle(
        (x0, y0 + int(3 * s * ss), x1, y1 + int(3 * s * ss)),
        radius=radius,
        fill=(6, 10, 20, 128 if not hovered else 150),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=int(round(6.5 * s * ss))))

    # 2. 胶囊主体层（深色磨砂黑曜石 + 精致描边）
    body = Image.new("RGBA", (w_ss, h_ss), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    fill_rgba = (20, 26, 40, 244) if hovered else (16, 22, 34, 236)
    border_rgba = (255, 255, 255, 58) if hovered else (255, 255, 255, 34)
    bd.rounded_rectangle(
        (x0, y0, x1, y1),
        radius=radius,
        fill=fill_rgba,
        outline=border_rgba,
        width=max(2, int(round(1.0 * s * ss))),
    )
    # 顶部细微高光
    bd.rounded_rectangle(
        (x0 + int(4 * s * ss), y0 + int(2 * s * ss), x1 - int(4 * s * ss), y0 + int(12 * s * ss)),
        radius=int(round(6 * s * ss)),
        fill=(255, 255, 255, 10),
    )

    cy_ss = (y0 + y1) // 2

    # 3. 左侧 6 点拖动手柄（直观提示可拖拽）
    dot_r = max(2, int(round(1.35 * s * ss)))
    grip_color = (203, 213, 225, 180) if hovered else (148, 163, 184, 118)
    for col in range(2):
        gx = x0 + grip_left_ss + col * int(round(5.0 * s * ss))
        for row in (-1, 0, 1):
            gy = cy_ss + row * int(round(5.0 * s * ss))
            bd.ellipse((gx - dot_r, gy - dot_r, gx + dot_r, gy + dot_r), fill=grip_color)

    # 4. 状态指示器（5 根流畅声波 / 完成勾 / 预览圆点）
    bar_w = max(2, int(round(2.5 * s * ss)))
    bar_gap = int(round(4.6 * s * ss))
    if mode in ("recording", "processing"):
        color = (249, 115, 22, 255) if mode == "recording" else (45, 212, 191, 255)
        for i in range(5):
            if mode == "recording":
                amp = 0.35 + 0.65 * abs(math.sin(phase * 3.8 + i * 0.92))
                bh = int(round((5.0 + 13.0 * amp) * s * ss))
            else:
                amp = 0.35 + 0.65 * abs(math.sin(phase * 2.8 - i * 0.65))
                bh = int(round((4.0 + 8.5 * amp) * s * ss))
            bx = x0 + icon_x_ss + i * bar_gap
            bd.rounded_rectangle(
                (bx, cy_ss - bh // 2, bx + bar_w, cy_ss + bh // 2),
                radius=bar_w // 2,
                fill=color,
            )
    elif mode == "done":
        cr = int(round(9.0 * s * ss))
        cx = x0 + icon_x_ss + cr
        bd.ellipse((cx - cr, cy_ss - cr, cx + cr, cy_ss + cr), fill=(16, 185, 129, 255))
        ck = [
            (cx - int(round(4.2 * s * ss)), cy_ss + int(round(0.2 * s * ss))),
            (cx - int(round(1.1 * s * ss)), cy_ss + int(round(3.4 * s * ss))),
            (cx + int(round(4.6 * s * ss)), cy_ss - int(round(3.0 * s * ss))),
        ]
        bd.line(ck, fill=(255, 255, 255, 255), width=max(3, int(round(2.0 * s * ss))), joint="curve")
    else:
        # preview / idle
        cr = int(round(6.0 * s * ss))
        cx = x0 + icon_x_ss + int(round(9 * s * ss))
        bd.ellipse((cx - cr, cy_ss - cr, cx + cr, cy_ss + cr), fill=(59, 130, 246, 55))
        ir = int(round(3.2 * s * ss))
        bd.ellipse((cx - ir, cy_ss - ir, cx + ir, cy_ss + ir), fill=(96, 165, 250, 255))

    # 5. 主文案
    text_color = (248, 250, 252, 255) if mode != "processing" else (203, 213, 225, 255)
    bd.text((x0 + text_x_ss, cy_ss), clipped_text, font=font_main, fill=text_color, anchor="lm")

    # 6. 右侧圆角场景标签
    scene_rgb = _SCENE_COLORS.get(scene_id, (148, 163, 184))
    bx2 = x1 - badge_right_margin_ss
    bx1 = bx2 - badge_w_ss
    by1 = cy_ss - badge_h_ss // 2
    by2 = cy_ss + badge_h_ss // 2
    bd.rounded_rectangle(
        (bx1, by1, bx2, by2),
        radius=badge_h_ss // 2,
        fill=(scene_rgb[0], scene_rgb[1], scene_rgb[2], 38),
        outline=(scene_rgb[0], scene_rgb[1], scene_rgb[2], 92),
        width=max(1, int(round(0.8 * s * ss))),
    )
    dcx = bx1 + badge_pad_x + badge_dot_r
    bd.ellipse(
        (dcx - badge_dot_r, cy_ss - badge_dot_r, dcx + badge_dot_r, cy_ss + badge_dot_r),
        fill=(scene_rgb[0], scene_rgb[1], scene_rgb[2], 255),
    )
    bd.text(
        (dcx + badge_dot_r + badge_gap, cy_ss),
        badge_text,
        font=font_badge,
        fill=(241, 245, 249, 238),
        anchor="lm",
    )

    merged = Image.alpha_composite(shadow_layer, body)
    final_img = merged.resize((out_w, out_h), Image.Resampling.LANCZOS)
    return final_img, out_w, out_h


class FloatingCapsule:
    """独立 daemon 线程运行的 Win32 分层透明抗锯齿胶囊，支持无焦点自由拖拽与位置记忆。"""

    def __init__(self, app: PassportVoiceApp) -> None:
        self.app = app
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sub: queue.Queue[dict[str, Any]] | None = None
        self._wndproc_ref: Any = None

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if importlib.util.find_spec("PIL") is None or importlib.util.find_spec("numpy") is None:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._sub = self.app.events.subscribe()
        self._thread = threading.Thread(target=self._run_win32_loop, name="floating-capsule", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sub is not None:
            self.app.events.unsubscribe(self._sub)
            self._sub = None

    def _run_win32_loop(self) -> None:
        import numpy as np

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        kernel32 = ctypes.windll.kernel32

        # Win32 常量
        WS_POPUP = 0x80000000
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_LAYERED = 0x00080000
        WS_EX_NOACTIVATE = 0x08000000
        SW_HIDE = 0
        SW_SHOWNOACTIVATE = 4
        HWND_TOPMOST = ctypes.c_void_p(-1)
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        ULW_ALPHA = 0x02
        AC_SRC_OVER = 0x00
        AC_SRC_ALPHA = 0x01
        BI_RGB = 0
        DIB_RGB_COLORS = 0
        MA_NOACTIVATE = 3
        IDC_SIZEALL = 32646
        TME_LEAVE = 0x00000002
        PM_REMOVE = 0x0001
        SM_XVIRTUALSCREEN = 76
        SM_YVIRTUALSCREEN = 77
        SM_CXVIRTUALSCREEN = 78
        SM_CYVIRTUALSCREEN = 79
        SM_CXSCREEN = 0
        SM_CYSCREEN = 1

        WM_DESTROY = 0x0002
        WM_SETCURSOR = 0x0020
        WM_MOUSEACTIVATE = 0x0021
        WM_MOUSEMOVE = 0x0200
        WM_LBUTTONDOWN = 0x0201
        WM_LBUTTONUP = 0x0202
        WM_MOUSELEAVE = 0x02A3

        WNDPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        )

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]

        class SIZE(ctypes.Structure):
            _fields_ = [("cx", ctypes.c_int32), ("cy", ctypes.c_int32)]

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_int32),
                ("top", ctypes.c_int32),
                ("right", ctypes.c_int32),
                ("bottom", ctypes.c_int32),
            ]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [
                ("BlendOp", ctypes.c_uint8),
                ("BlendFlags", ctypes.c_uint8),
                ("SourceConstantAlpha", ctypes.c_uint8),
                ("AlphaFormat", ctypes.c_uint8),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", ctypes.c_uint32),
                ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32),
            ]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [
                ("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", ctypes.c_uint32 * 3),
            ]

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint32),
                ("style", ctypes.c_uint32),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int32),
                ("cbWndExtra", ctypes.c_int32),
                ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p),
                ("hIconSm", ctypes.c_void_p),
            ]

        class MSG(ctypes.Structure):
            _fields_ = [
                ("hWnd", ctypes.c_void_p),
                ("message", ctypes.c_uint32),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint32),
                ("pt", POINT),
                ("lPrivate", ctypes.c_uint32),
            ]

        class TRACKMOUSEEVENT(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32),
                ("hwndTrack", ctypes.c_void_p),
                ("dwHoverTime", ctypes.c_uint32),
            ]

        # 显式声明 64 位安全 ctypes 签名
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p

        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = ctypes.c_uint16
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.restype = ctypes.c_bool
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int32]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        user32.PeekMessageW.restype = ctypes.c_bool
        user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
        user32.TranslateMessage.restype = ctypes.c_bool
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
        user32.DispatchMessageW.restype = ctypes.c_ssize_t
        user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        user32.GetCursorPos.restype = ctypes.c_bool
        user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        user32.GetWindowRect.restype = ctypes.c_bool
        user32.SetCapture.argtypes = [ctypes.c_void_p]
        user32.SetCapture.restype = ctypes.c_void_p
        user32.ReleaseCapture.argtypes = []
        user32.ReleaseCapture.restype = ctypes.c_bool
        user32.SetCursor.argtypes = [ctypes.c_void_p]
        user32.SetCursor.restype = ctypes.c_void_p
        user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.LoadCursorW.restype = ctypes.c_void_p
        user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
        user32.TrackMouseEvent.restype = ctypes.c_bool
        user32.GetSystemMetrics.argtypes = [ctypes.c_int32]
        user32.GetSystemMetrics.restype = ctypes.c_int32
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.c_uint32,
        ]
        user32.SetWindowPos.restype = ctypes.c_bool
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.ReleaseDC.restype = ctypes.c_int32
        user32.UpdateLayeredWindow.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(POINT),
            ctypes.POINTER(SIZE),
            ctypes.c_void_p,
            ctypes.POINTER(POINT),
            ctypes.c_uint32,
            ctypes.POINTER(BLENDFUNCTION),
            ctypes.c_uint32,
        ]
        user32.UpdateLayeredWindow.restype = ctypes.c_bool

        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.restype = ctypes.c_bool
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(BITMAPINFO),
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = ctypes.c_bool
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.CreateDIBSection.restype = ctypes.c_void_p

        try:
            dpi = int(user32.GetDpiForSystem())
            scale = max(1.0, min(2.5, dpi / 96.0))
        except Exception:
            scale = 1.0

        hcursor_move = user32.LoadCursorW(None, ctypes.c_void_p(IDC_SIZEALL))

        # 交互状态
        cur_w = int(round(310 * scale))
        cur_h = int(round(74 * scale))
        saved_cfg = self.app.config_store.get()
        always_visible = bool(saved_cfg.capsule_always_visible)
        if saved_cfg.capsule_pos and len(saved_cfg.capsule_pos) == 2:
            win_x, win_y = int(saved_cfg.capsule_pos[0]), int(saved_cfg.capsule_pos[1])
        else:
            sw = int(user32.GetSystemMetrics(SM_CXSCREEN))
            sh = int(user32.GetSystemMetrics(SM_CYSCREEN))
            win_x = max(12, (sw - cur_w) // 2)
            win_y = max(12, sh - cur_h - int(round(68 * scale)))

        dragging = False
        hovering = False
        drag_start_mx = 0
        drag_start_my = 0
        drag_start_wx = 0
        drag_start_wy = 0
        dirty_hover = False

        def _clamp_pos(px: int, py: int, w: int, h: int) -> tuple[int, int]:
            vx = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
            vy = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
            vw = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)) or 1920
            vh = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)) or 1080
            clamped_x = max(vx, min(vx + vw - w, px))
            clamped_y = max(vy, min(vy + vh - h, py))
            return clamped_x, clamped_y

        def _persist_pos_async(px: int, py: int) -> None:
            def _save() -> None:
                try:
                    self.app.update_config({"capsule_pos": [int(px), int(py)]})
                except Exception:
                    pass

            threading.Thread(target=_save, daemon=True).start()

        hwnd_box: list[Any] = [None]

        def wndproc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
            nonlocal dragging, hovering, drag_start_mx, drag_start_my, drag_start_wx, drag_start_wy, win_x, win_y, dirty_hover
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            if msg == WM_SETCURSOR:
                if hcursor_move:
                    user32.SetCursor(hcursor_move)
                return 1
            if msg == WM_LBUTTONDOWN:
                pt = POINT()
                rc = RECT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.GetWindowRect(hwnd, ctypes.byref(rc))
                dragging = True
                drag_start_mx = pt.x
                drag_start_my = pt.y
                drag_start_wx = rc.left
                drag_start_wy = rc.top
                user32.SetCapture(hwnd)
                return 0
            if msg == WM_MOUSEMOVE:
                if not hovering:
                    hovering = True
                    dirty_hover = True
                    tme = TRACKMOUSEEVENT()
                    tme.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
                    tme.dwFlags = TME_LEAVE
                    tme.hwndTrack = hwnd
                    tme.dwHoverTime = 0
                    user32.TrackMouseEvent(ctypes.byref(tme))
                if dragging:
                    pt = POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    nx, ny = _clamp_pos(
                        drag_start_wx + (pt.x - drag_start_mx),
                        drag_start_wy + (pt.y - drag_start_my),
                        cur_w,
                        cur_h,
                    )
                    win_x, win_y = nx, ny
                    user32.SetWindowPos(
                        hwnd,
                        HWND_TOPMOST,
                        nx,
                        ny,
                        0,
                        0,
                        SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOZORDER,
                    )
                return 0
            if msg == WM_LBUTTONUP:
                if dragging:
                    dragging = False
                    user32.ReleaseCapture()
                    _persist_pos_async(win_x, win_y)
                return 0
            if msg == WM_MOUSELEAVE:
                hovering = False
                dirty_hover = True
                return 0
            if msg == WM_DESTROY:
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        cb = WNDPROC(wndproc)
        self._wndproc_ref = cb

        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"PassportVoiceCapsule_{int(time.time() * 1000)}"
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = cb
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = None
        wc.hCursor = hcursor_move
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = cls_name
        wc.hIconSm = None

        user32.RegisterClassExW(ctypes.byref(wc))

        ex_style = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnd = user32.CreateWindowExW(
            ex_style,
            cls_name,
            "Passport Voice Capsule",
            WS_POPUP,
            win_x,
            win_y,
            cur_w,
            cur_h,
            None,
            None,
            hinst,
            None,
        )
        if not hwnd:
            return
        hwnd_box[0] = hwnd

        def _push_image(img: Any, w: int, h: int) -> None:
            nonlocal cur_w, cur_h, win_x, win_y
            # 宽度变化时保持水平中心不变并限制在可视屏幕内
            if w != cur_w:
                center_x = win_x + cur_w // 2
                win_x = center_x - w // 2
            cur_w, cur_h = w, h
            win_x, win_y = _clamp_pos(win_x, win_y, w, h)

            arr = np.asarray(img, dtype=np.uint16)
            alpha = arr[:, :, 3:4]
            rgb = (arr[:, :, :3] * alpha + 127) // 255
            bgra = np.empty((h, w, 4), dtype=np.uint8)
            bgra[:, :, 0] = rgb[:, :, 2]
            bgra[:, :, 1] = rgb[:, :, 1]
            bgra[:, :, 2] = rgb[:, :, 0]
            bgra[:, :, 3] = alpha[:, :, 0]
            raw = bgra.tobytes()

            screen_dc = user32.GetDC(None)
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h  # top-down DIB
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            bits_ptr = ctypes.c_void_p()
            hbitmap = gdi32.CreateDIBSection(
                mem_dc,
                ctypes.byref(bmi),
                DIB_RGB_COLORS,
                ctypes.byref(bits_ptr),
                None,
                0,
            )
            if hbitmap and bits_ptr:
                ctypes.memmove(bits_ptr, raw, len(raw))
                old_obj = gdi32.SelectObject(mem_dc, hbitmap)
                pt_dst = POINT(win_x, win_y)
                sz = SIZE(w, h)
                pt_src = POINT(0, 0)
                bf = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
                user32.UpdateLayeredWindow(
                    hwnd,
                    screen_dc,
                    ctypes.byref(pt_dst),
                    ctypes.byref(sz),
                    mem_dc,
                    ctypes.byref(pt_src),
                    0,
                    ctypes.byref(bf),
                    ULW_ALPHA,
                )
                gdi32.SelectObject(mem_dc, old_obj)
                gdi32.DeleteObject(hbitmap)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)

        visible = False
        mode = "idle"
        text = ""
        scene_id = str(saved_cfg.expression_field.get("active_scene") or "private_chat")
        scene_label = "私人聊天"
        is_recording = False
        is_processing = False
        hide_at: float | None = None
        last_render_ts = 0.0
        dirty_content = True

        def _show() -> None:
            nonlocal visible
            if not visible:
                user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                user32.SetWindowPos(
                    hwnd,
                    HWND_TOPMOST,
                    win_x,
                    win_y,
                    cur_w,
                    cur_h,
                    SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
                visible = True

        def _hide() -> None:
            nonlocal visible, hide_at
            hide_at = None
            if visible:
                user32.ShowWindow(hwnd, SW_HIDE)
                visible = False

        if always_visible:
            mode = "preview"
            text = "待机中 · 按住拖动位置"
            dirty_content = True

        msg_struct = MSG()
        t0 = time.monotonic()

        try:
            while not self._stop_event.is_set():
                # 1. 泵送 Win32 消息
                while user32.PeekMessageW(ctypes.byref(msg_struct), None, 0, 0, PM_REMOVE):
                    user32.TranslateMessage(ctypes.byref(msg_struct))
                    user32.DispatchMessageW(ctypes.byref(msg_struct))

                # 2. 消费应用事件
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
                            p_text = str(data.get("text") or "")
                            if data.get("scene"):
                                scene_id = str(data["scene"])
                            if data.get("sceneLabel"):
                                scene_label = str(data["sceneLabel"])
                            if active:
                                hide_at = None
                                mode = "recording"
                                text = p_text or "正在聆听…"
                                dirty_content = True
                            elif not is_processing and hide_at is None:
                                if always_visible:
                                    mode = "preview"
                                    text = "待机中 · 按住拖动位置"
                                    dirty_content = True
                                else:
                                    _hide()
                        elif etype == "state":
                            is_recording = bool(data.get("isRecording"))
                            is_processing = bool(data.get("isProcessing"))
                            if data.get("activeScene"):
                                scene_id = str(data["activeScene"])
                            if data.get("activeSceneLabel"):
                                scene_label = str(data["activeSceneLabel"])
                            cfg_dict = data.get("config") or {}
                            if "capsule_always_visible" in cfg_dict:
                                next_av = bool(cfg_dict["capsule_always_visible"])
                                if next_av != always_visible:
                                    always_visible = next_av
                                    if always_visible and not is_recording and not is_processing:
                                        hide_at = None
                                        mode = "preview"
                                        text = "待机中 · 按住拖动位置"
                                        dirty_content = True
                                    elif not always_visible and mode == "preview" and hide_at is None:
                                        _hide()
                            if is_recording:
                                hide_at = None
                                if mode != "recording":
                                    mode = "recording"
                                    text = str(data.get("livePartial") or "正在聆听…")
                                    dirty_content = True
                            elif is_processing:
                                hide_at = None
                                mode = "processing"
                                text = "正在高精度识别与润色…"
                                dirty_content = True
                        elif etype == "capsule_done":
                            pasted = bool(data.get("pasted"))
                            if data.get("scene"):
                                scene_id = str(data["scene"])
                            if data.get("sceneLabel"):
                                scene_label = str(data["sceneLabel"])
                            mode = "done"
                            text = "已输入到光标处" if pasted else "已识别（未自动上屏）"
                            hide_at = time.monotonic() + 2.4
                            dirty_content = True
                        elif etype == "capsule_preview":
                            if data.get("scene"):
                                scene_id = str(data["scene"])
                            if data.get("sceneLabel"):
                                scene_label = str(data["sceneLabel"])
                            mode = "preview"
                            text = "按住拖动可调整胶囊位置"
                            hide_at = time.monotonic() + 8.0
                            dirty_content = True

                now = time.monotonic()
                if hide_at is not None and now >= hide_at and not hovering and not dragging:
                    if always_visible:
                        hide_at = None
                        mode = "preview"
                        text = "待机中 · 按住拖动位置"
                        dirty_content = True
                    else:
                        _hide()

                # 3. 按需刷新 2× 超采样画面
                should_animate = visible and mode in ("recording", "processing")
                if dirty_content or dirty_hover or (should_animate and (now - last_render_ts) >= 0.065):
                    dirty_content = False
                    dirty_hover = False
                    last_render_ts = now
                    try:
                        img, w, h = render_capsule_rgba(
                            mode=mode,
                            text=text,
                            scene_id=scene_id,
                            scene_label=scene_label,
                            scale=scale,
                            phase=now - t0,
                            hovered=(hovering or dragging),
                        )
                        _push_image(img, w, h)
                        if not visible and (always_visible or mode != "idle"):
                            _show()
                    except Exception:
                        pass

                time.sleep(0.02 if dragging else 0.03)
        finally:
            try:
                user32.DestroyWindow(hwnd)
            except Exception:
                pass
