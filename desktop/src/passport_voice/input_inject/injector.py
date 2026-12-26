"""跨平台原生文本上屏与硬件按键动作执行器（Windows Win32 / macOS / 测试桩）。"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time
from abc import ABC, abstractmethod
from typing import Any


class TextInjector(ABC):
    @abstractmethod
    def paste_text(self, text: str, *, restore_clipboard: bool = True) -> bool:
        """将文本粘贴到当前焦点光标处。"""

    @abstractmethod
    def perform_action(self, action: str) -> bool:
        """执行硬件按键映射动作：send_enter | delete_char | clear_input。"""


class RecordingInjector(TextInjector):
    """无桌面环境（如 Linux 服务器/WSL2 测试）下的安全记录器。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.events: list[tuple[str, str]] = []

    def paste_text(self, text: str, *, restore_clipboard: bool = True) -> bool:
        del restore_clipboard
        with self._lock:
            self.events.append(("paste", text))
        return True

    def perform_action(self, action: str) -> bool:
        with self._lock:
            self.events.append(("action", action))
        return True


class MacOSInjector(TextInjector):
    """macOS 文本上屏实现（pbcopy + osascript）。"""

    def paste_text(self, text: str, *, restore_clipboard: bool = True) -> bool:
        if not text:
            return False
        previous: str | None = None
        if restore_clipboard:
            try:
                previous = subprocess.check_output(["pbpaste"], timeout=2.0).decode("utf-8", errors="ignore")
            except Exception:
                previous = None
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True, timeout=2.0)
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    'tell application "System Events" to keystroke "v" using command down',
                ],
                check=True,
                timeout=3.0,
            )
            if restore_clipboard and previous is not None:
                time.sleep(0.18)
                subprocess.run(["pbcopy"], input=previous.encode("utf-8"), check=False, timeout=2.0)
            return True
        except Exception:
            return False

    def perform_action(self, action: str) -> bool:
        scripts = {
            "send_enter": 'tell application "System Events" to key code 36',
            "delete_char": 'tell application "System Events" to key code 51',
            "clear_input": (
                'tell application "System Events" to '
                '{keystroke "a" using command down, delay 0.03, key code 51}'
            ),
        }
        script = scripts.get(action)
        if not script:
            return False
        try:
            subprocess.run(["osascript", "-e", script], check=True, timeout=3.0)
            return True
        except Exception:
            return False


