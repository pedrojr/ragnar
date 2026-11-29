//! Reads the ragnar index from a read replica (or the primary, in local mode) with the ragnar_reader role.
//!
//! One galaxy is read in one REPEATABLE READ READ ONLY transaction, so a commit that lands in the middle
//! never mixes files of one version with symbols of another.

use std::collections::{BTreeMap, HashMap};
use std::time::Duration;

use anyhow::{Context, Result};
use tokio_postgres::{Client, IsolationLevel, NoTls};

use crate::families;
use crate::model::{Galaxy, GalaxyFile, GalaxySymbol, GalaxyTable, State, Xref};

pub async fn connect(dsn: &str) -> Result<Client> {
    let (client, conn) = tokio::time::timeout(Duration::from_secs(10), tokio_postgres::connect(dsn, NoTls))
        .await
        .context("timed out connecting to the ragnar database")?
        .context("cannot connect to the ragnar database")?;
    tokio::spawn(async move {
        if let Err(e) = conn.await {
            tracing::warn!("ragnar database connection closed: {e}");
        }
    });
    // read-only in the session too, not only in the role, as the MCP server does
    client
        .batch_execute("SET default_transaction_read_only = on; SET statement_timeout = '120s'; SET application_name = 'kg'")
        .await?;
    Ok(client)
}

/// index_state of every repository, the replica's replay position and the xref fingerprint (count, max id).
pub async fn poll(client: &Client) -> Result<(Vec<State>, Option<String>, (i64, i64))> {
    let rows = client.query("SELECT repo, commit_sha, fingerprint, indexed_at::text FROM index_state ORDER BY repo", &[]).await?;
    let states = rows
        .iter()
        .map(|r| State { repo: r.get(0), commit_sha: r.get(1), fingerprint: r.get(2), indexed_at: r.get(3) })
        .collect();
    let lsn: Option<String> = client.query_one("SELECT pg_last_wal_replay_lsn()::text", &[]).await?.get(0);
    let x = client.query_one("SELECT count(*), coalesce(max(id), 0)::bigint FROM code_edge WHERE kind = 'xref'", &[]).await?;
    Ok((states, lsn, (x.get(0), x.get(1))))
}

