#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod app;
mod asr;
mod ble;
mod capsule;
mod config;
mod history;
mod http_server;
mod mic;
mod optimizer;
mod protocol;
mod win32;

use std::net::SocketAddr;
use std::sync::Arc;

#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().collect();
    let no_browser = args.iter().any(|a| a == "--no-browser");
    let host = args
        .windows(2)
        .find(|w| w[0] == "--host")
        .map(|w| w[1].clone())
        .unwrap_or_else(|| "127.0.0.1".to_string());

    let app = app::AppState::new();
    let port = app.config.get().server_port;

    // Launch larger HiDPI draggable floating capsule (pure Rust + tiny-skia + fontdue)
    let app_pos = Arc::clone(&app);
    capsule::spawn_capsule_thread(
        app.events.subscribe(),
        app.config.get(),
        Arc::new(move |x, y| app_pos.update_capsule_pos(x, y)),
    );

    let router = http_server::build_router(Arc::clone(&app));
    let addr: SocketAddr = format!("{host}:{port}")
        .parse()
        .unwrap_or_else(|_| SocketAddr::from(([127, 0, 0, 1], 18923)));

    let listener = tokio::net::TcpListener::bind(addr)
        .await
        .expect("绑定本地端口失败");

    let url = format!("http://{}:{}", if host == "0.0.0.0" { "127.0.0.1" } else { &host }, addr.port());
    app.log("info", &format!("Passport Voice Rust 原生服务已启动：{url}"));

    if !no_browser {
        open_app_window(&url);
    }

    axum::serve(listener, router).await.expect("HTTP 服务异常退出");
}

#[cfg(windows)]
fn open_app_window(url: &str) {
    // Open as clean standalone Edge/Chrome app window (lightweight, zero Electron/pywebview overhead)
    for exe in [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ] {
        if std::path::Path::new(exe).is_file() {
            if std::process::Command::new(exe)
                .arg(format!("--app={url}"))
                .spawn()
                .is_ok()
            {
                return;
            }
        }
    }
    let _ = std::process::Command::new("cmd").args(["/c", "start", "", url]).spawn();
}

#[cfg(not(windows))]
fn open_app_window(_url: &str) {}
