//! Pure Rust HiDPI, LARGER (68px tall, 440..780px wide), draggable, non-focus-stealing
//! Win32 layered floating capsule rendered with tiny-skia + fontdue at 2x supersampling.

use crate::config::AppConfig;
use fontdue::{Font, FontSettings};
use once_cell::sync::Lazy;
use serde_json::Value;
use std::sync::Arc;
use std::time::Instant;
use tiny_skia::{Color, FillRule, Paint, PathBuilder, Pixmap, Rect, Transform};
use tokio::sync::broadcast;

fn scene_rgb(scene_id: &str) -> (u8, u8, u8) {
    match scene_id {
        "private_chat" => (227, 93, 122),
        "work_chat" => (82, 168, 153),
        "email" => (222, 176, 87),
        "document" => (127, 156, 212),
        _ => (148, 163, 184),
    }
}

static FONT_REGULAR: Lazy<Option<Font>> = Lazy::new(|| {
    for p in [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ] {
        if let Ok(bytes) = std::fs::read(p) {
            if let Ok(f) = Font::from_bytes(bytes, FontSettings { collection_index: 0, ..Default::default() }) {
                return Some(f);
            }
        }
    }
    None
});

static FONT_BOLD: Lazy<Option<Font>> = Lazy::new(|| {
    for p in [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
    ] {
        if let Ok(bytes) = std::fs::read(p) {
            if let Ok(f) = Font::from_bytes(bytes, FontSettings { collection_index: 0, ..Default::default() }) {
                return Some(f);
            }
        }
    }
    FONT_REGULAR.clone()
});

fn rounded_rect_path(x: f32, y: f32, w: f32, h: f32, r: f32) -> Option<tiny_skia::Path> {
    let r = r.min(w * 0.5).min(h * 0.5);
    let k = 0.5522848 * r;
    let mut pb = PathBuilder::new();
    pb.move_to(x + r, y);
    pb.line_to(x + w - r, y);
    pb.cubic_to(x + w - r + k, y, x + w, y + r - k, x + w, y + r);
    pb.line_to(x + w, y + h - r);
    pb.cubic_to(x + w, y + h - r + k, x + w - r + k, y + h, x + w - r, y + h);
    pb.line_to(x + r, y + h);
    pb.cubic_to(x + r - k, y + h, x, y + h - r + k, x, y + h - r);
    pb.line_to(x, y + r);
    pb.cubic_to(x, y + r - k, x + r - k, y, x + r, y);
    pb.close();
    pb.finish()
}

fn fill_circle(pm: &mut Pixmap, cx: f32, cy: f32, r: f32, color: Color) {
    if let Some(path) = rounded_rect_path(cx - r, cy - r, r * 2.0, r * 2.0, r) {
        let mut paint = Paint::default();
        paint.set_color(color);
        paint.anti_alias = true;
        pm.fill_path(&path, &paint, FillRule::Winding, Transform::identity(), None);
    }
}

fn measure_text(font: &Font, text: &str, px: f32) -> f32 {
    let mut w = 0.0f32;
    for ch in text.chars() {
        let m = font.metrics(ch, px);
        w += m.advance_width;
    }
    w
}

fn truncate_to_width(font: &Font, text: &str, px: f32, max_w: f32) -> String {
    let clean = text.replace(['\r', '\n'], " ").trim().to_string();
    if measure_text(font, &clean, px) <= max_w {
        return clean;
    }
    let chars: Vec<char> = clean.chars().collect();
    let mut lo = 1usize;
    let mut hi = chars.len();
    let mut best = "…".to_string();
    while lo <= hi {
        let mid = (lo + hi) / 2;
        let cand: String = std::iter::once('…')
            .chain(chars[chars.len() - mid..].iter().copied())
            .collect();
        if measure_text(font, &cand, px) <= max_w {
            best = cand;
            lo = mid + 1;
        } else {
            hi = mid - 1;
        }
    }
    best
}

