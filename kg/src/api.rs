//! HTTP: the page, the universe data, search, MCP questions, statistics and the live event stream.
//!
//! The server listens on 127.0.0.1 by default. That alone does not stop a page in the same browser from
//! reaching it through DNS rebinding, so every route except the operation ones checks the Host header,
//! no CORS header is ever sent, and /api/ask takes only application/json (which forces a preflight).
//! With KG_UI_TOKEN set, every /api route also needs the cookie that POST /login hands out.

use std::convert::Infallible;
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::Duration;

use axum::body::Body;
use axum::extract::{Path, Query, Request, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
use axum::middleware::{self, Next};
use axum::response::sse::{Event, KeepAlive, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use futures::Stream;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tokio::sync::watch;
use tokio_stream::StreamExt;
use tokio_stream::wrappers::BroadcastStream;

use crate::activity::now_ms;
use crate::app::App;
use crate::mcp;

const INDEX_HTML: &str = include_str!("../web/index.html");
const APP_JS: &str = include_str!("../web/app.js");
const APP_CSS: &str = include_str!("../web/app.css");
const I18N_JS: &str = include_str!("../web/i18n.js");
const COOKIE: &str = "kg_session";

#[derive(Clone)]
pub struct Ctx {
    pub app: Arc<App>,
    pub shutdown: watch::Receiver<bool>,
}

pub fn router(app: Arc<App>, shutdown: watch::Receiver<bool>) -> Router {
    let ctx = Ctx { app, shutdown };
    let api = Router::new()
        .route("/api/universe", get(universe))
        .route("/api/galaxy/{repo}", get(galaxy))
        .route("/api/bridges", get(bridges))
        .route("/api/search", get(search))
        .route("/api/ask", post(ask))
        .route("/api/events", get(events))
        .route("/api/activity", get(activity))
        .route("/api/stats", get(stats))
        .route("/api/stats/hot", get(hot))
        .route("/api/config", get(config))
        .route_layer(middleware::from_fn_with_state(ctx.clone(), require_session));
    let page = Router::new()
        .route("/", get(|State(c): State<Ctx>| async move { page_file(&c, "index.html", INDEX_HTML) }))
        .route("/app.js", get(|State(c): State<Ctx>| async move { page_file(&c, "app.js", APP_JS) }))
        .route("/i18n.js", get(|State(c): State<Ctx>| async move { page_file(&c, "i18n.js", I18N_JS) }))
        .route("/app.css", get(|State(c): State<Ctx>| async move { page_file(&c, "app.css", APP_CSS) }))
        .route("/login", post(login))
        .merge(api)
        .route_layer(middleware::from_fn_with_state(ctx.clone(), check_host));
    Router::new()
        .route("/healthz", get(|| async { "ok" }))
        .route("/readyz", get(readyz))
        .route("/metrics", get(metrics))
        .merge(page)
        .layer(middleware::from_fn_with_state(ctx.clone(), count_requests))
        .with_state(ctx)
}

/// The page's files are built into the binary. server.web_dir serves them from a folder instead, to work on
/// the page without rebuilding.
fn page_file(c: &Ctx, name: &str, built_in: &'static str) -> Response {
    let kind = match name.rsplit('.').next() {
        Some("html") => "text/html; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        _ => "text/javascript; charset=utf-8",
    };
    let dir = &c.app.cfg.server.web_dir;
    if !dir.is_empty()
        && let Ok(text) = std::fs::read_to_string(std::path::Path::new(dir).join(name))
    {
        return asset(kind, text);
    }
    asset(kind, built_in)
}

fn asset(kind: &'static str, body: impl Into<Body>) -> Response {
    ([(header::CONTENT_TYPE, kind), (header::CACHE_CONTROL, "no-cache"),
      (header::HeaderName::from_static("x-content-type-options"), "nosniff"),
      (header::HeaderName::from_static("content-security-policy"),
       "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")],
     body.into()).into_response()
}

async fn count_requests(State(c): State<Ctx>, req: Request, next: Next) -> Response {
    App::inc(&c.app.metrics.http_requests);
    next.run(req).await
}

/// The Host header without its port, lowercased. "[::1]:8090" -> "[::1]".
pub fn host_of(h: &str) -> String {
    let h = h.trim().to_lowercase();
    if let Some(end) = h.strip_prefix('[').and_then(|r| r.find(']')) {
        return h[..end + 2].to_string();
    }
    h.rsplit_once(':').map_or(h.clone(), |(a, _)| a.to_string())
}

async fn check_host(State(c): State<Ctx>, req: Request, next: Next) -> Response {
    let host = req.headers().get(header::HOST).and_then(|v| v.to_str().ok()).map(host_of).unwrap_or_default();
    if !c.app.cfg.server.allowed_hosts.iter().any(|a| a.to_lowercase() == host) {
        return (StatusCode::BAD_REQUEST, "unknown Host: add it to server.allowed_hosts").into_response();
    }
    next.run(req).await
}

fn cookie_value(headers: &HeaderMap) -> Option<String> {
    headers.get_all(header::COOKIE).iter().filter_map(|v| v.to_str().ok()).flat_map(|v| v.split(';')).find_map(|kv| {
        let (k, v) = kv.trim().split_once('=')?;
        (k == COOKIE).then(|| v.to_string())
    })
}

pub fn token_hash(token: &str) -> String {
    hex::encode(Sha256::digest(format!("kg-session:{token}").as_bytes()))
}

fn same(a: &str, b: &str) -> bool {
    a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

async fn require_session(State(c): State<Ctx>, req: Request, next: Next) -> Response {
    if let Some(want) = &c.app.ui_token_hash
        && !cookie_value(req.headers()).is_some_and(|v| same(&v, want))
    {
        return (StatusCode::UNAUTHORIZED, Json(json!({"error": "login required"}))).into_response();
    }
    next.run(req).await
}

#[derive(Deserialize)]
struct Login {
    token: String,
}

async fn login(State(c): State<Ctx>, headers: HeaderMap, body: axum::body::Bytes) -> Response {
    let Some(want) = &c.app.ui_token_hash else {
        return (StatusCode::NOT_FOUND, "no login: KG_UI_TOKEN is not set").into_response();
    };
    if !is_json(&headers) {
        return StatusCode::UNSUPPORTED_MEDIA_TYPE.into_response();
    }
    let Ok(l) = serde_json::from_slice::<Login>(&body) else { return StatusCode::BAD_REQUEST.into_response() };
    let got = token_hash(&l.token);
    if !same(&got, want) {
        tokio::time::sleep(std::time::Duration::from_millis(500)).await; // slows down guessing
        return (StatusCode::UNAUTHORIZED, Json(json!({"error": "wrong token"}))).into_response();
    }
    let cookie = format!("{COOKIE}={got}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000");
    ([(header::SET_COOKIE, cookie)], Json(json!({"ok": true}))).into_response()
}

fn is_json(h: &HeaderMap) -> bool {
    h.get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.split(';').next().unwrap_or("").trim() == "application/json")
}

fn err(status: StatusCode, msg: impl ToString) -> Response {
    (status, Json(json!({"error": msg.to_string()}))).into_response()
}

async fn config(State(c): State<Ctx>) -> Json<Value> {
    let a = &c.app;
    Json(json!({
        "version": env!("CARGO_PKG_VERSION"),
        "hit_ttl_seconds": a.cfg.ui.hit_ttl_seconds,
        "lang": a.cfg.ui.lang,
        "client": a.cfg.ragnar.mcp_client_name,
        "ask": a.mcp.configured(),
        "tools": mcp::TOOLS.iter().map(|(t, args)| json!({"name": t, "args": args})).collect::<Vec<_>>(),
    }))
}

async fn universe(State(c): State<Ctx>) -> Response {
    let a = &c.app;
    let visible = a.visible();
    let rows = match a.store.galaxies() {
        Ok(r) => r.into_iter().filter(|g| visible.contains(&g.repo)).collect::<Vec<_>>(),
        Err(e) => return err(StatusCode::INTERNAL_SERVER_ERROR, e),
    };
    let bridges = a.store.blob("bridges").ok().flatten().map(|(t, _)| t);
    Json(json!({"galaxies": rows, "bridges": bridges, "status": a.status()})).into_response()
}

fn gz_reply(headers: &HeaderMap, etag: String, bytes: Vec<u8>) -> Response {
    if headers.get(header::IF_NONE_MATCH).and_then(|v| v.to_str().ok()).is_some_and(|v| v == etag) {
        return (StatusCode::NOT_MODIFIED, [(header::ETAG, etag)]).into_response();
    }
    let gzip_ok = headers.get(header::ACCEPT_ENCODING).and_then(|v| v.to_str().ok()).is_some_and(|v| v.contains("gzip"));
    let body = if gzip_ok {
        bytes
    } else {
        use std::io::Read;
        let mut out = Vec::new();
        if flate2::read::GzDecoder::new(&bytes[..]).read_to_end(&mut out).is_err() {
            return err(StatusCode::INTERNAL_SERVER_ERROR, "stored blob is not gzip");
        }
        out
    };
    let mut r = Response::new(Body::from(body));
    let h = r.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static("application/json"));
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
    h.insert(header::VARY, HeaderValue::from_static("Accept-Encoding"));
    if let Ok(v) = HeaderValue::from_str(&etag) {
        h.insert(header::ETAG, v);
    }
    if gzip_ok {
        h.insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
    }
    r
}

async fn galaxy(State(c): State<Ctx>, Path(repo): Path<String>, headers: HeaderMap) -> Response {
    if !c.app.is_visible(&repo) {
        return err(StatusCode::NOT_FOUND, "no such galaxy");
    }
    match c.app.store.galaxy_blob(&repo) {
        Ok(Some((etag, bytes))) => gz_reply(&headers, etag, bytes),
        Ok(None) => err(StatusCode::NOT_FOUND, "not built yet"),
        Err(e) => err(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn bridges(State(c): State<Ctx>, headers: HeaderMap) -> Response {
    let (etag, bytes) = match c.app.store.blob("bridges") {
        Ok(Some(b)) => b,
        Ok(None) => return Json(json!([])).into_response(),
        Err(e) => return err(StatusCode::INTERNAL_SERVER_ERROR, e),
    };
    // The blob was built for the visible list stored with it. Between an ACL change and the rebuild that
    // follows, the stored blob may hold edges of a repository that is now hidden: filter it on the fly.
    let visible: std::collections::BTreeSet<String> = c.app.visible().into_iter().collect();
    let built_for: std::collections::BTreeSet<String> =
        c.app.store.meta("bridges_for").ok().flatten().unwrap_or_default().lines().map(String::from).collect();
    if visible == built_for {
        return gz_reply(&headers, etag, bytes);
    }
    match visible_bridges(&bytes, &visible) {
        Some(rows) => Json(rows).into_response(),
        None => err(StatusCode::INTERNAL_SERVER_ERROR, "stored blob is not gzip JSON"),
    }
}

/// The rows of a gzip bridges blob ([src_repo, src_path, dst_repo, dst_path, weight]) whose two ends are visible.
pub fn visible_bridges(gz: &[u8], visible: &std::collections::BTreeSet<String>) -> Option<Value> {
    use std::io::Read;
    let mut text = Vec::new();
    flate2::read::GzDecoder::new(gz).read_to_end(&mut text).ok()?;
    let rows: Vec<Value> = serde_json::from_slice(&text).ok()?;
    let seen = |v: &Value, i: usize| v.get(i).and_then(Value::as_str).is_some_and(|r| visible.contains(r));
    Some(Value::Array(rows.into_iter().filter(|r| seen(r, 0) && seen(r, 2)).collect()))
}

#[derive(Deserialize)]
struct SearchQ {
    q: String,
    repo: Option<String>,
    kind: Option<String>,
    limit: Option<usize>,
}

async fn search(State(c): State<Ctx>, Query(p): Query<SearchQ>) -> Response {
    App::inc(&c.app.metrics.searches);
    if p.q.trim().chars().count() < 3 {
        return err(StatusCode::BAD_REQUEST, "type at least 3 characters");
    }
    let kind = p.kind.filter(|k| !k.is_empty());
    if kind.as_deref().is_some_and(|k| !["star", "planet", "system", "table"].contains(&k)) {
        return err(StatusCode::BAD_REQUEST, "kind must be star, planet, system or table");
    }
    let mut repos = c.app.visible();
    if let Some(r) = p.repo.filter(|r| !r.is_empty()) {
        repos.retain(|x| *x == r);
    }
    let t0 = std::time::Instant::now();
    let app = c.app.clone();
    let res = tokio::task::spawn_blocking(move || app.store.search(&p.q, &repos, kind.as_deref(), p.limit.unwrap_or(50))).await;
    match res {
        Ok(Ok(hits)) => Json(json!({"hits": hits, "ms": t0.elapsed().as_secs_f64() * 1000.0})).into_response(),
        Ok(Err(e)) => err(StatusCode::INTERNAL_SERVER_ERROR, e),
        Err(e) => err(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

#[derive(Deserialize)]
struct Ask {
    tool: String,
    #[serde(default)]
    args: Value,
}

async fn ask(State(c): State<Ctx>, headers: HeaderMap, body: axum::body::Bytes) -> Response {
    if !is_json(&headers) {
        return err(StatusCode::UNSUPPORTED_MEDIA_TYPE, "send application/json");
    }
    let Ok(q) = serde_json::from_slice::<Ask>(&body) else { return err(StatusCode::BAD_REQUEST, "invalid JSON") };
    if !c.app.mcp.configured() {
        return err(
            StatusCode::SERVICE_UNAVAILABLE,
            format!("{} is not set: kg has no MCP token", c.app.cfg.ragnar.mcp_token_env),
        );
    }
    let args = match mcp::checked_args(&q.tool, &q.args) {
        Ok(a) => a,
        Err(e) => return err(StatusCode::BAD_REQUEST, e),
    };
    if let Some(r) = args.get("repo").and_then(Value::as_str)
        && !c.app.is_visible(r)
    {
        return err(StatusCode::BAD_REQUEST, "unknown repository");
    }
    App::inc(&c.app.metrics.asks);
    let t0 = std::time::Instant::now();
    match c.app.mcp.call(&q.tool, args).await {
        Ok(text) => {
            c.app.set_status(|s| s.mcp = true);
            // the token may reach more than ragnar.repos lets kg show: drop the rest
            let all = mcp::parse(&q.tool, &text);
            let parsed = all.len();
            let found: Vec<_> = all.into_iter().filter(|f| c.app.is_visible(&f.repo)).collect();
            // the server's own message ("No symbol matches ...") only when it found nothing at all, and only its
            // "No ..." line: any other line, such as a result kg could not read, may name a repository kg does not show
            let empty = found.is_empty().then(|| {
                (parsed == 0)
                    .then(|| mcp::empty_message(&text))
                    .flatten()
                    .unwrap_or_else(|| "no results in the repositories kg shows".into())
            });
            Json(json!({"tool": q.tool, "results": found, "empty": empty, "ms": t0.elapsed().as_millis() as u64})).into_response()
        }
        Err(e) => {
            tracing::warn!("ask {}: {e:#}", q.tool);
            err(StatusCode::BAD_GATEWAY, format!("{e:#}"))
        }
    }
}

async fn events(State(c): State<Ctx>) -> Sse<impl Stream<Item = Result<Event, Infallible>>> {
    let rx = c.app.push.subscribe();
    let app = c.app.clone();
    app.metrics.sse_clients.fetch_add(1, Ordering::Relaxed);
    struct Gone(Arc<App>);
    impl Drop for Gone {
        fn drop(&mut self) {
            self.0.metrics.sse_clients.fetch_sub(1, Ordering::Relaxed);
        }
    }
    let gone = Gone(app.clone());
    let mut shutdown = c.shutdown.clone();
    let first = futures::stream::once({
        let s = app.status();
        async move { Ok(Event::default().event("status").data(serde_json::to_string(&s).unwrap_or_default())) }
    });
    let live = BroadcastStream::new(rx).filter_map(move |m| {
        let _keep = &gone;
        match m {
            Ok(p) => Some(Ok(Event::default().event(p.event).data(p.data))),
            // a slow browser missed messages: it reloads what changed on reconnect
            Err(_) => Some(Ok(Event::default().event("lagged").data("{}"))),
        }
    });
    let stream = first.chain(live).take_while(move |_| !*shutdown.borrow_and_update());
    Sse::new(stream).keep_alive(KeepAlive::new().interval(Duration::from_secs(15)))
}

async fn activity(State(c): State<Ctx>) -> Json<Value> {
    let visible = c.app.visible();
    let items: Vec<Value> = c
        .app
        .recent
        .lock()
        .unwrap_or_else(|p| p.into_inner())
        .iter()
        .filter(|i| i["repo"].as_str().is_some_and(|r| visible.iter().any(|v| v == r)))
        .cloned()
        .collect();
    Json(Value::Array(items))
}

#[derive(Deserialize)]
struct StatsQ {
    hours: Option<f64>,
    repo: Option<String>,
    limit: Option<usize>,
    min_calls: Option<i64>,
}

fn window(c: &Ctx, p: &StatsQ) -> (i64, Vec<String>) {
    let hours = p.hours.unwrap_or(24.0).clamp(0.05, 24.0 * 366.0);
    let mut repos = c.app.visible();
    if let Some(r) = p.repo.as_ref().filter(|r| !r.is_empty()) {
        repos.retain(|x| x == r);
    }
    (now_ms() - (hours * 3_600_000.0) as i64, repos)
}

async fn stats(State(c): State<Ctx>, Query(p): Query<StatsQ>) -> Response {
    let (since, repos) = window(&c, &p);
    let app = c.app.clone();
    let limit = p.limit.unwrap_or(15);
    match tokio::task::spawn_blocking(move || app.activity.stats(since, now_ms() + 1, &repos, limit)).await {
        Ok(Ok(s)) => {
            let n = &c.app.recorder.counters;
            let mut v = serde_json::to_value(s).unwrap_or_default();
            v["recorder"] = json!({"recorded": n.recorded.load(Ordering::Relaxed), "dropped": n.dropped.load(Ordering::Relaxed),
                "failed": n.failed.load(Ordering::Relaxed)});
            Json(v).into_response()
        }
        Ok(Err(e)) => err(StatusCode::INTERNAL_SERVER_ERROR, e),
        Err(e) => err(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn hot(State(c): State<Ctx>, Query(p): Query<StatsQ>) -> Response {
    let (since, repos) = window(&c, &p);
    let app = c.app.clone();
    let (min, limit) = (p.min_calls.unwrap_or(3), p.limit.unwrap_or(50));
    match tokio::task::spawn_blocking(move || app.activity.hot(since, &repos, min, limit)).await {
        Ok(Ok(h)) => Json(h).into_response(),
        Ok(Err(e)) => err(StatusCode::INTERNAL_SERVER_ERROR, e),
        Err(e) => err(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn readyz(State(c): State<Ctx>) -> Response {
    match c.app.store.galaxies() {
        Ok(_) => "ok".into_response(),
        Err(e) => (StatusCode::SERVICE_UNAVAILABLE, format!("kg.db unavailable: {e}")).into_response(),
    }
}

/// Prometheus text. No metric carries a repository or a path: /metrics skips the Host check.
async fn metrics(State(c): State<Ctx>) -> Response {
    let m = &c.app.metrics;
    let n = &c.app.recorder.counters;
    let s = c.app.status();
    let l = |x: &std::sync::atomic::AtomicU64| x.load(Ordering::Relaxed);
    let body = format!(
        "# TYPE kg_builds_total counter\nkg_builds_total {}\n\
         # TYPE kg_build_failures_total counter\nkg_build_failures_total {}\n\
         # TYPE kg_build_milliseconds_total counter\nkg_build_milliseconds_total {}\n\
         # TYPE kg_mcp_events_total counter\nkg_mcp_events_total{{result=\"shown\"}} {}\nkg_mcp_events_total{{result=\"hidden\"}} {}\n\
         kg_mcp_events_total{{result=\"throttled\"}} {}\nkg_mcp_events_total{{result=\"invalid\"}} {}\n\
         # TYPE kg_index_events_total counter\nkg_index_events_total {}\n\
         # TYPE kg_activity_total counter\nkg_activity_total{{result=\"recorded\"}} {}\nkg_activity_total{{result=\"dropped\"}} {}\n\
         kg_activity_total{{result=\"failed\"}} {}\n\
         # TYPE kg_sse_clients gauge\nkg_sse_clients {}\n\
         # TYPE kg_http_requests_total counter\nkg_http_requests_total {}\n\
         # TYPE kg_searches_total counter\nkg_searches_total {}\n# TYPE kg_asks_total counter\nkg_asks_total {}\n\
         # TYPE kg_up gauge\nkg_up{{dependency=\"nats\"}} {}\nkg_up{{dependency=\"db\"}} {}\nkg_up{{dependency=\"mcp\"}} {}\n",
        l(&m.builds),
        l(&m.build_failures),
        l(&m.build_ms_total),
        l(&m.mcp_events),
        l(&m.mcp_events_hidden),
        l(&m.mcp_events_throttled),
        l(&m.mcp_events_invalid),
        l(&m.index_events),
        n.recorded.load(Ordering::Relaxed),
        n.dropped.load(Ordering::Relaxed),
        n.failed.load(Ordering::Relaxed),
        m.sse_clients.load(Ordering::Relaxed),
        l(&m.http_requests),
        l(&m.searches),
        l(&m.asks),
        u8::from(s.nats),
        u8::from(s.db),
        u8::from(s.mcp),
    );
    ([(header::CONTENT_TYPE, "text/plain; version=0.0.4")], body).into_response()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bridges_of_a_hidden_repository_are_dropped() {
        let blob = crate::store::gzip(br#"[["cart","a.cs","ads","b.java",2],["cart","a.cs","secret","c.go",1]]"#);
        let visible = ["ads".to_string(), "cart".to_string()].into_iter().collect();
        let rows = visible_bridges(&blob, &visible).unwrap();
        assert_eq!(rows, json!([["cart", "a.cs", "ads", "b.java", 2]]));
        assert!(visible_bridges(b"not gzip", &visible).is_none());
    }

    #[test]
    fn host_without_port() {
        assert_eq!(host_of("127.0.0.1:8090"), "127.0.0.1");
        assert_eq!(host_of("LocalHost"), "localhost");
        assert_eq!(host_of("[::1]:8090"), "[::1]");
        assert_eq!(host_of("evil.example:80"), "evil.example");
    }

    #[test]
    fn cookies_and_tokens() {
        let mut h = HeaderMap::new();
        h.insert(header::COOKIE, HeaderValue::from_static("a=1; kg_session=abc; b=2"));
        assert_eq!(cookie_value(&h).as_deref(), Some("abc"));
        assert_ne!(token_hash("x"), token_hash("y"));
        assert!(same("abc", "abc") && !same("abc", "abd") && !same("abc", "ab"));
    }
}

#[cfg(test)]
mod routes {
    use super::*;
    use axum::http::Request as HttpRequest;
    use http_body_util::BodyExt;
    use tower::ServiceExt;

    fn app(dir: &std::path::Path, ui_token: Option<&str>) -> (Router, Arc<App>) {
        let mut cfg = crate::config::Config::default();
        cfg.build.db_path = dir.join("kg.db").to_string_lossy().into();
        cfg.activity.db_path = dir.join("a.db").to_string_lossy().into();
        cfg.ragnar.mcp_token_env = "KG_TEST_NO_SUCH_VARIABLE".into();
        cfg.server.ui_token_env = "KG_TEST_NO_SUCH_VARIABLE".into();
        let (mut app, _jobs) = crate::make_app(cfg).unwrap();
        let a = Arc::get_mut(&mut app).unwrap();
        a.ui_token_hash = ui_token.map(token_hash);
        *a.visible.write().unwrap() = Some(vec!["cartrepo".into()]);
        let (_tx, rx) = watch::channel(false);
        (router(app.clone(), rx), app)
    }

    async fn call(
        r: &Router,
        method: &str,
        uri: &str,
        host: &str,
        headers: &[(&str, &str)],
        body: &str,
    ) -> (StatusCode, HeaderMap, String) {
        let mut b = HttpRequest::builder().method(method).uri(uri).header("host", host);
        for (k, v) in headers {
            b = b.header(*k, *v);
        }
        let resp = r.clone().oneshot(b.body(Body::from(body.to_string())).unwrap()).await.unwrap();
        let (parts, body) = resp.into_parts();
        let bytes = body.collect().await.unwrap().to_bytes();
        (parts.status, parts.headers, String::from_utf8_lossy(&bytes).into_owned())
    }

    #[tokio::test]
    async fn host_check_and_operation_routes() {
        let dir = tempfile::tempdir().unwrap();
        let (r, _) = app(dir.path(), None);
        assert_eq!(call(&r, "GET", "/api/universe", "evil.example", &[], "").await.0, StatusCode::BAD_REQUEST);
        assert_eq!(call(&r, "GET", "/", "evil.example:8090", &[], "").await.0, StatusCode::BAD_REQUEST);
        assert_eq!(call(&r, "GET", "/api/universe", "127.0.0.1:8090", &[], "").await.0, StatusCode::OK);
        assert_eq!(call(&r, "GET", "/api/universe", "localhost", &[], "").await.0, StatusCode::OK);
        for path in ["/healthz", "/readyz", "/metrics"] {
            assert_eq!(call(&r, "GET", path, "10.0.0.7:8090", &[], "").await.0, StatusCode::OK, "{path}");
        }
        let (_, h, page) = call(&r, "GET", "/", "127.0.0.1", &[("origin", "http://evil")], "").await;
        assert!(page.contains("app.js"));
        assert!(h.get("access-control-allow-origin").is_none(), "no CORS");
        assert!(h.get("content-security-policy").is_some());
        let (_, _, metrics) = call(&r, "GET", "/metrics", "x", &[], "").await;
        assert!(metrics.contains("kg_up{dependency=\"nats\"}") && !metrics.contains("cartrepo"));
    }

    #[tokio::test]
    async fn ask_is_json_only_and_checks_tools_and_repositories() {
        let dir = tempfile::tempdir().unwrap();
        let (r, _) = app(dir.path(), None);
        let h = "127.0.0.1";
        assert_eq!(
            call(&r, "POST", "/api/ask", h, &[("content-type", "text/plain")], "{}").await.0,
            StatusCode::UNSUPPORTED_MEDIA_TYPE
        );
        let json = [("content-type", "application/json")];
        // without a kg MCP token the tab is off
        let (s, _, body) = call(&r, "POST", "/api/ask", h, &json, r#"{"tool":"search_code","args":{"query":"x"}}"#).await;
        assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE, "{body}");
        assert_eq!(call(&r, "POST", "/api/ask", h, &json, "not json").await.0, StatusCode::BAD_REQUEST);
    }

    #[tokio::test]
    async fn hidden_galaxies_and_search_validation() {
        let dir = tempfile::tempdir().unwrap();
        let (r, _) = app(dir.path(), None);
        let h = "127.0.0.1";
        assert_eq!(call(&r, "GET", "/api/galaxy/secret", h, &[], "").await.0, StatusCode::NOT_FOUND);
        assert_eq!(call(&r, "GET", "/api/galaxy/cartrepo", h, &[], "").await.0, StatusCode::NOT_FOUND, "not built yet");
        assert_eq!(call(&r, "GET", "/api/search?q=ab", h, &[], "").await.0, StatusCode::BAD_REQUEST);
        assert_eq!(call(&r, "GET", "/api/search?q=abc&kind=nope", h, &[], "").await.0, StatusCode::BAD_REQUEST);
        assert_eq!(call(&r, "GET", "/api/search?q=abc", h, &[], "").await.0, StatusCode::OK);
        assert_eq!(
            call(&r, "POST", "/login", h, &[("content-type", "application/json")], r#"{"token":"x"}"#).await.0,
            StatusCode::NOT_FOUND
        );
    }

    #[tokio::test]
    async fn a_ui_token_puts_every_api_route_behind_a_cookie() {
        let dir = tempfile::tempdir().unwrap();
        let (r, _) = app(dir.path(), Some("s3cret"));
        let h = "127.0.0.1";
        assert_eq!(call(&r, "GET", "/api/universe", h, &[], "").await.0, StatusCode::UNAUTHORIZED);
        assert_eq!(call(&r, "GET", "/api/events", h, &[], "").await.0, StatusCode::UNAUTHORIZED);
        assert_eq!(call(&r, "GET", "/", h, &[], "").await.0, StatusCode::OK, "the page itself shows the login");
        let json = [("content-type", "application/json")];
        assert_eq!(call(&r, "POST", "/login", h, &json, r#"{"token":"nope"}"#).await.0, StatusCode::UNAUTHORIZED);
        let (s, headers, _) = call(&r, "POST", "/login", h, &json, r#"{"token":"s3cret"}"#).await;
        assert_eq!(s, StatusCode::OK);
        let cookie = headers.get("set-cookie").unwrap().to_str().unwrap().to_string();
        assert!(cookie.contains("HttpOnly") && cookie.contains("SameSite=Strict"));
        let value = cookie.split(';').next().unwrap().to_string();
        assert_eq!(call(&r, "GET", "/api/universe", h, &[("cookie", &value)], "").await.0, StatusCode::OK);
        assert_eq!(call(&r, "GET", "/api/universe", h, &[("cookie", "kg_session=forged")], "").await.0, StatusCode::UNAUTHORIZED);
    }
}
