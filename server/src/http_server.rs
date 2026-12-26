//! Axum HTTP + SSE server serving web/dist and all /api/* companion endpoints.

use crate::app::AppState;
use crate::config::HotwordItem;
use crate::optimizer::optimize_text;
use axum::extract::{Path, Query, State};
use axum::http::{HeaderValue, Method, StatusCode};
use axum::response::sse::{Event, KeepAlive, Sse};
use axum::response::IntoResponse;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use futures_util::stream::Stream;
use serde::Deserialize;
use serde_json::{json, Map, Value};
use std::convert::Infallible;
use std::path::PathBuf;
use std::sync::Arc;
use tokio_stream::wrappers::BroadcastStream;
use tokio_stream::StreamExt;
use tower_http::cors::CorsLayer;
use tower_http::services::ServeDir;

fn resolve_web_dist() -> PathBuf {
    let mut cands = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            cands.push(dir.join("..").join("web").join("dist"));
            cands.push(dir.join("web").join("dist"));
        }
    }
    cands.push(PathBuf::from(r"C:\Users\11977\passport-voice\web\dist"));
    cands.push(PathBuf::from("web/dist"));
    cands
        .into_iter()
        .find(|p| p.join("index.html").is_file())
        .unwrap_or_else(|| PathBuf::from(r"C:\Users\11977\passport-voice\web\dist"))
}

pub fn build_router(app: Arc<AppState>) -> Router {
    let dist_dir = resolve_web_dist();
    let cors = CorsLayer::new()
        .allow_origin([
            "http://127.0.0.1:18923".parse::<HeaderValue>().unwrap(),
            "http://localhost:18923".parse::<HeaderValue>().unwrap(),
            "https://homer1267.github.io".parse::<HeaderValue>().unwrap(),
        ])
        .allow_methods([Method::GET, Method::POST, Method::PUT, Method::DELETE, Method::OPTIONS])
        .allow_headers(tower_http::cors::Any);

    Router::new()
        .route("/api/state", get(get_state))
        .route("/api/events", get(sse_events))
        .route("/api/config", get(get_config).put(put_config))
        .route("/api/hotwords", get(get_hotwords).put(put_hotwords))
        .route("/api/history", get(get_history))
        .route("/api/history/clear", post(clear_history))
        .route("/api/history/{id}", delete(delete_history))
        .route("/api/history/{id}/inject", post(inject_history))
        .route("/api/ble/scan", post(ble_scan))
        .route("/api/ble/connect", post(ble_connect))
        .route("/api/ble/forget", post(ble_forget))
        .route("/api/mic/start", post(mic_start))
        .route("/api/mic/stop", post(mic_stop))
        .route("/api/optimizer/preview", post(optimizer_preview))
        .route("/api/optimizer/test-llm", post(optimizer_test_llm))
        .route("/api/capsule/preview", post(capsule_preview))
        .route("/api/simulator/toggle", post(sim_toggle))
        .route("/api/simulator/ptt", post(sim_ptt))
        .fallback_service(ServeDir::new(dist_dir).append_index_html_on_directories(true))
        .layer(cors)
        .with_state(app)
}

async fn get_state(State(app): State<Arc<AppState>>) -> Json<Value> {
    Json(app.state_snapshot())
}

async fn sse_events(
    State(app): State<Arc<AppState>>,
) -> Sse<impl Stream<Item = Result<Event, Infallible>>> {
    let init = json!({ "type": "state", "data": app.state_snapshot() }).to_string();
    let rx = app.events.subscribe();
    let init_stream = tokio_stream::once(Ok(Event::default().data(init)));
    let live_stream = BroadcastStream::new(rx).filter_map(|msg| match msg {
        Ok(val) => Some(Ok(Event::default().data(val.to_string()))),
        Err(_) => None,
    });
    Sse::new(init_stream.chain(live_stream)).keep_alive(KeepAlive::default())
}

async fn get_config(State(app): State<Arc<AppState>>) -> Json<Value> {
    Json(app.config.get().to_public_json())
}

async fn put_config(State(app): State<Arc<AppState>>, Json(body): Json<Map<String, Value>>) -> Json<Value> {
    let cfg = app.update_config(&body);
    Json(json!({ "ok": true, "config": cfg }))
}

async fn get_hotwords(State(app): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({ "hotwords": app.config.get().hotwords }))
}

#[derive(Deserialize)]
struct HotwordsBody {
    #[serde(default)]
    hotwords: Vec<HotwordItem>,
}

