//! Shared state of one kg process.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicI64, AtomicU64, Ordering};
use std::sync::{Mutex, RwLock};

use serde::Serialize;
use serde_json::Value;
use tokio::sync::{broadcast, mpsc};

use crate::activity::{Activity, Recorder};
use crate::config::Config;
use crate::mcp;
use crate::store::Store;

/// A message for the browsers, sent over Server-Sent Events.
#[derive(Debug, Clone)]
pub struct Push {
    pub event: &'static str,
    pub data: String,
}

/// Work for the builder.
#[derive(Debug, Clone, PartialEq)]
pub enum Job {
    /// Rebuild a galaxy; lsn: wait until the replica replayed it.
    Build {
        repo: String,
        lsn: Option<String>,
    },
    Remove {
        repo: String,
    },
    /// The cross-repository edges changed (ragnar link).
    Bridges {
        lsn: Option<String>,
    },
}

#[derive(Debug, Clone, Default, Serialize, PartialEq)]
pub struct Status {
    pub nats: bool,
    pub db: bool,
    pub mcp: bool,
}

#[derive(Default)]
pub struct Metrics {
    pub builds: AtomicU64,
    pub build_failures: AtomicU64,
    pub build_ms_total: AtomicU64,
    pub mcp_events: AtomicU64,
    pub mcp_events_hidden: AtomicU64,
    pub mcp_events_throttled: AtomicU64,
    pub mcp_events_invalid: AtomicU64,
    pub index_events: AtomicU64,
    pub sse_clients: AtomicI64,
    pub http_requests: AtomicU64,
    pub searches: AtomicU64,
    pub asks: AtomicU64,
}

pub struct App {
    pub cfg: Config,
    pub store: Store,
    pub activity: Activity,
    pub recorder: Recorder,
    pub mcp: mcp::Client,
    /// Repositories the kg token may see, filtered by ragnar.repos. None until the first list_repos.
    pub visible: RwLock<Option<Vec<String>>>,
    pub push: broadcast::Sender<Push>,
    pub jobs: mpsc::UnboundedSender<Job>,
    pub recent: Mutex<VecDeque<Value>>,
    pub status: RwLock<Status>,
    pub metrics: Metrics,
    /// SHA-256 of KG_UI_TOKEN, when the UI is open to the network.
    pub ui_token_hash: Option<String>,
}

impl App {
    pub fn send(&self, event: &'static str, data: &impl Serialize) {
        if let Ok(data) = serde_json::to_string(data) {
            let _ = self.push.send(Push { event, data });
        }
    }

    pub fn visible(&self) -> Vec<String> {
        self.visible.read().unwrap_or_else(|p| p.into_inner()).clone().unwrap_or_default()
    }

    pub fn is_visible(&self, repo: &str) -> bool {
        self.visible.read().unwrap_or_else(|p| p.into_inner()).as_ref().is_some_and(|v| v.iter().any(|r| r == repo))
    }

    pub fn set_status(&self, f: impl FnOnce(&mut Status)) {
        let changed = {
            let mut s = self.status.write().unwrap_or_else(|p| p.into_inner());
            let before = s.clone();
            f(&mut s);
            (*s != before).then(|| s.clone())
        };
        if let Some(s) = changed {
            self.send("status", &s);
        }
    }

    pub fn status(&self) -> Status {
        self.status.read().unwrap_or_else(|p| p.into_inner()).clone()
    }

    pub fn remember(&self, item: Value) {
        let mut r = self.recent.lock().unwrap_or_else(|p| p.into_inner());
        r.push_front(item);
        while r.len() > self.cfg.activity.recent {
            r.pop_back();
        }
    }

    pub fn inc(c: &AtomicU64) {
        c.fetch_add(1, Ordering::Relaxed);
    }
}
