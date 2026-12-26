//! Windows native helpers: 40-byte SendInput typing, UTF-16 clipboard restore,
//! Unicode fallback, and foreground app 5-scene classifier.

use std::path::Path;

pub fn classify_window_scene(process_name: &str, window_title: &str, default_scene: &str) -> String {
    let fallback = match default_scene {
        "private_chat" | "work_chat" | "email" | "document" | "agent" => default_scene,
        _ => "private_chat",
    };
    let exe = Path::new(process_name)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_lowercase();
    let title = window_title.to_lowercase();

    if exe.is_empty() && title.is_empty() {
        return fallback.to_string();
    }
    if title.contains("passport voice") {
        return fallback.to_string();
    }
    if ["gmail", "outlook", "qq邮箱", "qq 邮箱", "网易邮箱", "163邮箱", "写邮件", "收件箱", "邮件"]
        .iter()
        .any(|k| title.contains(k))
    {
        return "email".into();
    }
    if ["飞书文档", "腾讯文档", "语雀", "google docs", "notion", "obsidian", "typora", "word", "记事本"]
        .iter()
        .any(|k| title.contains(k))
    {
        return "document".into();
    }
    if ["claude code", "codex", "antigravity", "powershell", "windows terminal"]
        .iter()
        .any(|k| title.contains(k))
    {
        return "agent".into();
    }
    if matches!(
        exe.as_str(),
        "cursor" | "code" | "windsurf" | "trae" | "zed" | "antigravity" | "pycharm" | "pycharm64"
            | "idea" | "idea64" | "webstorm" | "webstorm64" | "goland" | "goland64" | "clion"
            | "clion64" | "rider" | "rider64" | "wt" | "windowsterminal" | "powershell" | "pwsh"
            | "cmd" | "alacritty" | "wezterm-gui" | "wezterm" | "kitty" | "warp" | "claude" | "codex"
    ) {
        return "agent".into();
    }
    if matches!(exe.as_str(), "outlook" | "olk" | "thunderbird" | "foxmail" | "mailmaster" | "mailspring") {
        return "email".into();
    }
    if matches!(
        exe.as_str(),
        "winword" | "wps" | "notion" | "obsidian" | "typora" | "yuque" | "onenote" | "notepad"
            | "notepad++" | "sublime_text" | "evernote" | "logseq"
    ) {
        return "document".into();
    }
    if matches!(
        exe.as_str(),
        "feishu" | "lark" | "wecom" | "wxwork" | "dingtalk" | "slack" | "teams" | "ms-teams" | "zoom" | "mattermost"
    ) {
        return "work_chat".into();
    }
    if matches!(
        exe.as_str(),
        "wechat" | "weixin" | "qq" | "tim" | "telegram" | "discord" | "whatsapp" | "line" | "signal"
    ) {
        return "private_chat".into();
    }
    if ["飞书", "feishu", "lark", "企业微信", "钉钉", "slack", "teams"].iter().any(|k| title.contains(k)) {
        return "work_chat".into();
    }
    if ["微信", "wechat", "telegram", "discord", "whatsapp"].iter().any(|k| title.contains(k)) {
        return "private_chat".into();
    }
    if ["文档", "docs", "markdown", "wiki"].iter().any(|k| title.contains(k)) {
        return "document".into();
    }
    if ["mail", "inbox"].iter().any(|k| title.contains(k)) {
        return "email".into();
    }
    fallback.to_string()
}

