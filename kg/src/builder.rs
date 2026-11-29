//! When and what to rebuild: index events, a poller as a fallback, debounce, the replica's lag, and the
//! list of visible repositories.

use std::collections::{BTreeSet, HashMap};
use std::sync::Arc;
use std::time::{Duration, Instant};

use anyhow::{Context, Result};
use serde_json::json;
use tokio::sync::mpsc::UnboundedReceiver;
use tokio_postgres::Client;

use crate::app::{App, Job};
use crate::config::{env_map, glob_match, secret};
use crate::model::{State, xrefs_json};
use crate::source;

/// "16/B374D848" -> a number that orders like pg_lsn.
pub fn lsn_value(lsn: &str) -> Option<u64> {
    let (hi, lo) = lsn.split_once('/')?;
    Some((u64::from_str_radix(hi, 16).ok()? << 32) | u64::from_str_radix(lo, 16).ok()?)
}

/// The repositories kg shows: what list_repos returns for the kg token, filtered by ragnar.repos.
pub fn filter_visible(listed: &[String], globs: &[String]) -> Vec<String> {
    let mut v: Vec<String> = listed.iter().filter(|r| globs.iter().any(|g| glob_match(g, r))).cloned().collect();
    v.sort();
    v.dedup();
    v
}

struct Db {
    client: Option<Client>,
}

impl Db {
    async fn get(&mut self, app: &App) -> Result<&mut Client> {
        if self.client.as_ref().is_none_or(|c| c.is_closed()) {
            let dsn = secret(&env_map(), &app.cfg.ragnar.dsn_env)
                .with_context(|| format!("{} is not set: the DSN of the ragnar read replica", app.cfg.ragnar.dsn_env))?;
            self.client = Some(source::connect(&dsn).await?);
        }
        Ok(self.client.as_mut().expect("connected above"))
    }
}

/// Refreshes the visible repositories. With a kg MCP token, from list_repos (and kept in kg.db for when the
/// MCP server is down); without one, every indexed repository, which only suits a single-user local setup.
async fn refresh_visible(app: &App, indexed: &[String]) {
    let globs = &app.cfg.ragnar.repos;
    let listed = if app.mcp.configured() {
        match app.mcp.list_repos().await {
            Ok(list) => {
                app.set_status(|s| s.mcp = true);
                let _ = app.store.set_meta("acl", &serde_json::to_string(&list).unwrap_or_default());
                Some(list)
            }
            Err(e) => {
                app.set_status(|s| s.mcp = false);
                tracing::warn!("list_repos failed: {e:#}; keeping the last list");
                app.store.meta("acl").ok().flatten().and_then(|s| serde_json::from_str::<Vec<String>>(&s).ok())
            }
        }
    } else {
        Some(indexed.to_vec())
    };
    if let Some(list) = listed {
        let v = filter_visible(&list, globs);
        let mut cur = app.visible.write().unwrap_or_else(|p| p.into_inner());
        if cur.as_ref() != Some(&v) {
            tracing::info!("visible repositories: {}", v.join(", "));
            *cur = Some(v);
        }
    }
}

async fn build(app: &App, db: &mut Db, repo: &str, lsn: Option<&str>) -> Result<()> {
    let t0 = Instant::now();
    let client = db.get(app).await?;
    if let (Some(lsn), true) = (lsn, app.cfg.ragnar.wait_replica)
        && !source::wait_lsn(client, lsn, Duration::from_secs(60)).await?
    {
        tracing::warn!("{repo}: the replica did not reach {lsn} in 60 s; building from what it has");
    }
    let depth = app.cfg.build.system_depth;
    let g = match source::read_galaxy(client, repo, depth).await {
        Err(e) if source::retryable(&e) => {
            db.client = None;
            source::read_galaxy(db.get(app).await?, repo, depth).await?
        }
        other => other?,
    };
    let Some(g) = g else {
        remove(app, repo);
        return Ok(());
    };
    let files = g.files.len();
    let version = tokio::task::block_in_place(|| app.store.put_galaxy(&g))?;
    let row = app.store.galaxies()?.into_iter().find(|r| r.repo == repo);
    let ms = t0.elapsed().as_millis() as u64;
    App::inc(&app.metrics.builds);
    app.metrics.build_ms_total.fetch_add(ms, std::sync::atomic::Ordering::Relaxed);
    tracing::info!("{repo}: built v{version} at {} ({files} files, {ms} ms)", &g.state.commit_sha.get(..12).unwrap_or(""));
    app.send("galaxy", &json!({"repo": repo, "version": version, "etag": row.map(|r| r.etag)}));
    Ok(())
}