/// Waits until this replica has replayed `lsn` (the primary's position when the event was sent), every 2 s
/// for at most `limit`. On the primary pg_last_wal_replay_lsn() is NULL: nothing to wait for.
pub async fn wait_lsn(client: &Client, lsn: &str, limit: Duration) -> Result<bool> {
    let deadline = tokio::time::Instant::now() + limit;
    loop {
        let row = client
            .query_one("SELECT pg_last_wal_replay_lsn() IS NULL OR pg_last_wal_replay_lsn() >= $1::text::pg_lsn", &[&lsn])
            .await?;
        if row.get::<_, bool>(0) {
            return Ok(true);
        }
        if tokio::time::Instant::now() >= deadline {
            return Ok(false);
        }
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

/// True for errors worth one more try: a replica that cancelled the read for recovery (40001) or a dropped connection.
pub fn retryable(e: &anyhow::Error) -> bool {
    e.chain().any(|c| {
        c.downcast_ref::<tokio_postgres::Error>()
            .is_some_and(|pe| pe.is_closed() || pe.code().is_some_and(|code| code.code() == "40001"))
    })
}

/// The folder a file belongs to, cut at `depth` levels: src/billing/invoice/x.py -> src/billing. Root files go to "/".
pub fn system_of(path: &str, depth: usize) -> String {
    let parts: Vec<&str> = path.split('/').collect();
    if parts.len() <= 1 {
        return "/".into();
    }
    let dirs = &parts[..parts.len() - 1];
    dirs[..dirs.len().min(depth)].join("/")
}

/// The short name of a table, as find_table_usage groups them: dbo.orders and orders are one table.
pub fn table_key(name: &str) -> String {
    name.rsplit('.').next().unwrap_or(name).to_lowercase()
}

pub async fn read_galaxy(client: &mut Client, repo: &str, depth: usize) -> Result<Option<Galaxy>> {
    let tx = client.build_transaction().isolation_level(IsolationLevel::RepeatableRead).read_only(true).start().await?;
    let Some(st) =
        tx.query_opt("SELECT repo, commit_sha, fingerprint, indexed_at::text FROM index_state WHERE repo = $1", &[&repo]).await?
    else {
        return Ok(None);
    };
    let state = State { repo: st.get(0), commit_sha: st.get(1), fingerprint: st.get(2), indexed_at: st.get(3) };

    let mut g = Galaxy { state, ..Default::default() };
    let mut sys_index: BTreeMap<String, u32> = BTreeMap::new();
    let mut file_index: HashMap<String, u32> = HashMap::new();

    let files = tx
        .query(
            "SELECT path, min(language), count(*)::bigint, (count(*) FILTER (WHERE kind IN ('test', 'doc')))::bigint
               FROM code_chunk WHERE repo = $1 AND kind <> 'summary' GROUP BY path ORDER BY path",
            &[&repo],
        )
        .await?;
    for r in &files {
        let path: String = r.get(0);
        let sys = system_of(&path, depth);
        let next = sys_index.len() as u32;
        let si = *sys_index.entry(sys).or_insert(next);
        let chunks: i64 = r.get(2);
        let dim: i64 = r.get(3);
        file_index.insert(path.clone(), g.files.len() as u32);
        g.files.push(GalaxyFile { path, sys: si, lang: r.get(1), chunks: chunks as u32, dim: dim * 2 > chunks, summary: None });
    }
    let mut systems = vec![String::new(); sys_index.len()];
    for (name, i) in sys_index {
        systems[i as usize] = name;
    }
    g.systems = systems;

    // file summaries written by a model, when the index has them: the first lines after the chunk header
    for r in tx.query("SELECT path, content FROM code_chunk WHERE repo = $1 AND kind = 'summary'", &[&repo]).await? {
        let path: String = r.get(0);
        if let Some(&fi) = file_index.get(&path) {
            let content: String = r.get(1);
            g.files[fi as usize].summary = Some(summary_text(&content));
        }
    }

    // symbols: one planet per (path, symbol); the interface declaration and the implementation of a Delphi
    // method, or a property and its setter, are one planet with several ranges
    let mut sym_index: HashMap<(u32, String), usize> = HashMap::new();
    for r in tx
        .query(
            "SELECT path, symbol, name, node_type, start_line, end_line FROM code_symbol WHERE repo = $1
             ORDER BY path, start_line, end_line DESC",
            &[&repo],
        )
        .await?
    {
        let path: String = r.get(0);
        let Some(&fi) = file_index.get(&path) else { continue };
        let symbol: String = r.get(1);
        let range = [r.get::<_, i32>(4), r.get::<_, i32>(5)];
        match sym_index.get(&(fi, symbol.clone())) {
            Some(&i) => g.symbols[i].ranges.push(range),
            None => {
                sym_index.insert((fi, symbol.clone()), g.symbols.len());
                g.symbols.push(GalaxySymbol { file: fi, name: r.get(2), symbol, node_type: r.get(3), ranges: vec![range] });
            }
        }
    }

    // edges inside the repository, by file pair: a name resolves against the declarations of the repository
    for r in tx
        .query(
            "SELECT e.path, s.path, e.kind, count(DISTINCT e.id)::bigint FROM code_edge e
               JOIN code_symbol s ON s.repo = e.repo AND lower(s.name) = e.dst_name
              WHERE e.repo = $1 AND e.kind IN ('ref', 'event') AND s.path <> e.path
              GROUP BY e.path, s.path, e.kind",
            &[&repo],
        )
        .await?
    {
        let (a, b): (String, String) = (r.get(0), r.get(1));
        if let (Some(&fa), Some(&fb)) = (file_index.get(&a), file_index.get(&b)) {
            let kind: String = r.get(2);
            let n: i64 = r.get(3);
            g.edges.push([fa, fb, u32::from(kind == "event"), n as u32]);
        }
    }

    // tables: one nebula per short name; the qualified forms are kept as aliases for the search
    let mut table_index: HashMap<String, usize> = HashMap::new();
    for r in tx
        .query(
            "SELECT path, dst_name, kind, count(*)::bigint FROM code_edge
              WHERE repo = $1 AND kind IN ('sql_read', 'sql_write') GROUP BY path, dst_name, kind",
            &[&repo],
        )
        .await?
    {
        let path: String = r.get(0);
        let Some(&fi) = file_index.get(&path) else { continue };
        let raw: String = r.get(1);
        let key = table_key(&raw);
        let ti = *table_index.entry(key.clone()).or_insert_with(|| {
            g.tables.push(GalaxyTable { name: key.clone(), aliases: vec![], weight: 0 });
            g.tables.len() - 1
        });
        let t = &mut g.tables[ti];
        if raw.to_lowercase() != key && !t.aliases.contains(&raw) {
            t.aliases.push(raw);
        }
        let n: i64 = r.get(3);
        t.weight += n as u32;
        let kind: String = r.get(2);
        g.tedges.push([fi, ti as u32, u32::from(kind == "sql_write"), n as u32]);
    }
    tx.commit().await?;
    Ok(Some(g))
}

/// The model-written part of a summary chunk: what follows the two header lines (file, symbol).
pub fn summary_text(content: &str) -> String {
    let body: Vec<&str> = content.lines().skip(2).collect();
    let text = body.join(" ");
    let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if text.chars().count() > 280 { format!("{}…", text.chars().take(279).collect::<String>()) } else { text }
}

/// Cross-repository edges between visible repositories, by file pair. Both ends are restricted to `repos`,
/// as ragnar's XREF_READABLE does, so no bridge reveals a repository outside the kg token's ACL. A name
/// resolves only to declarations of its own language family.
pub async fn read_xrefs(client: &Client, repos: &[String]) -> Result<Vec<Xref>> {
    let rows = client
        .query(
            "SELECT e.repo, e.path, d.repo, d.path, count(DISTINCT e.id)::bigint FROM code_edge e
               JOIN code_symbol d ON d.repo = ANY($1) AND lower(d.name) = e.dst_name AND d.repo <> e.repo
              WHERE e.kind = 'xref' AND e.repo = ANY($1)
              GROUP BY e.repo, e.path, d.repo, d.path",
            &[&repos],
        )
        .await?;
    Ok(rows
        .iter()
        .filter_map(|r| {
            let (a, b): (String, String) = (r.get(1), r.get(3));
            if families::of(&a).is_none() || families::of(&a) != families::of(&b) {
                return None;
            }
            let n: i64 = r.get(4);
            Some(Xref { src_repo: r.get(0), src_path: a, dst_repo: r.get(2), dst_path: b, weight: n as u32 })
        })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn systems_cut_at_the_depth() {
        assert_eq!(system_of("src/billing/invoice/x.py", 2), "src/billing");
        assert_eq!(system_of("src/billing/x.py", 2), "src/billing");
        assert_eq!(system_of("src/x.py", 2), "src");
        assert_eq!(system_of("README.md", 2), "/");
        assert_eq!(system_of("a/b/c/d.go", 1), "a");
    }

    #[test]
    fn tables_group_by_short_name() {
        assert_eq!(table_key("dbo.Orders"), "orders");
        assert_eq!(table_key("orders"), "orders");
    }

    #[test]
    fn summary_drops_the_header_and_keeps_it_short() {
        let s = summary_text("# file: a.py\n# symbol: (file summary)\nHandles the cart.\nStores items in Redis.");
        assert_eq!(s, "Handles the cart. Stores items in Redis.");
        let long = format!("h\nh\n{}", "x".repeat(400));
        assert_eq!(summary_text(&long).chars().count(), 280);
    }
}