class _Win32MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _Win32KeybdInput(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _Win32HardwareInput(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _Win32InputUnion(ctypes.Union):
    _fields_ = [
        ("mi", _Win32MouseInput),
        ("ki", _Win32KeybdInput),
        ("hi", _Win32HardwareInput),
    ]


class _Win32Input(ctypes.Structure):
    """对齐 Win32 INPUT 结构体（x64 必须为 40 字节，x86 为 28 字节）。"""

    _fields_ = [
        ("type", ctypes.c_uint32),
        ("union", _Win32InputUnion),
    ]


class WindowsInjector(TextInjector):
    """Windows 原生 Win32 剪贴板（UTF-16LE）与 SendInput 按键/Unicode 注入。"""

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    VK_BACK = 0x08
    VK_RETURN = 0x0D
    VK_CONTROL = 0x11
    VK_A = 0x41
    VK_V = 0x56
    INPUT_SIZE = ctypes.sizeof(_Win32Input)

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._user32 = ctypes.windll.user32
        self._kernel32 = ctypes.windll.kernel32
        self._setup_signatures()

    def _setup_signatures(self) -> None:
        self._kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        self._kernel32.GlobalAlloc.restype = ctypes.c_void_p
        self._kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalLock.restype = ctypes.c_void_p
        self._kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalUnlock.restype = ctypes.c_bool
        self._kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalFree.restype = ctypes.c_void_p

        self._user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        self._user32.OpenClipboard.restype = ctypes.c_bool
        self._user32.CloseClipboard.argtypes = []
        self._user32.CloseClipboard.restype = ctypes.c_bool
        self._user32.EmptyClipboard.argtypes = []
        self._user32.EmptyClipboard.restype = ctypes.c_bool
        self._user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        self._user32.SetClipboardData.restype = ctypes.c_void_p
        self._user32.GetClipboardData.argtypes = [ctypes.c_uint]
        self._user32.GetClipboardData.restype = ctypes.c_void_p
        self._user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
        self._user32.SendInput.restype = ctypes.c_uint

    def _open_clipboard_retry(self, retries: int = 8) -> bool:
        for _ in range(retries):
            if self._user32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def _read_clipboard_text(self) -> str | None:
        if not self._open_clipboard_retry():
            return None
        try:
            handle = self._user32.GetClipboardData(self.CF_UNICODETEXT)
            if not handle:
                return None
            ptr = self._kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self._kernel32.GlobalUnlock(handle)
        finally:
            self._user32.CloseClipboard()

    def _write_clipboard_text(self, text: str) -> bool:
        encoded = (text + "\x00").encode("utf-16-le")
        hmem = self._kernel32.GlobalAlloc(self.GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = self._kernel32.GlobalLock(hmem)
        if not ptr:
            self._kernel32.GlobalFree(hmem)
            return False
        ctypes.memmove(ptr, encoded, len(encoded))
        self._kernel32.GlobalUnlock(hmem)

        if not self._open_clipboard_retry():
            self._kernel32.GlobalFree(hmem)
            return False
        try:
            self._user32.EmptyClipboard()
            result = self._user32.SetClipboardData(self.CF_UNICODETEXT, hmem)
            if not result:
                self._kernel32.GlobalFree(hmem)
                return False
            # SetClipboardData 成功后内存所有权移交系统，禁止 GlobalFree
            return True
        finally:
            self._user32.CloseClipboard()

    def _send_key_events(self, keys: list[tuple[int, bool]]) -> bool:
        if not keys:
            return True
        arr = (_Win32Input * len(keys))()
        for idx, (vk, is_up) in enumerate(keys):
            arr[idx].type = self.INPUT_KEYBOARD
            arr[idx].union.ki.wVk = vk
            arr[idx].union.ki.wScan = 0
            arr[idx].union.ki.dwFlags = self.KEYEVENTF_KEYUP if is_up else 0
            arr[idx].union.ki.time = 0
            arr[idx].union.ki.dwExtraInfo = 0

        sent = self._user32.SendInput(len(keys), ctypes.byref(arr), ctypes.sizeof(_Win32Input))
        return sent == len(keys)

    def type_unicode_text(self, text: str) -> bool:
        """KEYEVENTF_UNICODE 逐字符兜底注入（剪贴板/Ctrl+V 异常时使用）。"""
        if not text:
            return False
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        events: list[tuple[int, int, int]] = []
        for ch in normalized:
            if ch == "\n":
                events.append((self.VK_RETURN, 0, 0))
                events.append((self.VK_RETURN, 0, self.KEYEVENTF_KEYUP))
                continue
            raw_u16 = ch.encode("utf-16-le")
            for off in range(0, len(raw_u16), 2):
                unit = int.from_bytes(raw_u16[off : off + 2], "little")
                events.append((0, unit, self.KEYEVENTF_UNICODE))
                events.append((0, unit, self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP))
        if not events:
            return False
        # 分批发送避免单次缓冲过大
        batch_size = 64
        all_ok = True
        for start in range(0, len(events), batch_size):
            chunk = events[start : start + batch_size]
            arr = (_Win32Input * len(chunk))()
            for idx, (vk, scan, flags) in enumerate(chunk):
                arr[idx].type = self.INPUT_KEYBOARD
                arr[idx].union.ki.wVk = vk
                arr[idx].union.ki.wScan = scan
                arr[idx].union.ki.dwFlags = flags
                arr[idx].union.ki.time = 0
                arr[idx].union.ki.dwExtraInfo = 0
            sent = self._user32.SendInput(len(chunk), ctypes.byref(arr), ctypes.sizeof(_Win32Input))
            if sent != len(chunk):
                all_ok = False
            time.sleep(0.005)
        return all_ok

    def paste_text(self, text: str, *, restore_clipboard: bool = True) -> bool:
        if not text:
            return False
        with self._lock:
            previous = self._read_clipboard_text() if restore_clipboard else None
            wrote_clip = self._write_clipboard_text(text)
            if wrote_clip:
                time.sleep(0.04)
                ok = self._send_key_events(
                    [
                        (self.VK_CONTROL, False),
                        (self.VK_V, False),
                        (self.VK_V, True),
                        (self.VK_CONTROL, True),
                    ]
                )
                if restore_clipboard and previous is not None:
                    # Electron / Chrome / 微信 / 飞书等应用异步读取剪贴板，稍作停留再恢复
                    time.sleep(0.28)
                    self._write_clipboard_text(previous)
                if ok:
                    return True
            # 若剪贴板或 Ctrl+V 失败，尝试 Unicode 逐字兜底输入
            return self.type_unicode_text(text)

    def perform_action(self, action: str) -> bool:
        with self._lock:
            if action == "send_enter":
                return self._send_key_events([(self.VK_RETURN, False), (self.VK_RETURN, True)])
            if action == "delete_char":
                return self._send_key_events([(self.VK_BACK, False), (self.VK_BACK, True)])
            if action == "clear_input":
                ok1 = self._send_key_events(
                    [
                        (self.VK_CONTROL, False),
                        (self.VK_A, False),
                        (self.VK_A, True),
                        (self.VK_CONTROL, True),
                    ]
                )
                time.sleep(0.03)
                ok2 = self._send_key_events([(self.VK_BACK, False), (self.VK_BACK, True)])
                return bool(ok1 and ok2)
            return False


def create_default_injector() -> TextInjector:
    if sys.platform == "win32":
        return WindowsInjector()
    if sys.platform == "darwin":
        return MacOSInjector()
    return RecordingInjector()
