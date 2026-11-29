//! kg: the ragnar index drawn as a universe, with the MCP calls shown live.

pub mod activity;
pub mod api;
pub mod app;
pub mod builder;
pub mod config;
pub mod events;
pub mod families;
pub mod mcp;
pub mod model;
pub mod source;
pub mod store;

use std::collections::VecDeque;
use std::path::Path;
use std::sync::{Arc, Mutex, RwLock};
use std::time::Duration;

use anyhow::{Context, Result};
use tokio::sync::{broadcast, mpsc, watch};

use crate::app::{App, Job, Metrics, Status};
use crate::config::{Config, env_map, secret};

/// Opens kg.db and activity.db and makes the shared state, with the receiving end of the builder's jobs.
pub fn make_app(cfg: Config) -> Result<(Arc<App>, mpsc::UnboundedReceiver<Job>)> {
    let env = env_map();
    let store =
        store::Store::open(Path::new(&cfg.build.db_path)).with_context(|| format!("cannot open {}", cfg.build.db_path))?;
    let (recorder, activity) = activity::start(
        Path::new(&cfg.activity.db_path),
        cfg.activity.queue,
        Duration::from_millis(cfg.activity.batch_ms),
        cfg.activity.retention_days,
        cfg.build.system_depth,
    )
    .with_context(|| format!("cannot open {}", cfg.activity.db_path))?;
    let mcp = mcp::Client::new(&cfg.ragnar.mcp_url, secret(&env, &cfg.ragnar.mcp_token_env))?;
    let (push, _) = broadcast::channel(4096);
    let (jobs, rx) = mpsc::unbounded_channel();
    let ui_token_hash = secret(&env, &cfg.server.ui_token_env).map(|t| api::token_hash(&t));
    // the last ACL list, so the graph serves right away after a restart even with the MCP server down
    let visible = store
        .meta("acl")?
        .and_then(|s| serde_json::from_str::<Vec<String>>(&s).ok())
        .map(|list| builder::filter_visible(&list, &cfg.ragnar.repos));
    let app = App {
        cfg,
        store,
        activity,
        recorder,
        mcp,
        visible: RwLock::new(visible),
        push,
        jobs,
        recent: Mutex::new(VecDeque::new()),
        status: RwLock::new(Status::default()),
        metrics: Metrics::default(),
        ui_token_hash,
    };
    Ok((Arc::new(app), rx))
}

pub async fn serve(cfg: Config) -> Result<()> {
    let addr = format!("{}:{}", cfg.server.host, cfg.server.port);
    if !matches!(cfg.server.host.as_str(), "127.0.0.1" | "localhost" | "::1")
        && secret(&env_map(), &cfg.server.ui_token_env).is_none()
    {
        tracing::warn!("listening on {addr} without {}: anyone who reaches the port reads the index", cfg.server.ui_token_env);
    }
    let (app, jobs) = make_app(cfg)?;
    if !app.mcp.configured() {
        tracing::warn!("{} is not set: every indexed repository is shown and the MCP tab is off", app.cfg.ragnar.mcp_token_env);
    }
    let (stop_tx, stop_rx) = watch::channel(false);
    tokio::spawn(builder::run(app.clone(), jobs));
    tokio::spawn(events::run(app.clone()));
    let listener = tokio::net::TcpListener::bind(&addr).await.with_context(|| format!("cannot listen on {addr}"))?;
    tracing::info!("kg {} at http://{addr}", env!("CARGO_PKG_VERSION"));
    let router = api::router(app.clone(), stop_rx);
    axum::serve(listener, router)
        .with_graceful_shutdown(async move {
            shutdown_signal().await;
            // an open tab keeps its event stream alive: end the streams so the server stops in seconds
            let _ = stop_tx.send(true);
            // wakes the streams so they see the flag and end; the browsers reconnect to the next process
            let _ = app.push.send(app::Push { event: "status", data: "{}".into() });
        })
        .await?;
    Ok(())
}

async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let term = async {
        if let Ok(mut s) = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            s.recv().await;
        }
    };
    #[cfg(not(unix))]
    let term = std::future::pending::<()>();
    tokio::select! { _ = ctrl_c => {}, _ = term => {} }
}