fn remove(app: &App, repo: &str) {
    if app.store.remove_galaxy(repo).unwrap_or(false) {
        tracing::info!("{repo}: removed");
        app.send("galaxy", &json!({"repo": repo, "removed": true}));
    }
}

async fn bridges(app: &App, db: &mut Db, lsn: Option<&str>) -> Result<()> {
    let client = db.get(app).await?;
    if let (Some(lsn), true) = (lsn, app.cfg.ragnar.wait_replica) {
        source::wait_lsn(client, lsn, Duration::from_secs(60)).await?;
    }
    let visible = app.visible();
    let x = source::read_xrefs(client, &visible).await?;
    let (_, _, fp) = source::poll(client).await?;
    let tag = app.store.put_blob("bridges", &serde_json::to_vec(&xrefs_json(&x))?)?;
    app.store.set_meta("xref", &format!("{}:{}", fp.0, fp.1))?;
    app.store.set_meta("bridges_for", &visible.join("\n"))?;
    app.send("bridges", &json!({"etag": tag, "count": x.len()}));
    Ok(())
}

/// One pass of the poller: compares index_state and the xref fingerprint with what kg.db holds, and
/// queues what changed. A replica behind the last build is skipped, so the graph never goes back a commit.
async fn poll_once(
    app: &App,
    db: &mut Db,
    pending: &mut Pending,
    force_acl: bool,
    last_indexed: &mut BTreeSet<String>,
) -> Result<()> {
    let client = db.get(app).await?;
    let (states, lsn, fp) = source::poll(client).await?;
    app.set_status(|s| s.db = true);
    if let (Some(lsn), Some(seen)) = (lsn.as_deref().and_then(lsn_value), app.store.meta("lsn")?.as_deref().and_then(lsn_value))
        && lsn < seen
    {
        tracing::debug!("replica behind the last build; skipping this pass");
        return Ok(());
    }
    if let Some(l) = &lsn {
        app.store.set_meta("lsn", l)?;
    }
    let indexed: BTreeSet<String> = states.iter().map(|s| s.repo.clone()).collect();
    if force_acl || indexed != *last_indexed {
        refresh_visible(app, &indexed.iter().cloned().collect::<Vec<_>>()).await;
        *last_indexed = indexed.clone();
    }
    let visible: BTreeSet<String> = app.visible().into_iter().collect();
    let built: HashMap<String, State> = app.store.states()?.into_iter().map(|s| (s.repo.clone(), s)).collect();
    for s in &states {
        if visible.contains(&s.repo) && built.get(&s.repo) != Some(s) {
            pending.add(Job::Build { repo: s.repo.clone(), lsn: None }, Duration::ZERO);
        }
    }
    for repo in built.keys() {
        if !indexed.contains(repo) || !visible.contains(repo) {
            pending.add(Job::Remove { repo: repo.clone() }, Duration::ZERO);
        }
    }
    let stored = app.store.meta("xref")?;
    let bridges_for = app.store.meta("bridges_for")?.unwrap_or_default();
    let vis_key = visible.iter().cloned().collect::<Vec<_>>().join("\n");
    if stored.as_deref() != Some(&format!("{}:{}", fp.0, fp.1)) || bridges_for != vis_key {
        pending.add(Job::Bridges { lsn: None }, Duration::ZERO);
    }
    Ok(())
}