fn draw_text(pm: &mut Pixmap, font: &Font, text: &str, px: f32, start_x: f32, center_y: f32, rgb: (u8, u8, u8), alpha: u8) {
    let baseline = match font.horizontal_line_metrics(px) {
        Some(lm) => center_y + (lm.ascent + lm.descent) * 0.5 * 0.72,
        None => center_y + px * 0.35,
    };
    let w = pm.width() as i32;
    let h = pm.height() as i32;
    let data = pm.data_mut();
    let mut pen_x = start_x;
    for ch in text.chars() {
        let (metrics, bitmap) = font.rasterize(ch, px);
        let gx = pen_x.round() as i32 + metrics.xmin;
        let gy = baseline.round() as i32 - metrics.height as i32 - metrics.ymin;
        for row in 0..metrics.height {
            let py = gy + row as i32;
            if py < 0 || py >= h {
                continue;
            }
            for col in 0..metrics.width {
                let px_i = gx + col as i32;
                if px_i < 0 || px_i >= w {
                    continue;
                }
                let cov = bitmap[row * metrics.width + col] as u32;
                if cov == 0 {
                    continue;
                }
                let sa = (cov * alpha as u32 + 127) / 255;
                let inv = 255 - sa;
                let idx = ((py * w + px_i) * 4) as usize;
                // tiny-skia stores premultiplied RGBA
                data[idx] = ((rgb.0 as u32 * sa + data[idx] as u32 * inv + 127) / 255) as u8;
                data[idx + 1] = ((rgb.1 as u32 * sa + data[idx + 1] as u32 * inv + 127) / 255) as u8;
                data[idx + 2] = ((rgb.2 as u32 * sa + data[idx + 2] as u32 * inv + 127) / 255) as u8;
                data[idx + 3] = (sa + (data[idx + 3] as u32 * inv + 127) / 255).min(255) as u8;
            }
        }
        pen_x += metrics.advance_width;
    }
}

