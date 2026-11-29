//! NATS: the MCP server's graph access events (ragnar.mcp.>) and the indexer's index events (ragnar.index).
//!
//! An MCP event goes to the browsers at once and to activity.db through a queue. Events of repositories
//! outside the kg token's ACL are dropped, so a browser never learns about them.

use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

use futures::StreamExt;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::activity::{Call, Touch, now_ms};
use crate::app::{App, Job};
use crate::config::{env_map, secret};

#[derive(Debug, Deserialize)]
pub struct McpNode {
    pub path: String,
    pub step: String,
    pub start_line: Option<i64>,
    pub end_line: Option<i64>,
    pub symbol: Option<String>,
    pub target: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct McpEvent {
    pub schema: i64,
    pub tool: String,
    pub client: String,
    pub ms: i64,
    pub repo: String,
    pub nodes: Vec<McpNode>,
    #[serde(default)]
    pub truncated: bool,
}

#[derive(Debug, Deserialize, PartialEq)]
pub struct IndexEvent {
    pub schema: i64,
    pub repo: Option<String>,
    pub lsn: Option<String>,
    pub mode: String,
}

/// Throttle: at most `max` MCP events per second go through; the rest are dropped and counted.
pub struct Throttle {
    max: u32,
    window: Instant,
    seen: u32,
}

impl Throttle {
    pub fn new(max: u32) -> Self {
        Self { max, window: Instant::now(), seen: 0 }
    }

