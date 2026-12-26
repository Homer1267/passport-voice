"""前台窗口场景自动识别（私人聊天 / 工作沟通 / 邮件 / 文档 / Agent）。"""

from __future__ import annotations

import ctypes
import sys
from pathlib import PureWindowsPath

SCENE_LABELS: dict[str, str] = {
    "private_chat": "私人聊天",
    "work_chat": "工作沟通",
    "email": "邮件",
    "document": "文档",
    "agent": "Agent",
}

_AGENT_EXES = frozenset(
    {
        "cursor",
        "code",
        "windsurf",
        "trae",
        "zed",
        "antigravity",
        "pycharm",
        "pycharm64",
        "idea",
        "idea64",
        "webstorm",
        "webstorm64",
        "goland",
        "goland64",
        "clion",
        "clion64",
        "rider",
        "rider64",
        "wt",
        "windowsterminal",
        "powershell",
        "pwsh",
        "cmd",
        "alacritty",
        "wezterm-gui",
        "wezterm",
        "kitty",
        "warp",
        "claude",
        "codex",
    }
)
_EMAIL_EXES = frozenset({"outlook", "olk", "thunderbird", "foxmail", "mailmaster", "mailspring"})
_WORK_CHAT_EXES = frozenset(
    {"feishu", "lark", "wecom", "wxwork", "dingtalk", "slack", "teams", "ms-teams", "zoom", "mattermost"}
)
_PRIVATE_CHAT_EXES = frozenset(
    {"wechat", "weixin", "qq", "tim", "telegram", "discord", "whatsapp", "line", "signal"}
)
_DOCUMENT_EXES = frozenset(
    {
        "winword",
        "wps",
        "notion",
        "obsidian",
        "typora",
        "yuque",
        "onenote",
        "notepad",
        "notepad++",
        "sublime_text",
        "evernote",
        "logseq",
    }
)


def classify_window_scene(
    process_name: str,
    window_title: str,
    *,
    default_scene: str = "private_chat",
) -> str:
    """根据前台进程名与窗口标题推断表达场场景。"""
    fallback = default_scene if default_scene in SCENE_LABELS else "private_chat"
    exe = PureWindowsPath(process_name or "").stem.lower()
    title = (window_title or "").lower()

    if not exe and not title:
        return fallback
    if "passport voice" in title:
        return fallback

    # 优先检查浏览器/聊天客户端内打开的明确文档或邮箱标题
    if any(k in title for k in ("gmail", "outlook", "qq邮箱", "qq 邮箱", "网易邮箱", "163邮箱", "写邮件", "收件箱", "邮件")):
        return "email"
    if any(k in title for k in ("飞书文档", "腾讯文档", "语雀", "google docs", "notion", "obsidian", "typora", "word", "记事本")):
        return "document"
    if any(k in title for k in ("claude code", "codex", "antigravity", "powershell", "windows terminal")):
        return "agent"

    if exe in _AGENT_EXES:
        return "agent"
    if exe in _EMAIL_EXES:
        return "email"
    if exe in _DOCUMENT_EXES:
        return "document"
    if exe in _WORK_CHAT_EXES:
        return "work_chat"
    if exe in _PRIVATE_CHAT_EXES:
        return "private_chat"

    # 浏览器标题启发式兜底
    if any(k in title for k in ("飞书", "feishu", "lark", "企业微信", "钉钉", "slack", "teams")):
        return "work_chat"
    if any(k in title for k in ("微信", "wechat", "telegram", "discord", "whatsapp")):
        return "private_chat"
    if any(k in title for k in ("文档", "docs", "markdown", "wiki")):
        return "document"
    if any(k in title for k in ("mail", "inbox")):
        return "email"
    return fallback


def get_foreground_window_info() -> tuple[str, str]:
    """返回 (进程名, 窗口标题)；非 Windows 或读取失败时返回 ("", "")。"""
    if sys.platform != "win32":
        return "", ""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong

        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_bool
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""

        title_len = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if title_len > 0:
            buf = ctypes.create_unicode_buffer(title_len + 1)
            user32.GetWindowTextW(hwnd, buf, title_len + 1)
            title = buf.value

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe_path = ""
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if hproc:
                try:
                    size = ctypes.c_ulong(1024)
                    pbuf = ctypes.create_unicode_buffer(size.value)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(size)):
                        exe_path = pbuf.value
                finally:
                    kernel32.CloseHandle(hproc)
        return exe_path, title
    except Exception:
        return "", ""


def detect_active_scene(default_scene: str = "private_chat") -> tuple[str, str]:
    """自动检测当前前台窗口对应的场景，返回 (scene_id, app_label)。"""
    exe_path, title = get_foreground_window_info()
    scene = classify_window_scene(exe_path, title, default_scene=default_scene)
    app_label = PureWindowsPath(exe_path).stem if exe_path else ""
    return scene, app_label