async fn put_hotwords(State(app): State<Arc<AppState>>, Json(body): Json<HotwordsBody>) -> Json<Value> {
    let hw = app.set_hotwords(body.hotwords);
    app.emit_state();
    Json(json!({ "ok": true, "hotwords": hw }))
}

#[derive(Deserialize)]
struct HistoryQuery {
    limit: Option<usize>,
    q: Option<String>,
}

async fn get_history(State(app): State<Arc<AppState>>, Query(q): Query<HistoryQuery>) -> Json<Value> {
    let recs = app.history.list_recent(q.limit.unwrap_or(50), q.q.as_deref().unwrap_or(""));
    Json(json!({ "records": recs }))
}

async fn delete_history(State(app): State<Arc<AppState>>, Path(id): Path<u64>) -> Json<Value> {
    Json(json!({ "ok": app.history.delete(id) }))
}

async fn clear_history(State(app): State<Arc<AppState>>) -> Json<Value> {
    Json(json!({ "ok": true, "deleted": app.history.clear() }))
}

async fn inject_history(State(app): State<Arc<AppState>>, Path(id): Path<u64>) -> Json<Value> {
    Json(json!({ "ok": app.inject_history(id).await }))
}

async fn ble_scan(State(app): State<Arc<AppState>>, body: Option<Json<Value>>) -> Json<Value> {
    let timeout = body.and_then(|Json(v)| v.get("timeout").and_then(Value::as_f64)).unwrap_or(4.0);
    let devices = app.scan_devices(timeout).await;
    Json(json!({ "ok": true, "devices": devices }))
}

#[derive(Deserialize)]
struct ConnectBody {
    #[serde(rename = "deviceId")]
    device_id: String,
    #[serde(rename = "deviceName")]
    device_name: Option<String>,
}

async fn ble_connect(State(app): State<Arc<AppState>>, Json(body): Json<ConnectBody>) -> impl IntoResponse {
    if body.device_id.trim().is_empty() {
        return (StatusCode::BAD_REQUEST, Json(json!({ "ok": false, "error": "deviceId 不能为空" })));
    }
    app.connect_device(body.device_id.trim().to_string(), body.device_name);
    (StatusCode::OK, Json(json!({ "ok": true, "state": app.state_snapshot() })))
}

async fn ble_forget(State(app): State<Arc<AppState>>) -> Json<Value> {
    app.forget_device();
    Json(json!({ "ok": true, "state": app.state_snapshot() }))
}

async fn mic_start(State(app): State<Arc<AppState>>) -> impl IntoResponse {
    match app.start_local_mic() {
        Ok(()) => (StatusCode::OK, Json(json!({ "ok": true }))),
        Err(e) => (StatusCode::BAD_REQUEST, Json(json!({ "ok": false, "error": e }))),
    }
}

async fn mic_stop(State(app): State<Arc<AppState>>) -> Json<Value> {
    Json(app.stop_local_mic().await)
}

async fn optimizer_preview(State(app): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let text = body.get("text").and_then(Value::as_str).unwrap_or("");
    let preset = body.get("preset").and_then(Value::as_str);
    let use_llm = body.get("useLlm").and_then(Value::as_bool);
    let cfg = app.config.get();
    let res = optimize_text(text, &cfg, preset, use_llm).await;
    Json(json!({ "ok": true, "result": res }))
}

async fn optimizer_test_llm(State(app): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let cfg = app.config.get();
    let url = body.get("llm_base_url").and_then(Value::as_str).unwrap_or(&cfg.llm_base_url);
    let model = body.get("llm_model").and_then(Value::as_str).unwrap_or(&cfg.llm_model);
    let key = body.get("llm_api_key").and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or(&cfg.llm_api_key);
    Json(app.test_llm(url, model, key).await)
}

async fn capsule_preview(State(app): State<Arc<AppState>>) -> Json<Value> {
    app.preview_capsule();
    Json(json!({ "ok": true }))
}

async fn sim_toggle(State(app): State<Arc<AppState>>, Json(body): Json<Value>) -> Json<Value> {
    let en = body.get("enabled").and_then(Value::as_bool).unwrap_or(false);
    app.toggle_simulator(en);
    Json(json!({ "ok": true, "state": app.state_snapshot() }))
}

async fn sim_ptt(State(app): State<Arc<AppState>>) -> Json<Value> {
    app.log("info", "Rust 原生服务已就绪，请直接使用真实 AI Passport 或本机麦克风测试");
    Json(json!({ "ok": true, "sessionId": 0 }))
}
