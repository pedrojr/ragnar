//! activity.db: every MCP call kg hears on NATS, with the places it touched, and the statistics of the
//! most used areas (candidates for a cache in front of the MCP server).
//!
//! Recording never slows anything down. The MCP server only publishes to NATS and never waits for kg;
//! inside kg, the NATS reader hands each call to a bounded queue and goes on. One writer thread gathers
//! what arrived during `batch_ms` and writes it in one transaction. When the queue is full, new calls are
//! dropped and counted (kg_activity_total{result="dropped"}).

use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, SyncSender, TrySendError, sync_channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::Result;
use rusqlite::{Connection, params};
use serde::Serialize;

use crate::source::system_of;

const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS call (
  id integer PRIMARY KEY, ts integer NOT NULL, repo text NOT NULL, tool text NOT NULL, client text NOT NULL,
  ms integer NOT NULL, nodes integer NOT NULL, truncated integer NOT NULL
);
CREATE INDEX IF NOT EXISTS call_ts ON call (ts);
CREATE INDEX IF NOT EXISTS call_tool_ms ON call (tool, ms);
CREATE TABLE IF NOT EXISTS touch (
  call integer NOT NULL, ts integer NOT NULL, repo text NOT NULL, path text NOT NULL, folder text NOT NULL,
  symbol text, step text NOT NULL
);
CREATE INDEX IF NOT EXISTS touch_ts ON touch (ts);
CREATE INDEX IF NOT EXISTS touch_call ON touch (call);
";