#[cfg(windows)]
mod imp {
    use super::classify_window_scene;
    use std::ffi::OsString;
    use std::os::windows::ffi::OsStringExt;
    use std::path::Path;
    use std::thread;
    use std::time::Duration;
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::DataExchange::{
        CloseClipboard, EmptyClipboard, GetClipboardData, OpenClipboard, SetClipboardData,
    };
    use windows_sys::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE};
    use windows_sys::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE,
        VK_A, VK_BACK, VK_CONTROL, VK_RETURN, VK_V,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId,
    };

    const CF_UNICODETEXT: u32 = 13;

    fn open_clipboard_retry() -> bool {
        for _ in 0..8 {
            unsafe {
                if OpenClipboard(std::ptr::null_mut()) != 0 {
                    return true;
                }
            }
            thread::sleep(Duration::from_millis(20));
        }
        false
    }

    fn read_clipboard_text() -> Option<String> {
        if !open_clipboard_retry() {
            return None;
        }
        let out = unsafe {
            let h = GetClipboardData(CF_UNICODETEXT);
            if h.is_null() {
                None
            } else {
                let p = GlobalLock(h) as *const u16;
                if p.is_null() {
                    None
                } else {
                    let mut len = 0usize;
                    while *p.add(len) != 0 {
                        len += 1;
                    }
                    let slice = std::slice::from_raw_parts(p, len);
                    let s = OsString::from_wide(slice).to_string_lossy().into_owned();
                    GlobalUnlock(h);
                    Some(s)
                }
            }
        };
        unsafe { CloseClipboard() };
        out
    }

    fn write_clipboard_text(text: &str) -> bool {
        let wide: Vec<u16> = text.encode_utf16().chain(Some(0)).collect();
        let bytes = wide.len() * 2;
        unsafe {
            let hmem = GlobalAlloc(GMEM_MOVEABLE, bytes);
            if hmem.is_null() {
                return false;
            }
            let ptr = GlobalLock(hmem) as *mut u16;
            if ptr.is_null() {
                return false;
            }
            std::ptr::copy_nonoverlapping(wide.as_ptr(), ptr, wide.len());
            GlobalUnlock(hmem);
            if !open_clipboard_retry() {
                return false;
            }
            EmptyClipboard();
            let ok = !SetClipboardData(CF_UNICODETEXT, hmem).is_null();
            CloseClipboard();
            ok
        }
    }

    fn make_key(vk: u16, scan: u16, flags: u32) -> INPUT {
        INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: scan,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        }
    }

    fn send_keys(keys: &[INPUT]) -> bool {
        if keys.is_empty() {
            return true;
        }
        let sent = unsafe { SendInput(keys.len() as u32, keys.as_ptr(), std::mem::size_of::<INPUT>() as i32) };
        sent as usize == keys.len()
    }

    fn type_unicode_fallback(text: &str) -> bool {
        let norm = text.replace("\r\n", "\n").replace('\r', "\n");
        let mut events = Vec::new();
        for ch in norm.chars() {
            if ch == '\n' {
                events.push(make_key(VK_RETURN, 0, 0));
                events.push(make_key(VK_RETURN, 0, KEYEVENTF_KEYUP));
            } else {
                let mut buf = [0u16; 2];
                for unit in ch.encode_utf16(&mut buf) {
                    events.push(make_key(0, *unit, KEYEVENTF_UNICODE));
                    events.push(make_key(0, *unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP));
                }
            }
        }
        let mut ok = true;
        for chunk in events.chunks(64) {
            if !send_keys(chunk) {
                ok = false;
            }
            thread::sleep(Duration::from_millis(5));
        }
        ok
    }

    pub fn paste_text(text: &str, restore_clipboard: bool) -> bool {
        if text.is_empty() {
            return false;
        }
        let prev = if restore_clipboard { read_clipboard_text() } else { None };
        let wrote = write_clipboard_text(text);
        if wrote {
            thread::sleep(Duration::from_millis(40));
            let ok = send_keys(&[
                make_key(VK_CONTROL, 0, 0),
                make_key(VK_V, 0, 0),
                make_key(VK_V, 0, KEYEVENTF_KEYUP),
                make_key(VK_CONTROL, 0, KEYEVENTF_KEYUP),
            ]);
            if restore_clipboard {
                if let Some(old) = prev {
                    thread::sleep(Duration::from_millis(280));
                    write_clipboard_text(&old);
                }
            }
            if ok {
                return true;
            }
        }
        type_unicode_fallback(text)
    }

    pub fn perform_action(action: &str) -> bool {
        match action {
            "send_enter" => send_keys(&[make_key(VK_RETURN, 0, 0), make_key(VK_RETURN, 0, KEYEVENTF_KEYUP)]),
            "delete_char" => send_keys(&[make_key(VK_BACK, 0, 0), make_key(VK_BACK, 0, KEYEVENTF_KEYUP)]),
            "clear_input" => {
                let a = send_keys(&[
                    make_key(VK_CONTROL, 0, 0),
                    make_key(VK_A, 0, 0),
                    make_key(VK_A, 0, KEYEVENTF_KEYUP),
                    make_key(VK_CONTROL, 0, KEYEVENTF_KEYUP),
                ]);
                thread::sleep(Duration::from_millis(30));
                let b = send_keys(&[make_key(VK_BACK, 0, 0), make_key(VK_BACK, 0, KEYEVENTF_KEYUP)]);
                a && b
            }
            _ => false,
        }
    }

    pub fn detect_active_scene(default_scene: &str) -> (String, String) {
        unsafe {
            let hwnd = GetForegroundWindow();
            if hwnd.is_null() {
                return (default_scene.to_string(), String::new());
            }
            let tlen = GetWindowTextLengthW(hwnd);
            let title = if tlen > 0 {
                let mut buf = vec![0u16; (tlen + 1) as usize];
                let got = GetWindowTextW(hwnd, buf.as_mut_ptr(), tlen + 1);
                OsString::from_wide(&buf[..got as usize]).to_string_lossy().into_owned()
            } else {
                String::new()
            };
            let mut pid = 0u32;
            GetWindowThreadProcessId(hwnd, &mut pid);
            let mut exe_path = String::new();
            if pid != 0 {
                let hproc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
                if !hproc.is_null() {
                    let mut size = 1024u32;
                    let mut buf = vec![0u16; size as usize];
                    if QueryFullProcessImageNameW(hproc, 0, buf.as_mut_ptr(), &mut size) != 0 {
                        exe_path = OsString::from_wide(&buf[..size as usize]).to_string_lossy().into_owned();
                    }
                    CloseHandle(hproc);
                }
            }
            let scene = classify_window_scene(&exe_path, &title, default_scene);
            let app = Path::new(&exe_path)
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_string();
            (scene, app)
        }
    }
}

#[cfg(not(windows))]
mod imp {
    pub fn paste_text(_text: &str, _restore_clipboard: bool) -> bool {
        true
    }
    pub fn perform_action(_action: &str) -> bool {
        true
    }
    pub fn detect_active_scene(default_scene: &str) -> (String, String) {
        (default_scene.to_string(), String::new())
    }
}

pub use imp::{detect_active_scene, paste_text, perform_action};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_scene_classifier() {
        assert_eq!(classify_window_scene("WeChat.exe", "微信", "email"), "private_chat");
        assert_eq!(classify_window_scene("Feishu.exe", "研发群", "private_chat"), "work_chat");
        assert_eq!(classify_window_scene("Feishu.exe", "需求 飞书文档", "private_chat"), "document");
        assert_eq!(classify_window_scene("OUTLOOK.EXE", "收件箱", "private_chat"), "email");
        assert_eq!(classify_window_scene("Cursor.exe", "main.rs", "private_chat"), "agent");
        assert_eq!(classify_window_scene("passport-voice.exe", "Passport Voice", "email"), "email");
    }
}