    pub fn allow(&mut self) -> bool {
        if self.window.elapsed() >= Duration::from_secs(1) {
            self.window = Instant::now();
            self.seen = 0;
        }
        self.seen += 1;
        self.seen <= self.max
    }
}

/// What the browser receives for one MCP event.
pub fn browser_payload(e: &McpEvent, own_client: &str) -> Value {
    json!({
        "ts": now_ms(),
        "tool": e.tool,
        "client": e.client,
        "own": e.client == own_client,
        "ms": e.ms,
        "repo": e.repo,
        "truncated": e.truncated,
        "nodes": e.nodes.iter().map(|n| json!({
            "path": n.path, "step": n.step, "start_line": n.start_line, "end_line": n.end_line,
            "symbol": n.symbol, "target": n.target,
        })).collect::<Vec<_>>(),
    })
}

pub fn handle_mcp(app: &App, throttle: &mut Throttle, payload: &[u8]) {
    let e: McpEvent = match serde_json::from_slice(payload) {
        Ok(e) => e,
        Err(_) => return App::inc(&app.metrics.mcp_events_invalid),
    };
    if e.schema != 1 {
        return App::inc(&app.metrics.mcp_events_invalid);
    }
    if !app.is_visible(&e.repo) {
        return App::inc(&app.metrics.mcp_events_hidden);
    }
    if !throttle.allow() {
        return App::inc(&app.metrics.mcp_events_throttled);
    }
    App::inc(&app.metrics.mcp_events);
    let item = browser_payload(&e, &app.cfg.ragnar.mcp_client_name);
    app.recorder.record(Call {
        ts: item["ts"].as_i64().unwrap_or_else(now_ms),
        repo: e.repo.clone(),
        tool: e.tool.clone(),
        client: e.client.clone(),
        ms: e.ms,
        truncated: e.truncated,
        nodes: e.nodes.iter().map(|n| Touch { path: n.path.clone(), symbol: n.symbol.clone(), step: n.step.clone() }).collect(),
    });
    app.send("mcp", &item);
    app.remember(item);
}

pub fn index_job(e: &IndexEvent) -> Option<Job> {
    if e.schema != 1 {
        return None;
    }
    match (e.mode.as_str(), &e.repo) {
        ("link", _) => Some(Job::Bridges { lsn: e.lsn.clone() }),
        ("removed", Some(r)) => Some(Job::Remove { repo: r.clone() }),
        ("full" | "incremental", Some(r)) => Some(Job::Build { repo: r.clone(), lsn: e.lsn.clone() }),
        _ => None,
    }
}

fn handle_index(app: &App, payload: &[u8]) {
    let Ok(e) = serde_json::from_slice::<IndexEvent>(payload) else { return };
    App::inc(&app.metrics.index_events);
    if let Some(job) = index_job(&e) {
        let _ = app.jobs.send(job);
    }
}

async fn connect(app: &App) -> anyhow::Result<async_nats::Client> {
    let env = env_map();
    let ev = &app.cfg.events;
    let mut opts = async_nats::ConnectOptions::new().name("kg").connection_timeout(Duration::from_secs(5));
    if let (Some(u), Some(p)) = (secret(&env, &ev.user_env), secret(&env, &ev.password_env)) {
        opts = opts.user_and_password(u, p);
    } else if let Some(t) = secret(&env, &ev.token_env) {
        opts = opts.token(t);
    }
    Ok(opts.connect(ev.nats_url.as_str()).await?)
}

/// Runs for the life of the process: connects, subscribes, and reconnects when NATS goes away.
pub async fn run(app: Arc<App>) {
    let mut warned = false;
    loop {
        let client = match connect(&app).await {
            Ok(c) => c,
            Err(e) => {
                if !warned {
                    tracing::warn!(
                        "NATS at {} unreachable: {e}; retrying (the poller keeps the graph current)",
                        app.cfg.events.nats_url
                    );
                    warned = true;
                }
                app.set_status(|s| s.nats = false);
                tokio::time::sleep(Duration::from_secs(5)).await;
                continue;
            }
        };
        warned = false;
        let prefix = &app.cfg.events.index_subject_prefix;
        let subs = (
            client.subscribe(app.cfg.events.mcp_subject.clone()).await,
            client.subscribe(prefix.clone()).await,
            client.subscribe(format!("{prefix}.>")).await,
        );
        let (Ok(mut mcp), Ok(link), Ok(index)) = subs else {
            tracing::warn!("NATS subscribe failed; retrying");
            tokio::time::sleep(Duration::from_secs(5)).await;
            continue;
        };
        tracing::info!("listening on NATS {}", app.cfg.events.nats_url);
        app.set_status(|s| s.nats = true);
        let mut index = futures::stream::select(link, index);
        let mut throttle = Throttle::new(app.cfg.events.max_hits_per_second);
        let mut check = tokio::time::interval(Duration::from_secs(5));
        loop {
            tokio::select! {
                m = mcp.next() => match m {
                    Some(m) => handle_mcp(&app, &mut throttle, &m.payload),
                    None => break,
                },
                m = index.next() => match m {
                    Some(m) => handle_index(&app, &m.payload),
                    None => break,
                },
                _ = check.tick() => {
                    let up = client.connection_state() == async_nats::connection::State::Connected;
                    app.set_status(|s| s.nats = up);
                }
            }
        }
        app.set_status(|s| s.nats = false);
        let _ = app.metrics.mcp_events.load(Ordering::Relaxed);
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn index_events_become_jobs() {
        let ev = |s: &str| serde_json::from_str::<IndexEvent>(s).unwrap();
        assert_eq!(
            index_job(&ev(r#"{"schema":1,"repo":"cart","lsn":"0/1","mode":"full","files":3}"#)),
            Some(Job::Build { repo: "cart".into(), lsn: Some("0/1".into()) })
        );
        assert_eq!(
            index_job(&ev(r#"{"schema":1,"repo":"cart","lsn":null,"mode":"removed"}"#)),
            Some(Job::Remove { repo: "cart".into() })
        );
        assert_eq!(index_job(&ev(r#"{"schema":1,"lsn":"0/2","mode":"link"}"#)), Some(Job::Bridges { lsn: Some("0/2".into()) }));
        assert_eq!(index_job(&ev(r#"{"schema":2,"repo":"cart","mode":"full"}"#)), None);
        assert_eq!(index_job(&ev(r#"{"schema":1,"mode":"full"}"#)), None);
    }

    #[test]
    fn throttle_caps_each_second() {
        let mut t = Throttle::new(3);
        assert_eq!((0..5).filter(|_| t.allow()).count(), 3);
    }

    #[test]
    fn browser_payload_marks_own_calls() {
        let e: McpEvent = serde_json::from_str(
            r#"{"schema":1,"ts":"x","tool":"search_code","client":"kg","ms":4,"repo":"cart",
            "nodes":[{"path":"a.cs","step":"hit","start_line":1,"end_line":2}],"truncated":false}"#,
        )
        .unwrap();
        let p = browser_payload(&e, "kg");
        assert_eq!(p["own"], true);
        assert_eq!(p["nodes"][0]["path"], "a.cs");
        assert_eq!(browser_payload(&e, "other")["own"], false);
    }
}