#[derive(Debug, Clone, PartialEq)]
pub struct Touch {
    pub path: String,
    pub symbol: Option<String>,
    pub step: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Call {
    /// Milliseconds since 1970, when kg received the message.
    pub ts: i64,
    pub repo: String,
    pub tool: String,
    pub client: String,
    pub ms: i64,
    pub truncated: bool,
    pub nodes: Vec<Touch>,
}

#[derive(Default)]
pub struct Counters {
    pub recorded: AtomicU64,
    pub dropped: AtomicU64,
    pub failed: AtomicU64,
}

pub struct Recorder {
    tx: SyncSender<Call>,
    pub counters: Arc<Counters>,
}

impl Recorder {
    /// Queues a call. Never blocks: a full queue drops it and counts.
    pub fn record(&self, call: Call) {
        match self.tx.try_send(call) {
            Ok(()) => {}
            Err(TrySendError::Full(_)) | Err(TrySendError::Disconnected(_)) => {
                self.counters.dropped.fetch_add(1, Ordering::Relaxed);
            }
        }
    }
}

pub struct Activity {
    read: Mutex<Connection>,
    depth: usize,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Count {
    pub key: String,
    pub calls: i64,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Area {
    pub repo: String,
    pub path: String,
    pub hits: i64,
    pub calls: i64,
    pub clients: i64,
    pub tools: String,
}

#[derive(Debug, Serialize)]
pub struct ToolTime {
    pub tool: String,
    pub calls: i64,
    pub avg_ms: f64,
    pub p95_ms: i64,
}

#[derive(Debug, Serialize)]
pub struct Stats {
    pub since: i64,
    pub until: i64,
    pub calls: i64,
    pub by_repo: Vec<Count>,
    pub by_tool: Vec<ToolTime>,
    pub by_client: Vec<Count>,
    pub top_files: Vec<Area>,
    pub top_folders: Vec<Area>,
    pub top_symbols: Vec<Area>,
    /// Calls per hour, oldest first: [hour start in ms, calls].
    pub hourly: Vec<[i64; 2]>,
}

#[derive(Debug, Serialize)]
pub struct Hot {
    pub since: i64,
    pub min_calls: i64,
    /// Files read by many calls: their chunks are worth keeping warm.
    pub files: Vec<Area>,
    /// Folders with most traffic: a cache for search_code with path_prefix there pays off first.
    pub folders: Vec<Area>,
}

fn open(path: &Path) -> Result<Connection> {
    if let Some(dir) = path.parent()
        && !dir.as_os_str().is_empty()
    {
        std::fs::create_dir_all(dir)?;
    }
    let c = Connection::open(path)?;
    c.pragma_update(None, "journal_mode", "WAL")?;
    c.pragma_update(None, "synchronous", "NORMAL")?;
    c.busy_timeout(Duration::from_secs(5))?;
    c.execute_batch(SCHEMA)?;
    Ok(c)
}

pub fn now_ms() -> i64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis() as i64).unwrap_or(0)
}

/// Opens activity.db and starts its writer thread. `memory`: a shared in-memory database, for tests.
pub fn start(path: &Path, queue: usize, batch: Duration, retention_days: u32, depth: usize) -> Result<(Recorder, Activity)> {
    let writer = open(path)?;
    let read = open(path)?;
    let (tx, rx) = sync_channel(queue);
    let counters = Arc::new(Counters::default());
    let c2 = counters.clone();
    std::thread::Builder::new()
        .name("kg-activity".into())
        .spawn(move || write_loop(writer, rx, batch, retention_days, depth, c2))?;
    Ok((Recorder { tx, counters }, Activity { read: Mutex::new(read), depth }))
}

fn write_loop(mut c: Connection, rx: Receiver<Call>, batch: Duration, retention_days: u32, depth: usize, n: Arc<Counters>) {
    let mut last_prune = Instant::now() - Duration::from_secs(3600);
    while let Ok(first) = rx.recv() {
        let mut calls = vec![first];
        let deadline = Instant::now() + batch;
        while calls.len() < 2000 {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            match rx.recv_timeout(left) {
                Ok(x) => calls.push(x),
                Err(_) => break,
            }
        }
        match write_batch(&mut c, &calls, depth) {
            Ok(()) => {
                n.recorded.fetch_add(calls.len() as u64, Ordering::Relaxed);
            }
            Err(e) => {
                n.failed.fetch_add(calls.len() as u64, Ordering::Relaxed);
                tracing::warn!("activity.db: {} calls not recorded: {e}", calls.len());
            }
        }
        if last_prune.elapsed() > Duration::from_secs(3600) {
            last_prune = Instant::now();
            if let Err(e) = prune(&c, now_ms() - i64::from(retention_days) * 86_400_000) {
                tracing::warn!("activity.db: pruning failed: {e}");
            }
        }
    }
}

fn write_batch(c: &mut Connection, calls: &[Call], depth: usize) -> Result<()> {
    let tx = c.transaction()?;
    {
        let mut call =
            tx.prepare("INSERT INTO call (ts, repo, tool, client, ms, nodes, truncated) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)")?;
        let mut touch =
            tx.prepare("INSERT INTO touch (call, ts, repo, path, folder, symbol, step) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)")?;
        for x in calls {
            call.execute(params![x.ts, x.repo, x.tool, x.client, x.ms, x.nodes.len() as i64, x.truncated])?;
            let id = tx.last_insert_rowid();
            for t in &x.nodes {
                touch.execute(params![id, x.ts, x.repo, t.path, system_of(&t.path, depth), t.symbol, t.step])?;
            }
        }
    }
    tx.commit()?;
    Ok(())
}

fn prune(c: &Connection, before: i64) -> Result<()> {
    c.execute("DELETE FROM touch WHERE ts < ?1", [before])?;
    c.execute("DELETE FROM call WHERE ts < ?1", [before])?;
    Ok(())
}

/// SQL list of repositories for an IN clause, as bound placeholders starting at ?3.
fn repo_list(repos: &[String]) -> String {
    (0..repos.len()).map(|i| format!("?{}", i + 3)).collect::<Vec<_>>().join(", ")
}

impl Activity {
    fn lock(&self) -> std::sync::MutexGuard<'_, Connection> {
        self.read.lock().unwrap_or_else(|p| p.into_inner())
    }