/// Jobs waiting for their debounce. A repository's events within `debounce_seconds` become one build.
#[derive(Default)]
struct Pending {
    /// repo -> (due, latest due, lsn). Each event pushes the due time, but never past three windows after the first.
    builds: HashMap<String, (Instant, Instant, Option<String>)>,
    removes: BTreeSet<String>,
    bridges: Option<(Instant, Instant, Option<String>)>,
}

impl Pending {
    fn add(&mut self, job: Job, debounce: Duration) {
        let at = Instant::now() + debounce;
        match job {
            Job::Build { repo, lsn } => {
                self.removes.remove(&repo);
                let e = self.builds.entry(repo).or_insert((at, at + debounce * 2, None));
                e.0 = e.0.max(at).min(e.1);
                if lsn.is_some() {
                    e.2 = lsn;
                }
            }
            Job::Remove { repo } => {
                self.builds.remove(&repo);
                self.removes.insert(repo);
            }
            Job::Bridges { lsn } => {
                let e = self.bridges.get_or_insert((at, at + (debounce * 2).max(Duration::from_secs(60)), None));
                e.0 = e.0.max(at).min(e.1);
                if lsn.is_some() {
                    e.2 = lsn;
                }
            }
        }
    }

    fn due(&mut self) -> Vec<Job> {
        let now = Instant::now();
        let mut out: Vec<Job> = self.removes.iter().map(|r| Job::Remove { repo: r.clone() }).collect();
        self.removes.clear();
        let ready: Vec<String> = self.builds.iter().filter(|(_, (t, _, _))| *t <= now).map(|(r, _)| r.clone()).collect();
        for r in ready {
            let (_, _, lsn) = self.builds.remove(&r).expect("listed above");
            out.push(Job::Build { repo: r, lsn });
        }
        // the bridges go after the builds, which may add the declarations they point to
        // (and wait no longer than their own limit, or a busy repository would hold them back forever)
        if self.bridges.as_ref().is_some_and(|(t, cap, _)| *t <= now && (self.builds.is_empty() || *cap <= now)) {
            let (_, _, lsn) = self.bridges.take().expect("checked");
            out.push(Job::Bridges { lsn });
        }
        out
    }
}

/// Runs for the life of the process. One galaxy is rebuilt at a time; the previous version serves until the swap.
pub async fn run(app: Arc<App>, mut jobs: UnboundedReceiver<Job>) {
    let mut db = Db { client: None };
    let mut pending = Pending::default();
    let mut last_indexed = BTreeSet::new();
    let debounce = Duration::from_secs(app.cfg.build.debounce_seconds);
    let mut poll = tokio::time::interval(Duration::from_secs(app.cfg.build.poll_seconds));
    let mut acl = tokio::time::interval(Duration::from_secs(app.cfg.build.acl_poll_seconds));
    let mut tick = tokio::time::interval(Duration::from_millis(500));
    let mut force_acl = true;
    loop {
        tokio::select! {
            _ = poll.tick() => {
                if let Err(e) = poll_once(&app, &mut db, &mut pending, force_acl, &mut last_indexed).await {
                    app.set_status(|s| s.db = false);
                    db.client = None;
                    tracing::warn!("poll failed: {e:#}");
                } else {
                    force_acl = false;
                }
            }
            _ = acl.tick() => force_acl = true,
            j = jobs.recv() => match j {
                Some(Job::Build { repo, lsn }) if !app.is_visible(&repo) => {
                    // a repository kg does not know yet: confirm with list_repos before showing it
                    let _ = lsn;
                    tracing::debug!("{repo}: not visible (yet); the next poll checks the ACL");
                    force_acl = true;
                    poll.reset_immediately();
                }
                Some(job) => pending.add(job, debounce),
                None => return,
            },
            _ = tick.tick() => {
                for job in pending.due() {
                    let r = match &job {
                        Job::Build { repo, lsn } => build(&app, &mut db, repo, lsn.as_deref()).await,
                        Job::Remove { repo } => {
                            remove(&app, repo);
                            // the other galaxies' links to it go too
                            pending.add(Job::Bridges { lsn: None }, Duration::ZERO);
                            Ok(())
                        }
                        Job::Bridges { lsn } => bridges(&app, &mut db, lsn.as_deref()).await,
                    };
                    if let Err(e) = r {
                        App::inc(&app.metrics.build_failures);
                        app.set_status(|s| s.db = false);
                        db.client = None;
                        tracing::warn!("{job:?} failed: {e:#}");
                    } else if matches!(job, Job::Build { .. }) {
                        pending.add(Job::Bridges { lsn: None }, Duration::ZERO);
                    }
                }
            }
        }
    }
}