/// Render LARGER (68px tall, 440..780px wide) 2x supersampled premultiplied RGBA capsule.
pub fn render_capsule_premultiplied_bgra(
    mode: &str,
    text: &str,
    scene_id: &str,
    scene_label: &str,
    scale: f32,
    phase: f32,
    hovered: bool,
) -> (Vec<u8>, u32, u32) {
    let s = scale.clamp(1.0, 2.5);
    let ss = 2.0f32;
    let pad = (18.0 * s).round();
    let pill_h = (68.0 * s).round();
    let min_pill_w = (440.0 * s).round();
    let max_pill_w = (780.0 * s).round();

    let font_main = if matches!(mode, "done" | "preview") {
        FONT_BOLD.as_ref().or(FONT_REGULAR.as_ref())
    } else {
        FONT_REGULAR.as_ref()
    };
    let font_badge = FONT_BOLD.as_ref().or(FONT_REGULAR.as_ref());

    let main_px = 20.0 * s * ss;
    let badge_px = 14.0 * s * ss;

    let shown = if text.trim().is_empty() {
        match mode {
            "recording" => "正在聆听，请说话…",
            "processing" => "正在高精度识别与润色…",
            "done" => "已输入到光标处",
            _ => "按住拖动可调整悬浮胶囊位置",
        }
    } else {
        text.trim()
    };

    let badge = if scene_label.trim().is_empty() { "私人聊天" } else { scene_label.trim() };

    let badge_text_w = font_badge.map(|f| measure_text(f, badge, badge_px)).unwrap_or(80.0 * s * ss);
    let badge_dot_r = 5.0 * s * ss;
    let badge_pad_x = 14.0 * s * ss;
    let badge_gap = 8.0 * s * ss;
    let badge_w = badge_pad_x + badge_dot_r * 2.0 + badge_gap + badge_text_w + badge_pad_x;
    let badge_h = 36.0 * s * ss;

    let grip_x = 20.0 * s * ss;
    let icon_x = 50.0 * s * ss;
    let text_x = 96.0 * s * ss;
    let right_gap = 18.0 * s * ss;
    let badge_margin = 16.0 * s * ss;

    let raw_text_w = font_main.map(|f| measure_text(f, shown, main_px)).unwrap_or(200.0 * s * ss);
    let desired_pill_w = (text_x + raw_text_w + right_gap + badge_w + badge_margin) / ss;
    let pill_w = desired_pill_w.clamp(min_pill_w, max_pill_w).ceil();

    let max_text_w = (pill_w * ss - text_x - right_gap - badge_w - badge_margin).max(80.0);
    let clipped = font_main
        .map(|f| truncate_to_width(f, shown, main_px, max_text_w))
        .unwrap_or_else(|| shown.to_string());

    let out_w = (pill_w + pad * 2.0) as u32;
    let out_h = (pill_h + pad * 2.0) as u32;
    let w_ss = (out_w as f32 * ss) as u32;
    let h_ss = (out_h as f32 * ss) as u32;

    let mut pm = Pixmap::new(w_ss, h_ss).unwrap();
    let x0 = pad * ss;
    let y0 = pad * ss;
    let pw = pill_w * ss;
    let ph = pill_h * ss;
    let rad = ph * 0.5;
    let cy = y0 + ph * 0.5;

    // 1. Multi-layer soft ambient drop shadow
    for (expand, oy, alpha) in [(16.0, 7.0, 22u8), (10.0, 5.0, 34u8), (5.0, 3.0, 50u8)] {
        let e = expand * s;
        if let Some(p) = rounded_rect_path(x0 - e, y0 - e + oy * s, pw + e * 2.0, ph + e * 2.0, rad + e) {
            let mut paint = Paint::default();
            paint.set_color(Color::from_rgba8(6, 10, 20, alpha));
            paint.anti_alias = true;
            pm.fill_path(&p, &paint, FillRule::Winding, Transform::identity(), None);
        }
    }

    // 2. Frosted dark obsidian capsule body
    if let Some(body) = rounded_rect_path(x0, y0, pw, ph, rad) {
        let mut paint = Paint::default();
        paint.set_color(if hovered {
            Color::from_rgba8(22, 29, 44, 246)
        } else {
            Color::from_rgba8(15, 21, 33, 238)
        });
        paint.anti_alias = true;
        pm.fill_path(&body, &paint, FillRule::Winding, Transform::identity(), None);

        // Top sheen highlight
        if let Some(sheen) = rounded_rect_path(x0 + 8.0 * s, y0 + 3.0 * s, pw - 16.0 * s, 18.0 * s, 9.0 * s) {
            let mut sp = Paint::default();
            sp.set_color(Color::from_rgba8(255, 255, 255, 13));
            sp.anti_alias = true;
            pm.fill_path(&sheen, &sp, FillRule::Winding, Transform::identity(), None);
        }

        // Crisp hairline border
        let mut stroke = tiny_skia::Stroke::default();
        stroke.width = 2.2 * s;
        let mut bp = Paint::default();
        bp.set_color(if hovered {
            Color::from_rgba8(255, 255, 255, 72)
        } else {
            Color::from_rgba8(255, 255, 255, 42)
        });
        bp.anti_alias = true;
        pm.stroke_path(&body, &bp, &stroke, Transform::identity(), None);
    }

    // 3. Prominent 6-dot drag grip (⋮⋮)
    let grip_col = if hovered {
        Color::from_rgba8(226, 232, 240, 200)
    } else {
        Color::from_rgba8(148, 163, 184, 135)
    };
    let dot_r = 2.2 * s * ss;
    for col in 0..2 {
        let gx = x0 + grip_x + col as f32 * 8.0 * s * ss;
        for row in -1..=1 {
            let gy = cy + row as f32 * 8.0 * s * ss;
            fill_circle(&mut pm, gx, gy, dot_r, grip_col);
        }
    }

    // 4. Status indicator (taller animated 5-bar waveform / check circle / preview dot)
    if matches!(mode, "recording" | "processing") {
        let col = if mode == "recording" {
            Color::from_rgba8(249, 115, 22, 255)
        } else {
            Color::from_rgba8(45, 212, 191, 255)
        };
        let bw = 4.5 * s * ss;
        let gap = 7.4 * s * ss;
        for i in 0..5 {
            let amp = if mode == "recording" {
                0.30 + 0.70 * (phase * 4.2 + i as f32 * 0.92).sin().abs()
            } else {
                0.30 + 0.70 * (phase * 3.0 - i as f32 * 0.65).sin().abs()
            };
            let bh = (8.0 + 20.0 * amp) * s * ss;
            let bx = x0 + icon_x + i as f32 * gap;
            if let Some(bar) = rounded_rect_path(bx, cy - bh * 0.5, bw, bh, bw * 0.5) {
                let mut bp = Paint::default();
                bp.set_color(col);
                bp.anti_alias = true;
                pm.fill_path(&bar, &bp, FillRule::Winding, Transform::identity(), None);
            }
        }
    } else if mode == "done" {
        let cx = x0 + icon_x + 14.0 * s * ss;
        fill_circle(&mut pm, cx, cy, 13.5 * s * ss, Color::from_rgba8(16, 185, 129, 255));
        let mut pb = PathBuilder::new();
        pb.move_to(cx - 6.0 * s * ss, cy + 0.5 * s * ss);
        pb.line_to(cx - 1.5 * s * ss, cy + 5.2 * s * ss);
        pb.line_to(cx + 6.8 * s * ss, cy - 4.5 * s * ss);
        if let Some(ck) = pb.finish() {
            let mut st = tiny_skia::Stroke::default();
            st.width = 3.2 * s * ss;
            st.line_cap = tiny_skia::LineCap::Round;
            st.line_join = tiny_skia::LineJoin::Round;
            let mut wp = Paint::default();
            wp.set_color(Color::WHITE);
            wp.anti_alias = true;
            pm.stroke_path(&ck, &wp, &st, Transform::identity(), None);
        }
    } else {
        let cx = x0 + icon_x + 14.0 * s * ss;
        fill_circle(&mut pm, cx, cy, 11.0 * s * ss, Color::from_rgba8(59, 130, 246, 62));
        fill_circle(&mut pm, cx, cy, 5.2 * s * ss, Color::from_rgba8(96, 165, 250, 255));
    }

    // 5. Crisp main text
    if let Some(f) = font_main {
        let rgb = if mode == "processing" { (203, 213, 225) } else { (248, 250, 252) };
        draw_text(&mut pm, f, &clipped, main_px, x0 + text_x, cy, rgb, 255);
    }

    // 6. Right rounded scene badge pill
    let srgb = scene_rgb(scene_id);
    let bx1 = x0 + pw - badge_margin - badge_w;
    let by1 = cy - badge_h * 0.5;
    if let Some(bp) = rounded_rect_path(bx1, by1, badge_w, badge_h, badge_h * 0.5) {
        let mut p = Paint::default();
        p.set_color(Color::from_rgba8(srgb.0, srgb.1, srgb.2, 42));
        p.anti_alias = true;
        pm.fill_path(&bp, &p, FillRule::Winding, Transform::identity(), None);
        let mut st = tiny_skia::Stroke::default();
        st.width = 1.6 * s;
        let mut sp = Paint::default();
        sp.set_color(Color::from_rgba8(srgb.0, srgb.1, srgb.2, 108));
        sp.anti_alias = true;
        pm.stroke_path(&bp, &sp, &st, Transform::identity(), None);
    }
    fill_circle(&mut pm, bx1 + badge_pad_x + badge_dot_r, cy, badge_dot_r, Color::from_rgba8(srgb.0, srgb.1, srgb.2, 255));
    if let Some(f) = font_badge {
        draw_text(
            &mut pm,
            f,
            badge,
            badge_px,
            bx1 + badge_pad_x + badge_dot_r * 2.0 + badge_gap,
            cy,
            (241, 245, 249),
            240,
        );
    }

    // Downsample 2x2 box filter straight into premultiplied BGRA for UpdateLayeredWindow
    let src = pm.data();
    let mut bgra = vec![0u8; (out_w * out_h * 4) as usize];
    for y in 0..out_h {
        for x in 0..out_w {
            let mut r = 0u32;
            let mut g = 0u32;
            let mut b = 0u32;
            let mut a = 0u32;
            for dy in 0..2 {
                for dx in 0..2 {
                    let sx = x * 2 + dx;
                    let sy = y * 2 + dy;
                    let i = ((sy * w_ss + sx) * 4) as usize;
                    r += src[i] as u32;
                    g += src[i + 1] as u32;
                    b += src[i + 2] as u32;
                    a += src[i + 3] as u32;
                }
            }
            let o = ((y * out_w + x) * 4) as usize;
            bgra[o] = (b / 4) as u8;
            bgra[o + 1] = (g / 4) as u8;
            bgra[o + 2] = (r / 4) as u8;
            bgra[o + 3] = (a / 4) as u8;
        }
    }
    let _ = Rect::from_xywh(0.0, 0.0, 1.0, 1.0);
    (bgra, out_w, out_h)
}