    pub fn depth(&self) -> usize {
        self.depth
    }

    /// Statistics of [since, until) over the visible repositories.
    pub fn stats(&self, since: i64, until: i64, repos: &[String], limit: usize) -> Result<Stats> {
        let c = self.lock();
        let inr = repo_list(repos);
        let mut base: Vec<rusqlite::types::Value> = vec![since.into(), until.into()];
        base.extend(repos.iter().map(|r| rusqlite::types::Value::from(r.clone())));
        let limit = limit.clamp(1, 500) as i64;
        let calls_where = format!("ts >= ?1 AND ts < ?2 AND repo IN ({inr})");
        if repos.is_empty() {
            return Ok(Stats {
                since,
                until,
                calls: 0,
                by_repo: vec![],
                by_tool: vec![],
                by_client: vec![],
                top_files: vec![],
                top_folders: vec![],
                top_symbols: vec![],
                hourly: vec![],
            });
        }
        let p = rusqlite::params_from_iter(base.iter());
        let calls: i64 = c.query_row(&format!("SELECT count(*) FROM call WHERE {calls_where}"), p, |r| r.get(0))?;
        let count = |col: &str| -> Result<Vec<Count>> {
            let mut st = c.prepare(&format!(
                "SELECT {col}, count(*) FROM call WHERE {calls_where} GROUP BY {col} ORDER BY count(*) DESC, {col} LIMIT {limit}"
            ))?;
            Ok(st
                .query_map(rusqlite::params_from_iter(base.iter()), |r| Ok(Count { key: r.get(0)?, calls: r.get(1)? }))?
                .collect::<rusqlite::Result<Vec<_>>>()?)
        };
        let by_repo = count("repo")?;
        let by_client = count("client")?;
        // count and average in SQL; the p95 reads one row per tool instead of loading every time of the window
        let mut by_tool = Vec::new();
        {
            let mut st = c.prepare(&format!("SELECT tool, count(*), avg(ms) FROM call WHERE {calls_where} GROUP BY tool"))?;
            let tools = st
                .query_map(rusqlite::params_from_iter(base.iter()), |r| {
                    Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?, r.get::<_, f64>(2)?))
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            let n_tool = base.len() + 1;
            let mut p95 = c.prepare(&format!(
                "SELECT ms FROM call WHERE {calls_where} AND tool = ?{n_tool} ORDER BY ms LIMIT 1 OFFSET ?{}",
                n_tool + 1
            ))?;
            for (tool, n, avg) in tools {
                let offset = ((n as f64 * 0.95).ceil() as i64 - 1).clamp(0, n - 1);
                let mut args = base.to_vec();
                args.push(tool.clone().into());
                args.push(offset.into());
                let p = p95.query_row(rusqlite::params_from_iter(args.iter()), |r| r.get::<_, i64>(0))?;
                by_tool.push(ToolTime { tool, calls: n, avg_ms: (avg * 10.0).round() / 10.0, p95_ms: p });
            }
        }
        by_tool.sort_by(|a, b| b.calls.cmp(&a.calls).then(a.tool.cmp(&b.tool)));
        let top_files = self.areas(&c, "t.path", &base, &inr, limit, 1)?;
        let top_folders = self.areas(&c, "t.folder", &base, &inr, limit, 1)?;
        let top_symbols = {
            let mut st = c.prepare(&format!(
                "SELECT t.repo, t.symbol, count(*), count(DISTINCT t.call), count(DISTINCT c.client), group_concat(DISTINCT c.tool)
                   FROM touch t JOIN call c ON c.id = t.call
                  WHERE t.ts >= ?1 AND t.ts < ?2 AND t.repo IN ({inr}) AND t.symbol IS NOT NULL AND t.symbol <> ''
                  GROUP BY t.repo, t.symbol ORDER BY count(DISTINCT t.call) DESC, count(*) DESC LIMIT {limit}"
            ))?;
            st.query_map(rusqlite::params_from_iter(base.iter()), area_row)?.collect::<rusqlite::Result<Vec<_>>>()?
        };
        let mut hourly = Vec::new();
        {
            let mut st = c.prepare(&format!(
                "SELECT (ts / 3600000) * 3600000 AS h, count(*) FROM call WHERE {calls_where} GROUP BY h ORDER BY h"
            ))?;
            for r in st.query_map(rusqlite::params_from_iter(base.iter()), |r| Ok([r.get::<_, i64>(0)?, r.get::<_, i64>(1)?]))? {
                hourly.push(r?);
            }
        }
        Ok(Stats { since, until, calls, by_repo, by_tool, by_client, top_files, top_folders, top_symbols, hourly })
    }