/// `kg build`: one pass, in the foreground, for a repository or all of them.
pub async fn build_now(app: Arc<App>, only: Option<String>) -> Result<usize> {
    let mut db = Db { client: None };
    let client = db.get(&app).await?;
    let (states, _, _) = source::poll(client).await?;
    let indexed: Vec<String> = states.iter().map(|s| s.repo.clone()).collect();
    refresh_visible(&app, &indexed).await;
    let mut n = 0;
    for repo in app.visible() {
        if only.as_ref().is_some_and(|o| o != &repo) {
            continue;
        }
        build(&app, &mut db, &repo, None).await?;
        n += 1;
    }
    bridges(&app, &mut db, None).await?;
    Ok(n)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lsn_orders_like_postgres() {
        assert!(lsn_value("0/16B3748").unwrap() < lsn_value("1/0").unwrap());
        assert!(lsn_value("0/A").unwrap() > lsn_value("0/9").unwrap());
        assert_eq!(lsn_value("nope"), None);
    }

    #[test]
    fn visible_is_the_acl_list_filtered_by_the_config() {
        let listed = vec!["cartservice".to_string(), "adservice".into(), "secret".into()];
        assert_eq!(filter_visible(&listed, &["*".into()]), vec!["adservice", "cartservice", "secret"]);
        assert_eq!(filter_visible(&listed, &["*service".into()]), vec!["adservice", "cartservice"]);
        assert!(filter_visible(&listed, &[]).is_empty());
    }

    #[test]
    fn debounce_merges_events_and_bridges_wait_for_builds() {
        let mut p = Pending::default();
        p.add(Job::Build { repo: "a".into(), lsn: Some("0/1".into()) }, Duration::ZERO);
        p.add(Job::Build { repo: "a".into(), lsn: None }, Duration::ZERO);
        p.add(Job::Bridges { lsn: None }, Duration::ZERO);
        p.add(Job::Build { repo: "b".into(), lsn: None }, Duration::from_secs(60));
        let due = p.due();
        assert_eq!(due, vec![Job::Build { repo: "a".into(), lsn: Some("0/1".into()) }], "b waits; bridges wait for b");
        p.add(Job::Remove { repo: "b".into() }, Duration::ZERO);
        assert_eq!(p.due(), vec![Job::Remove { repo: "b".into() }, Job::Bridges { lsn: None }]);
        assert!(p.due().is_empty());
    }

    #[test]
    fn a_stream_of_events_cannot_postpone_a_build_forever() {
        let mut p = Pending::default();
        let w = Duration::from_millis(40);
        let t0 = Instant::now();
        while p.due().is_empty() {
            assert!(t0.elapsed() < Duration::from_secs(2), "the build never came due");
            p.add(Job::Build { repo: "busy".into(), lsn: None }, w);
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(t0.elapsed() >= w && t0.elapsed() < w * 4);
    }
}