#[cfg(windows)]
pub fn spawn_capsule_thread(
    mut rx: broadcast::Receiver<Value>,
    initial_cfg: AppConfig,
    save_pos: Arc<dyn Fn(i32, i32) + Send + Sync>,
) {
    use std::cell::RefCell;
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
    use windows_sys::Win32::Graphics::Gdi::{
        CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GetDC, ReleaseDC,
        SelectObject, AC_SRC_ALPHA, AC_SRC_OVER, BITMAPINFO, BITMAPINFOHEADER, BI_RGB,
        BLENDFUNCTION, DIB_RGB_COLORS, RGBQUAD,
    };
    use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows_sys::Win32::UI::HiDpi::GetDpiForSystem;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        ReleaseCapture, SetCapture, TrackMouseEvent, TME_LEAVE, TRACKMOUSEEVENT,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DefWindowProcW, DispatchMessageW, GetCursorPos, GetSystemMetrics,
        GetWindowRect, LoadCursorW, PeekMessageW, RegisterClassExW, SetCursor, SetWindowPos,
        ShowWindow, TranslateMessage, HWND_TOPMOST, IDC_SIZEALL, MA_NOACTIVATE, MSG, PM_REMOVE,
        SM_CXSCREEN, SM_CXVIRTUALSCREEN, SM_CYSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN,
        SM_YVIRTUALSCREEN, SWP_NOACTIVATE, SWP_NOZORDER, SWP_NOSIZE, SWP_SHOWWINDOW, SW_HIDE,
        SW_SHOWNOACTIVATE, ULW_ALPHA, UpdateLayeredWindow, WM_LBUTTONDOWN, WM_LBUTTONUP,
        WM_MOUSEACTIVATE, WM_MOUSEMOVE, WM_SETCURSOR, WNDCLASSEXW,
        WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_POPUP,
    };

    const WM_MOUSELEAVE: u32 = 0x02A3;

    struct DragState {
        dragging: bool,
        hovering: bool,
        dirty_hover: bool,
        start_mx: i32,
        start_my: i32,
        start_wx: i32,
        start_wy: i32,
        win_x: i32,
        win_y: i32,
        cur_w: i32,
        cur_h: i32,
        hcursor_move: *mut std::ffi::c_void,
        save_pos: Arc<dyn Fn(i32, i32) + Send + Sync>,
    }

    thread_local! {
        static STATE: RefCell<Option<DragState>> = const { RefCell::new(None) };
    }

    unsafe fn clamp_pos(px: i32, py: i32, w: i32, h: i32) -> (i32, i32) {
        let vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
        let vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
        let vw = GetSystemMetrics(SM_CXVIRTUALSCREEN).max(1920);
        let vh = GetSystemMetrics(SM_CYVIRTUALSCREEN).max(1080);
        (px.clamp(vx, vx + vw - w), py.clamp(vy, vy + vh - h))
    }

    unsafe extern "system" fn wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
        match msg {
            WM_MOUSEACTIVATE => MA_NOACTIVATE as LRESULT,
            WM_SETCURSOR => {
                STATE.with(|s| {
                    if let Some(st) = s.borrow().as_ref() {
                        if !st.hcursor_move.is_null() {
                            SetCursor(st.hcursor_move);
                        }
                    }
                });
                1
            }
            WM_LBUTTONDOWN => {
                let mut pt = POINT { x: 0, y: 0 };
                let mut rc = RECT { left: 0, top: 0, right: 0, bottom: 0 };
                GetCursorPos(&mut pt);
                GetWindowRect(hwnd, &mut rc);
                STATE.with(|s| {
                    if let Some(st) = s.borrow_mut().as_mut() {
                        st.dragging = true;
                        st.start_mx = pt.x;
                        st.start_my = pt.y;
                        st.start_wx = rc.left;
                        st.start_wy = rc.top;
                    }
                });
                SetCapture(hwnd);
                0
            }
            WM_MOUSEMOVE => {
                let mut need_track = false;
                let mut move_to: Option<(i32, i32)> = None;
                STATE.with(|s| {
                    if let Some(st) = s.borrow_mut().as_mut() {
                        if !st.hovering {
                            st.hovering = true;
                            st.dirty_hover = true;
                            need_track = true;
                        }
                        if st.dragging {
                            let mut pt = POINT { x: 0, y: 0 };
                            GetCursorPos(&mut pt);
                            let (nx, ny) = clamp_pos(
                                st.start_wx + (pt.x - st.start_mx),
                                st.start_wy + (pt.y - st.start_my),
                                st.cur_w,
                                st.cur_h,
                            );
                            st.win_x = nx;
                            st.win_y = ny;
                            move_to = Some((nx, ny));
                        }
                    }
                });
                if need_track {
                    let mut tme = TRACKMOUSEEVENT {
                        cbSize: std::mem::size_of::<TRACKMOUSEEVENT>() as u32,
                        dwFlags: TME_LEAVE,
                        hwndTrack: hwnd,
                        dwHoverTime: 0,
                    };
                    TrackMouseEvent(&mut tme);
                }
                if let Some((nx, ny)) = move_to {
                    SetWindowPos(hwnd, HWND_TOPMOST, nx, ny, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOZORDER);
                }
                0
            }
            WM_LBUTTONUP => {
                let saved = STATE.with(|s| {
                    if let Some(st) = s.borrow_mut().as_mut() {
                        if st.dragging {
                            st.dragging = false;
                            return Some((st.win_x, st.win_y, Arc::clone(&st.save_pos)));
                        }
                    }
                    None
                });
                if let Some((x, y, cb)) = saved {
                    ReleaseCapture();
                    std::thread::spawn(move || cb(x, y));
                }
                0
            }
            WM_MOUSELEAVE => {
                STATE.with(|s| {
                    if let Some(st) = s.borrow_mut().as_mut() {
                        st.hovering = false;
                        st.dirty_hover = true;
                    }
                });
                0
            }
            _ => DefWindowProcW(hwnd, msg, wp, lp),
        }
    }

    std::thread::Builder::new()
        .name("rust-capsule".into())
        .spawn(move || unsafe {
            let dpi = GetDpiForSystem().max(96);
            let scale = (dpi as f32 / 96.0).clamp(1.0, 2.5);
            let hcursor_move = LoadCursorW(std::ptr::null_mut(), IDC_SIZEALL);

            let init_w = (476.0 * scale) as i32;
            let init_h = (104.0 * scale) as i32;
            let (init_x, init_y) = if let Some([x, y]) = initial_cfg.capsule_pos {
                clamp_pos(x, y, init_w, init_h)
            } else {
                let sw = GetSystemMetrics(SM_CXSCREEN).max(1280);
                let sh = GetSystemMetrics(SM_CYSCREEN).max(720);
                ((sw - init_w) / 2, (sh - init_h - (66.0 * scale) as i32).max(12))
            };

            STATE.with(|s| {
                *s.borrow_mut() = Some(DragState {
                    dragging: false,
                    hovering: false,
                    dirty_hover: false,
                    start_mx: 0,
                    start_my: 0,
                    start_wx: init_x,
                    start_wy: init_y,
                    win_x: init_x,
                    win_y: init_y,
                    cur_w: init_w,
                    cur_h: init_h,
                    hcursor_move,
                    save_pos,
                });
            });

            let hinst = GetModuleHandleW(std::ptr::null());
            let cls_w: Vec<u16> = std::ffi::OsStr::new("PassportVoiceRustCapsule")
                .encode_wide()
                .chain(Some(0))
                .collect();
            let title_w: Vec<u16> = std::ffi::OsStr::new("Passport Voice Capsule")
                .encode_wide()
                .chain(Some(0))
                .collect();
            let wc = WNDCLASSEXW {
                cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
                style: 0,
                lpfnWndProc: Some(wndproc),
                cbClsExtra: 0,
                cbWndExtra: 0,
                hInstance: hinst,
                hIcon: std::ptr::null_mut(),
                hCursor: hcursor_move,
                hbrBackground: std::ptr::null_mut(),
                lpszMenuName: std::ptr::null(),
                lpszClassName: cls_w.as_ptr(),
                hIconSm: std::ptr::null_mut(),
            };
            RegisterClassExW(&wc);
            let hwnd = CreateWindowExW(
                WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                cls_w.as_ptr(),
                title_w.as_ptr(),
                WS_POPUP,
                init_x,
                init_y,
                init_w,
                init_h,
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                hinst,
                std::ptr::null_mut(),
            );
            if hwnd.is_null() {
                return;
            }

            let push_bgra = |bgra: &[u8], w: u32, h: u32| {
                let (wx, wy) = STATE.with(|s| {
                    let mut g = s.borrow_mut();
                    let st = g.as_mut().unwrap();
                    if w as i32 != st.cur_w {
                        let cx = st.win_x + st.cur_w / 2;
                        st.win_x = cx - w as i32 / 2;
                    }
                    st.cur_w = w as i32;
                    st.cur_h = h as i32;
                    let (clx, cly) = clamp_pos(st.win_x, st.win_y, st.cur_w, st.cur_h);
                    st.win_x = clx;
                    st.win_y = cly;
                    (clx, cly)
                });
                let screen_dc = GetDC(std::ptr::null_mut());
                let mem_dc = CreateCompatibleDC(screen_dc);
                let bmi = BITMAPINFO {
                    bmiHeader: BITMAPINFOHEADER {
                        biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                        biWidth: w as i32,
                        biHeight: -(h as i32),
                        biPlanes: 1,
                        biBitCount: 32,
                        biCompression: BI_RGB,
                        biSizeImage: 0,
                        biXPelsPerMeter: 0,
                        biYPelsPerMeter: 0,
                        biClrUsed: 0,
                        biClrImportant: 0,
                    },
                    bmiColors: [RGBQUAD { rgbBlue: 0, rgbGreen: 0, rgbRed: 0, rgbReserved: 0 }; 1],
                };
                let mut bits: *mut std::ffi::c_void = std::ptr::null_mut();
                let hbmp = CreateDIBSection(mem_dc, &bmi, DIB_RGB_COLORS, &mut bits, std::ptr::null_mut(), 0);
                if !hbmp.is_null() && !bits.is_null() {
                    std::ptr::copy_nonoverlapping(bgra.as_ptr(), bits as *mut u8, bgra.len());
                    let old = SelectObject(mem_dc, hbmp);
                    let pt_dst = POINT { x: wx, y: wy };
                    let sz = SIZE { cx: w as i32, cy: h as i32 };
                    let pt_src = POINT { x: 0, y: 0 };
                    let bf = BLENDFUNCTION {
                        BlendOp: AC_SRC_OVER as u8,
                        BlendFlags: 0,
                        SourceConstantAlpha: 255,
                        AlphaFormat: AC_SRC_ALPHA as u8,
                    };
                    UpdateLayeredWindow(hwnd, screen_dc, &pt_dst, &sz, mem_dc, &pt_src, 0, &bf, ULW_ALPHA);
                    SelectObject(mem_dc, old);
                    DeleteObject(hbmp);
                }
                DeleteDC(mem_dc);
                ReleaseDC(std::ptr::null_mut(), screen_dc);
            };

            let mut visible = false;
            let mut mode = String::from(if initial_cfg.capsule_always_visible { "preview" } else { "idle" });
            let mut text = String::from(if initial_cfg.capsule_always_visible { "待机中 · 按住拖动位置" } else { "" });
            let mut scene_id = initial_cfg.expression_field.active_scene;
            let mut scene_label = String::from(crate::config::scene_label(&scene_id));
            let mut always_visible = initial_cfg.capsule_always_visible;
            let mut is_processing = false;
            let mut hide_at: Option<Instant> = None;
            let mut dirty = always_visible;
            let mut last_render = Instant::now();
            let t0 = Instant::now();
            let mut msg = MSG {
                hwnd: std::ptr::null_mut(),
                message: 0,
                wParam: 0,
                lParam: 0,
                time: 0,
                pt: POINT { x: 0, y: 0 },
            };

            loop {
                while PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }

                loop {
                    match rx.try_recv() {
                        Ok(ev) => {
                            let etype = ev.get("type").and_then(Value::as_str).unwrap_or("");
                            let data = ev.get("data").unwrap_or(&Value::Null);
                            match etype {
                                "partial" => {
                                    let active = data.get("active").and_then(Value::as_bool).unwrap_or(false);
                                    if let Some(s) = data.get("scene").and_then(Value::as_str) { scene_id = s.into(); }
                                    if let Some(l) = data.get("sceneLabel").and_then(Value::as_str) { scene_label = l.into(); }
                                    if active {
                                        hide_at = None;
                                        mode = "recording".into();
                                        let t = data.get("text").and_then(Value::as_str).unwrap_or("");
                                        text = if t.is_empty() { "正在聆听，请说话…".into() } else { t.into() };
                                        dirty = true;
                                    } else if !is_processing && hide_at.is_none() {
                                        if always_visible {
                                            mode = "preview".into();
                                            text = "待机中 · 按住拖动位置".into();
                                            dirty = true;
                                        } else if visible {
                                            ShowWindow(hwnd, SW_HIDE);
                                            visible = false;
                                        }
                                    }
                                }
                                "state" => {
                                    let is_recording = data.get("isRecording").and_then(Value::as_bool).unwrap_or(false);
                                    is_processing = data.get("isProcessing").and_then(Value::as_bool).unwrap_or(false);
                                    if let Some(s) = data.get("activeScene").and_then(Value::as_str) { scene_id = s.into(); }
                                    if let Some(l) = data.get("activeSceneLabel").and_then(Value::as_str) { scene_label = l.into(); }
                                    if let Some(av) = data.pointer("/config/capsule_always_visible").and_then(Value::as_bool) {
                                        if av != always_visible {
                                            always_visible = av;
                                            if av && !is_recording && !is_processing {
                                                hide_at = None;
                                                mode = "preview".into();
                                                text = "待机中 · 按住拖动位置".into();
                                                dirty = true;
                                            } else if !av && mode == "preview" && hide_at.is_none() && visible {
                                                ShowWindow(hwnd, SW_HIDE);
                                                visible = false;
                                            }
                                        }
                                    }
                                    if is_recording && mode != "recording" {
                                        hide_at = None;
                                        mode = "recording".into();
                                        text = data.get("livePartial").and_then(Value::as_str).unwrap_or("正在聆听，请说话…").into();
                                        dirty = true;
                                    } else if is_processing {
                                        hide_at = None;
                                        mode = "processing".into();
                                        text = "正在高精度识别与润色…".into();
                                        dirty = true;
                                    }
                                }
                                "capsule_done" => {
                                    let pasted = data.get("pasted").and_then(Value::as_bool).unwrap_or(false);
                                    if let Some(s) = data.get("scene").and_then(Value::as_str) { scene_id = s.into(); }
                                    if let Some(l) = data.get("sceneLabel").and_then(Value::as_str) { scene_label = l.into(); }
                                    mode = "done".into();
                                    text = if pasted { "已输入到光标处" } else { "已识别（未自动上屏）" }.into();
                                    hide_at = Some(Instant::now() + std::time::Duration::from_millis(2600));
                                    dirty = true;
                                }
                                "capsule_preview" => {
                                    if let Some(s) = data.get("scene").and_then(Value::as_str) { scene_id = s.into(); }
                                    if let Some(l) = data.get("sceneLabel").and_then(Value::as_str) { scene_label = l.into(); }
                                    mode = "preview".into();
                                    text = "按住拖动可调整胶囊位置".into();
                                    hide_at = Some(Instant::now() + std::time::Duration::from_secs(9));
                                    dirty = true;
                                }
                                _ => {}
                            }
                        }
                        Err(broadcast::error::TryRecvError::Empty) => break,
                        Err(broadcast::error::TryRecvError::Lagged(_)) => continue,
                        Err(broadcast::error::TryRecvError::Closed) => return,
                    }
                }

                let (hovered, dragging, dirty_hover) = STATE.with(|s| {
                    let mut g = s.borrow_mut();
                    let st = g.as_mut().unwrap();
                    let dh = st.dirty_hover;
                    st.dirty_hover = false;
                    (st.hovering, st.dragging, dh)
                });

                if let Some(deadline) = hide_at {
                    if Instant::now() >= deadline && !hovered && !dragging {
                        hide_at = None;
                        if always_visible {
                            mode = "preview".into();
                            text = "待机中 · 按住拖动位置".into();
                            dirty = true;
                        } else if visible {
                            ShowWindow(hwnd, SW_HIDE);
                            visible = false;
                        }
                    }
                }

                let animating = visible && matches!(mode.as_str(), "recording" | "processing");
                if dirty || dirty_hover || (animating && last_render.elapsed().as_millis() >= 60) {
                    dirty = false;
                    last_render = Instant::now();
                    let (bgra, w, h) = render_capsule_premultiplied_bgra(
                        &mode,
                        &text,
                        &scene_id,
                        &scene_label,
                        scale,
                        t0.elapsed().as_secs_f32(),
                        hovered || dragging,
                    );
                    push_bgra(&bgra, w, h);
                    if !visible && (always_visible || mode != "idle") {
                        let (wx, wy) = STATE.with(|s| {
                            let g = s.borrow();
                            let st = g.as_ref().unwrap();
                            (st.win_x, st.win_y)
                        });
                        ShowWindow(hwnd, SW_SHOWNOACTIVATE);
                        SetWindowPos(hwnd, HWND_TOPMOST, wx, wy, w as i32, h as i32, SWP_NOACTIVATE | SWP_SHOWWINDOW);
                        visible = true;
                    }
                }

                std::thread::sleep(std::time::Duration::from_millis(if dragging { 14 } else { 28 }));
            }
        })
        .ok();
}

#[cfg(not(windows))]
pub fn spawn_capsule_thread(
    _rx: broadcast::Receiver<Value>,
    _initial_cfg: AppConfig,
    _save_pos: Arc<dyn Fn(i32, i32) + Send + Sync>,
) {
}