    fn areas(
        &self,
        c: &Connection,
        col: &str,
        base: &[rusqlite::types::Value],
        inr: &str,
        limit: i64,
        min: i64,
    ) -> Result<Vec<Area>> {
        let mut st = c.prepare(&format!(
            "SELECT t.repo, {col}, count(*), count(DISTINCT t.call), count(DISTINCT c.client), group_concat(DISTINCT c.tool)
               FROM touch t JOIN call c ON c.id = t.call
              WHERE t.ts >= ?1 AND t.ts < ?2 AND t.repo IN ({inr})
              GROUP BY t.repo, {col} HAVING count(DISTINCT t.call) >= {min}
              ORDER BY count(DISTINCT t.call) DESC, count(*) DESC, {col} LIMIT {limit}"
        ))?;
        Ok(st.query_map(rusqlite::params_from_iter(base.iter()), area_row)?.collect::<rusqlite::Result<Vec<_>>>()?)
    }

    /// The areas read by at least `min_calls` calls since `since`: what a cache in front of the MCP would serve.
    pub fn hot(&self, since: i64, repos: &[String], min_calls: i64, limit: usize) -> Result<Hot> {
        let c = self.lock();
        if repos.is_empty() {
            return Ok(Hot { since, min_calls, files: vec![], folders: vec![] });
        }
        let inr = repo_list(repos);
        let mut base: Vec<rusqlite::types::Value> = vec![since.into(), (now_ms() + 1).into()];
        base.extend(repos.iter().map(|r| rusqlite::types::Value::from(r.clone())));
        let limit = limit.clamp(1, 1000) as i64;
        let min = min_calls.max(1);
        let files = self.areas(&c, "t.path", &base, &inr, limit, min)?;
        let folders = self.areas(&c, "t.folder", &base, &inr, limit, min)?;
        Ok(Hot { since, min_calls: min, files, folders })
    }
}

