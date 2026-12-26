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


class WindowsInjector(TextInjector):
    """Windows 原生 Win32 剪贴板（UTF-16LE）与 SendInput 按键注入。"""

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    VK_BACK = 0x08
    VK_RETURN = 0x0D
    VK_CONTROL = 0x11
    VK_A = 0x41
    VK_V = 0x56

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
        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        class _INPUT_UNION(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [
                ("type", ctypes.c_ulong),
                ("union", _INPUT_UNION),
            ]

        arr = (INPUT * len(keys))()
        for idx, (vk, is_up) in enumerate(keys):
            arr[idx].type = self.INPUT_KEYBOARD
            arr[idx].union.ki.wVk = vk
            arr[idx].union.ki.wScan = 0
            arr[idx].union.ki.dwFlags = self.KEYEVENTF_KEYUP if is_up else 0
            arr[idx].union.ki.time = 0
            arr[idx].union.ki.dwExtraInfo = None

        sent = self._user32.SendInput(len(keys), ctypes.byref(arr), ctypes.sizeof(INPUT))
        return sent == len(keys)

    def paste_text(self, text: str, *, restore_clipboard: bool = True) -> bool:
        if not text:
            return False
        with self._lock:
            previous = self._read_clipboard_text() if restore_clipboard else None
            if not self._write_clipboard_text(text):
                return False
            time.sleep(0.03)
            ok = self._send_key_events(
                [
                    (self.VK_CONTROL, False),
                    (self.VK_V, False),
                    (self.VK_V, True),
                    (self.VK_CONTROL, True),
                ]
            )
            if restore_clipboard and previous is not None:
                time.sleep(0.22)
                self._write_clipboard_text(previous)
            return ok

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