fn area_row(r: &rusqlite::Row) -> rusqlite::Result<Area> {
    Ok(Area {
        repo: r.get(0)?,
        path: r.get(1)?,
        hits: r.get(2)?,
        calls: r.get(3)?,
        clients: r.get(4)?,
        tools: r.get::<_, Option<String>>(5)?.unwrap_or_default(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn call(ts: i64, repo: &str, tool: &str, client: &str, ms: i64, paths: &[&str]) -> Call {
        Call {
            ts,
            repo: repo.into(),
            tool: tool.into(),
            client: client.into(),
            ms,
            truncated: false,
            nodes: paths
                .iter()
                .map(|p| Touch { path: p.to_string(), symbol: Some(format!("{p}#f")), step: "hit".into() })
                .collect(),
        }
    }

    fn wait_recorded(r: &Recorder, n: u64) {
        let t0 = Instant::now();
        while r.counters.recorded.load(Ordering::Relaxed) < n {
            assert!(t0.elapsed() < Duration::from_secs(5), "writer did not catch up");
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    #[test]
    fn p95_is_the_95th_of_100_calls_of_visible_repositories() {
        let dir = tempfile::tempdir().unwrap();
        let (rec, act) = start(&dir.path().join("a.db"), 1000, Duration::from_millis(20), 30, 2).unwrap();
        let t = now_ms();
        for ms in (1..=100).rev() {
            rec.record(call(t, "cart", "search_code", "claude", ms, &["a.cs"]));
        }
        rec.record(call(t, "secret", "search_code", "claude", 9999, &["x.go"]));
        wait_recorded(&rec, 101);
        let s = act.stats(t - 1000, t + 1000, &["cart".to_string()], 10).unwrap();
        let st = &s.by_tool[0];
        assert_eq!((st.calls, st.avg_ms, st.p95_ms), (100, 50.5, 95));
    }

    #[test]
    fn records_in_batches_and_ranks_the_busiest_areas() {
        let dir = tempfile::tempdir().unwrap();
        let (rec, act) = start(&dir.path().join("a.db"), 100, Duration::from_millis(20), 30, 2).unwrap();
        let t = now_ms();
        rec.record(call(t, "cart", "search_code", "claude", 10, &["src/cart/a.cs", "src/cart/b.cs"]));
        rec.record(call(t, "cart", "search_code", "codex", 30, &["src/cart/a.cs"]));
        rec.record(call(t, "cart", "find_symbol", "claude", 5, &["src/cart/a.cs"]));
        rec.record(call(t, "shop", "read_code", "claude", 7, &["main.go"]));
        rec.record(call(t, "secret", "read_code", "claude", 7, &["x.go"]));
        wait_recorded(&rec, 5);
        let repos = vec!["cart".to_string(), "shop".to_string()];
        let s = act.stats(t - 1000, t + 1000, &repos, 10).unwrap();
        assert_eq!(s.calls, 4, "the hidden repository is left out");
        assert_eq!(s.by_repo[0], Count { key: "cart".into(), calls: 3 });
        assert_eq!(s.top_files[0].path, "src/cart/a.cs");
        assert_eq!((s.top_files[0].calls, s.top_files[0].clients), (3, 2));
        assert_eq!(s.top_folders[0].path, "src/cart");
        let st = s.by_tool.iter().find(|x| x.tool == "search_code").unwrap();
        assert_eq!((st.calls, st.avg_ms, st.p95_ms), (2, 20.0, 30));
        assert_eq!(s.hourly.iter().map(|h| h[1]).sum::<i64>(), 4);
        let hot = act.hot(t - 1000, &repos, 2, 10).unwrap();
        assert_eq!(hot.files.len(), 1);
        assert_eq!(hot.files[0].path, "src/cart/a.cs");
        assert!(act.stats(t - 1000, t + 1000, &[], 10).unwrap().top_files.is_empty());
    }

    #[test]
    fn a_full_queue_drops_instead_of_blocking() {
        let dir = tempfile::tempdir().unwrap();
        let (rec, _act) = start(&dir.path().join("a.db"), 1, Duration::from_millis(200), 30, 2).unwrap();
        let t0 = Instant::now();
        for i in 0..500 {
            rec.record(call(now_ms(), "cart", "search_code", "c", i, &["a"]));
        }
        assert!(t0.elapsed() < Duration::from_millis(200), "record must never wait");
        assert!(rec.counters.dropped.load(Ordering::Relaxed) > 0);
    }

    #[test]
    fn prune_keeps_the_retention_window() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("a.db");
        let (rec, act) = start(&path, 100, Duration::from_millis(10), 30, 2).unwrap();
        let t = now_ms();
        rec.record(call(t - 40 * 86_400_000, "cart", "search_code", "c", 1, &["old"]));
        rec.record(call(t, "cart", "search_code", "c", 1, &["new"]));
        wait_recorded(&rec, 2);
        prune(&open(&path).unwrap(), t - 30 * 86_400_000).unwrap();
        let s = act.stats(0, t + 1, &["cart".to_string()], 10).unwrap();
        assert_eq!(s.calls, 1);
        assert_eq!(s.top_files[0].path, "new");
    }
}
