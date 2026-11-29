//! kg.db: the last universe kg built, so it serves at once after a restart, and the term search.
//!
//! One SQLite file in WAL mode. The builder writes; the API reads. A galaxy is swapped in one transaction:
//! readers see the old version until the commit.

use std::path::Path;
use std::sync::Mutex;

use anyhow::Result;
use flate2::Compression;
use flate2::write::GzEncoder;
use rusqlite::{Connection, OptionalExtension, params};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::io::Write;

use crate::model::{Galaxy, State};

const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS galaxy (
  repo text PRIMARY KEY, commit_sha text NOT NULL, fingerprint text NOT NULL, indexed_at text NOT NULL,
  built_at text NOT NULL, version integer NOT NULL, files integer NOT NULL, symbols integer NOT NULL,
  tables integer NOT NULL, etag text NOT NULL, bytes blob NOT NULL
);
CREATE TABLE IF NOT EXISTS blob (name text PRIMARY KEY, etag text NOT NULL, bytes blob NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key text PRIMARY KEY, value text NOT NULL);
CREATE TABLE IF NOT EXISTS node (
  id integer PRIMARY KEY, repo text NOT NULL, kind text NOT NULL, name text NOT NULL, lname text NOT NULL,
  path text, symbol text, line integer
);
CREATE INDEX IF NOT EXISTS node_name ON node (lname, repo, kind);
CREATE INDEX IF NOT EXISTS node_repo ON node (repo);
CREATE VIRTUAL TABLE IF NOT EXISTS node_fts USING fts5(name, path, scope, tokenize = 'trigram');
";

pub struct Store {
    conn: Mutex<Connection>,
    /// The API reads on its own connection: in WAL mode it keeps reading the previous version while the
    /// builder swaps a galaxy, instead of waiting for the write lock.
    read: Mutex<Connection>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct GalaxyRow {
    pub repo: String,
    pub commit: String,
    pub indexed_at: String,
    pub built_at: String,
    pub version: i64,
    pub files: i64,
    pub symbols: i64,
    pub tables: i64,
    pub etag: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Hit {
    pub repo: String,
    pub kind: String,
    pub name: String,
    pub path: Option<String>,
    pub symbol: Option<String>,
    pub line: Option<i64>,
}

pub fn gzip(bytes: &[u8]) -> Vec<u8> {
    let mut e = GzEncoder::new(Vec::new(), Compression::new(6));
    e.write_all(bytes).expect("writing to memory");
    e.finish().expect("writing to memory")
}

/// A strong ETag from the bytes, not from a version number: a version restarts when kg.db is recreated.
pub fn etag(bytes: &[u8]) -> String {
    let d = Sha256::digest(bytes);
    format!("\"{}\"", hex::encode(&d[..12]))
}

fn now_text() -> String {
    // seconds since 1970 are enough for "built at"; the browser formats it
    let s = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    s.to_string()
}

/// The search text typed by a person, made safe for FTS5 MATCH: words of 3 characters or more (the trigram
/// minimum), each a quoted phrase with " doubled, so . / - : never become FTS5 syntax.
pub fn fts_terms(q: &str) -> Vec<String> {
    q.split_whitespace().filter(|w| w.chars().count() >= 3).take(8).map(|w| format!("\"{}\"", w.replace('"', "\"\""))).collect()
}

impl Store {
    pub fn open(path: &Path) -> Result<Self> {
        if let Some(dir) = path.parent()
            && !dir.as_os_str().is_empty()
        {
            std::fs::create_dir_all(dir)?;
        }
        let s = Self::init(Connection::open(path)?, Connection::open(path)?)?;
        Ok(s)
    }

    /// An in-memory database shared by both connections, for tests.
    pub fn memory() -> Result<Self> {
        use rusqlite::OpenFlags;
        static N: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
        let uri = format!(
            "file:kgmem{}_{}?mode=memory&cache=shared",
            std::process::id(),
            N.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        );
        let flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_CREATE | OpenFlags::SQLITE_OPEN_URI;
        Self::init(Connection::open_with_flags(&uri, flags)?, Connection::open_with_flags(&uri, flags)?)
    }

    fn init(conn: Connection, read: Connection) -> Result<Self> {
        read.busy_timeout(std::time::Duration::from_secs(5))?;
        conn.pragma_update(None, "journal_mode", "WAL")?;
        conn.pragma_update(None, "synchronous", "NORMAL")?;
        conn.busy_timeout(std::time::Duration::from_secs(5))?;
        conn.execute_batch(SCHEMA)?;
        Ok(Self { conn: Mutex::new(conn), read: Mutex::new(read) })
    }

    fn reader(&self) -> std::sync::MutexGuard<'_, Connection> {
        self.read.lock().unwrap_or_else(|p| p.into_inner())
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Connection> {
        self.conn.lock().unwrap_or_else(|p| p.into_inner())
    }

    pub fn states(&self) -> Result<Vec<State>> {
        let c = self.reader();
        let mut st = c.prepare("SELECT repo, commit_sha, fingerprint, indexed_at FROM galaxy ORDER BY repo")?;
        let rows = st
            .query_map([], |r| {
                Ok(State { repo: r.get(0)?, commit_sha: r.get(1)?, fingerprint: r.get(2)?, indexed_at: r.get(3)? })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(rows)
    }

    pub fn galaxies(&self) -> Result<Vec<GalaxyRow>> {
        let c = self.reader();
        let mut st = c.prepare(
            "SELECT repo, commit_sha, indexed_at, built_at, version, files, symbols, tables, etag FROM galaxy ORDER BY repo",
        )?;
        let rows = st
            .query_map([], |r| {
                Ok(GalaxyRow {
                    repo: r.get(0)?,
                    commit: r.get(1)?,
                    indexed_at: r.get(2)?,
                    built_at: r.get(3)?,
                    version: r.get(4)?,
                    files: r.get(5)?,
                    symbols: r.get(6)?,
                    tables: r.get(7)?,
                    etag: r.get(8)?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(rows)
    }

    /// The gzipped JSON of one galaxy and its ETag.
    pub fn galaxy_blob(&self, repo: &str) -> Result<Option<(String, Vec<u8>)>> {
        let c = self.reader();
        Ok(c.query_row("SELECT etag, bytes FROM galaxy WHERE repo = ?1", [repo], |r| Ok((r.get(0)?, r.get(1)?))).optional()?)
    }

    pub fn blob(&self, name: &str) -> Result<Option<(String, Vec<u8>)>> {
        let c = self.reader();
        Ok(c.query_row("SELECT etag, bytes FROM blob WHERE name = ?1", [name], |r| Ok((r.get(0)?, r.get(1)?))).optional()?)
    }

    pub fn put_blob(&self, name: &str, json: &[u8]) -> Result<String> {
        let tag = etag(json);
        let c = self.lock();
        c.execute(
            "INSERT INTO blob (name, etag, bytes) VALUES (?1, ?2, ?3)
             ON CONFLICT (name) DO UPDATE SET etag = excluded.etag, bytes = excluded.bytes",
            params![name, tag, gzip(json)],
        )?;
        Ok(tag)
    }

    pub fn meta(&self, key: &str) -> Result<Option<String>> {
        let c = self.reader();
        Ok(c.query_row("SELECT value FROM meta WHERE key = ?1", [key], |r| r.get(0)).optional()?)
    }

    pub fn set_meta(&self, key: &str, value: &str) -> Result<()> {
        let c = self.lock();
        c.execute(
            "INSERT INTO meta (key, value) VALUES (?1, ?2) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            params![key, value],
        )?;
        Ok(())
    }

    /// Swaps one galaxy (its blob and its search rows) in one transaction. Returns the new version.
    pub fn put_galaxy(&self, g: &Galaxy) -> Result<i64> {
        let json = serde_json::to_vec(&g.to_json())?;
        let tag = etag(&json);
        let bytes = gzip(&json);
        let repo = &g.state.repo;
        let mut c = self.lock();
        let tx = c.transaction()?;
        let version: i64 =
            tx.query_row("SELECT coalesce(max(version), 0) + 1 FROM galaxy WHERE repo = ?1", [repo], |r| r.get(0))?;
        tx.execute("DELETE FROM node_fts WHERE rowid IN (SELECT id FROM node WHERE repo = ?1)", [repo])?;
        tx.execute("DELETE FROM node WHERE repo = ?1", [repo])?;
        {
            let mut node = tx.prepare(
                "INSERT INTO node (repo, kind, name, lname, path, symbol, line) VALUES (?1, ?2, ?3, lower(?3), ?4, ?5, ?6)",
            )?;
            let mut fts = tx.prepare("INSERT INTO node_fts (rowid, name, path, scope) VALUES (?1, ?2, ?3, ?4)")?;
            let mut add =
                |kind: &str, name: &str, path: Option<&str>, symbol: Option<&str>, line: Option<i64>, text: &str| -> Result<()> {
                    node.execute(params![repo, kind, name, path, symbol, line])?;
                    let id = tx.last_insert_rowid();
                    fts.execute(params![id, name, text, format!("|{repo}|{kind}|")])?;
                    Ok(())
                };
            for s in &g.systems {
                if s != "/" {
                    let short = s.rsplit('/').next().unwrap_or(s);
                    add("system", short, Some(s), None, None, s)?;
                }
            }
            for f in &g.files {
                let name = f.path.rsplit('/').next().unwrap_or(&f.path);
                add("star", name, Some(&f.path), None, None, &f.path)?;
            }
            for s in &g.symbols {
                let path = &g.files[s.file as usize].path;
                // the qualified name with dots, so TOrder.Cancel and TOrder find the method; not the file path,
                // which would repeat the star's
                let qualified = s.symbol.replace(" > ", ".");
                let line = s.ranges.first().map(|r| i64::from(r[0]));
                add("planet", &s.name, Some(path), Some(&s.symbol), line, &qualified)?;
            }
            for t in &g.tables {
                add("table", &t.name, None, None, None, &t.aliases.join(" "))?;
            }
        }
        tx.execute(
            "INSERT INTO galaxy (repo, commit_sha, fingerprint, indexed_at, built_at, version, files, symbols, tables, etag, bytes)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)
             ON CONFLICT (repo) DO UPDATE SET commit_sha = excluded.commit_sha, fingerprint = excluded.fingerprint,
               indexed_at = excluded.indexed_at, built_at = excluded.built_at, version = excluded.version,
               files = excluded.files, symbols = excluded.symbols, tables = excluded.tables, etag = excluded.etag,
               bytes = excluded.bytes",
            params![repo, g.state.commit_sha, g.state.fingerprint, g.state.indexed_at, now_text(), version,
                g.files.len() as i64, g.symbols.len() as i64, g.tables.len() as i64, tag, bytes],
        )?;
        tx.commit()?;
        Ok(version)
    }

    pub fn remove_galaxy(&self, repo: &str) -> Result<bool> {
        let mut c = self.lock();
        let tx = c.transaction()?;
        tx.execute("DELETE FROM node_fts WHERE rowid IN (SELECT id FROM node WHERE repo = ?1)", [repo])?;
        tx.execute("DELETE FROM node WHERE repo = ?1", [repo])?;
        let n = tx.execute("DELETE FROM galaxy WHERE repo = ?1", [repo])?;
        tx.commit()?;
        Ok(n > 0)
    }

    /// Term search over files, folders, symbols and tables. Exact and prefix matches on the name come first,
    /// by index; then the trigram index fills the rest, without ranking every match (a common word would
    /// match hundreds of thousands of rows). The repository and kind filters go inside MATCH, so FTS5
    /// intersects the lists before reading rows.
    pub fn search(&self, q: &str, repos: &[String], kind: Option<&str>, limit: usize) -> Result<Vec<Hit>> {
        let terms = fts_terms(q);
        if terms.is_empty() || repos.is_empty() {
            return Ok(vec![]);
        }
        let limit = limit.clamp(1, 200);
        let c = self.reader();
        let mut out: Vec<Hit> = Vec::new();
        let mut seen = std::collections::HashSet::new();
        let row = |r: &rusqlite::Row| -> rusqlite::Result<(i64, Hit)> {
            Ok((
                r.get(0)?,
                Hit { repo: r.get(1)?, kind: r.get(2)?, name: r.get(3)?, path: r.get(4)?, symbol: r.get(5)?, line: r.get(6)? },
            ))
        };
        let allowed = |h: &Hit| repos.iter().any(|r| r == &h.repo) && kind.is_none_or(|k| k == h.kind);
        let words: Vec<&str> = q.split_whitespace().filter(|w| w.chars().count() >= 3).collect();
        if words.len() == 1 {
            let p = words[0].to_lowercase();
            // the repository and kind filters go into the query, so hidden rows never take the place of visible ones
            let inr = (0..repos.len()).map(|i| format!("?{}", i + 4)).collect::<Vec<_>>().join(", ");
            let mut st = c.prepare(&format!(
                "SELECT id, repo, kind, name, path, symbol, line FROM node
                  WHERE lname >= ?1 AND lname < ?1 || char(1114111) AND (?3 IS NULL OR kind = ?3) AND repo IN ({inr})
                  ORDER BY lname = ?1 DESC, length(lname), lname LIMIT ?2"
            ))?;
            let mut args: Vec<rusqlite::types::Value> = vec![p.into(), (limit as i64).into(), kind.map(String::from).into()];
            args.extend(repos.iter().map(|r| rusqlite::types::Value::from(r.clone())));
            for r in st.query_map(rusqlite::params_from_iter(args.iter()), row)? {
                let (id, h) = r?;
                if allowed(&h) && seen.insert(id) {
                    out.push(h);
                    if out.len() >= limit {
                        return Ok(out);
                    }
                }
            }
        }
        let mut expr = terms.iter().map(|t| format!("{{name path}} : {t}")).collect::<Vec<_>>().join(" AND ");
        let scopes: Vec<String> = repos.iter().map(|r| format!("scope : \"|{}|\"", r.replace('"', "\"\""))).collect();
        // up to 20 repositories the filter goes inside MATCH, so FTS5 intersects the lists before reading rows;
        // past that, the join filters by repository while it reads, until it has enough
        let inr = (0..repos.len()).map(|i| format!("?{}", i + 3)).collect::<Vec<_>>().join(", ");
        let sql = if scopes.len() <= 20 {
            expr = format!("{expr} AND ({})", scopes.join(" OR "));
            "SELECT n.id, n.repo, n.kind, n.name, n.path, n.symbol, n.line FROM
               (SELECT rowid FROM node_fts WHERE node_fts MATCH ?1 LIMIT ?2) f JOIN node n ON n.id = f.rowid"
                .to_string()
        } else {
            format!(
                "SELECT n.id, n.repo, n.kind, n.name, n.path, n.symbol, n.line FROM node_fts f JOIN node n ON n.id = f.rowid
                  WHERE node_fts MATCH ?1 AND n.repo IN ({inr}) LIMIT ?2"
            )
        };
        if let Some(k) = kind {
            expr = format!("{expr} AND scope : \"|{}|\"", k.replace('"', "\"\""));
        }
        let mut args: Vec<rusqlite::types::Value> = vec![expr.into(), ((limit * 2) as i64).into()];
        if scopes.len() > 20 {
            args.extend(repos.iter().map(|r| rusqlite::types::Value::from(r.clone())));
        }
        let mut st = c.prepare(&sql)?;
        for r in st.query_map(rusqlite::params_from_iter(args.iter()), row)? {
            let (id, h) = r?;
            if allowed(&h) && seen.insert(id) {
                out.push(h);
                if out.len() >= limit {
                    break;
                }
            }
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::{GalaxyFile, GalaxySymbol, GalaxyTable};

    fn sample(repo: &str, commit: &str) -> Galaxy {
        Galaxy {
            state: State { repo: repo.into(), commit_sha: commit.into(), fingerprint: "f".into(), indexed_at: "t".into() },
            systems: vec!["src/cart".into(), "/".into()],
            files: vec![
                GalaxyFile {
                    path: "src/cart/CartStore.cs".into(),
                    sys: 0,
                    lang: "c_sharp".into(),
                    chunks: 3,
                    dim: false,
                    summary: None,
                },
                GalaxyFile { path: "README.md".into(), sys: 1, lang: "markdown".into(), chunks: 1, dim: true, summary: None },
            ],
            symbols: vec![GalaxySymbol {
                file: 0,
                name: "AddItem".into(),
                symbol: "CartStore > AddItem".into(),
                node_type: "method".into(),
                ranges: vec![[10, 20]],
            }],
            tables: vec![GalaxyTable { name: "orders".into(), aliases: vec!["dbo.orders".into()], weight: 2 }],
            edges: vec![],
            tedges: vec![[0, 0, 1, 2]],
        }
    }

    #[test]
    fn swaps_a_galaxy_and_bumps_the_version() {
        let s = Store::memory().unwrap();
        assert_eq!(s.put_galaxy(&sample("cart", "a")).unwrap(), 1);
        let first = s.galaxies().unwrap()[0].etag.clone();
        assert_eq!(s.put_galaxy(&sample("cart", "b")).unwrap(), 2);
        let rows = s.galaxies().unwrap();
        assert_eq!((rows.len(), rows[0].commit.as_str(), rows[0].files), (1, "b", 2));
        assert_ne!(rows[0].etag, first, "the etag follows the bytes");
        // the search rows were replaced, not added
        let all = vec!["cart".to_string()];
        assert_eq!(s.search("CartStore", &all, Some("star"), 50).unwrap().len(), 1);
        assert!(s.remove_galaxy("cart").unwrap());
        assert!(s.search("CartStore", &all, None, 50).unwrap().is_empty());
        assert!(s.galaxies().unwrap().is_empty());
    }

    #[test]
    fn search_is_safe_with_punctuation_and_short_words() {
        let s = Store::memory().unwrap();
        s.put_galaxy(&sample("cart", "a")).unwrap();
        let all = vec!["cart".to_string()];
        for q in ["CartStore.AddItem", "src/cart", "dbo.orders", "a\"b\"c", "x: y", "- -- ---", "OR AND NOT", "ab"] {
            s.search(q, &all, None, 50).unwrap();
        }
        let hit = s.search("CartStore.AddItem", &all, None, 50).unwrap();
        assert_eq!(hit[0].kind, "planet");
        assert_eq!(hit[0].line, Some(10));
        assert_eq!(s.search("dbo.orders", &all, None, 50).unwrap()[0].kind, "table");
        assert_eq!(s.search("ord", &all, Some("table"), 50).unwrap()[0].name, "orders");
        assert!(s.search("ab", &all, None, 50).unwrap().is_empty(), "under the trigram minimum");
    }

    #[test]
    fn search_respects_visible_repositories() {
        let s = Store::memory().unwrap();
        s.put_galaxy(&sample("cart", "a")).unwrap();
        s.put_galaxy(&sample("secret", "a")).unwrap();
        let only = vec!["cart".to_string()];
        let hits = s.search("CartStore", &only, None, 50).unwrap();
        assert!(!hits.is_empty() && hits.iter().all(|h| h.repo == "cart"));
        assert!(s.search("CartStore", &[], None, 50).unwrap().is_empty());
    }

    #[test]
    fn prefix_matches_come_first() {
        let s = Store::memory().unwrap();
        s.put_galaxy(&sample("cart", "a")).unwrap();
        let all = vec!["cart".to_string()];
        let hits = s.search("addi", &all, None, 50).unwrap();
        assert_eq!(hits[0].name, "AddItem");
    }

    #[test]
    fn blobs_and_meta() {
        let s = Store::memory().unwrap();
        let t = s.put_blob("bridges", b"[]").unwrap();
        assert_eq!(s.blob("bridges").unwrap().unwrap().0, t);
        s.set_meta("xref", "1:2").unwrap();
        s.set_meta("xref", "3:4").unwrap();
        assert_eq!(s.meta("xref").unwrap().as_deref(), Some("3:4"));
        assert!(s.meta("none").unwrap().is_none());
    }
}

#[cfg(test)]
mod crowd {
    use super::*;
    use crate::model::{GalaxyFile, State};

    fn many(repo: &str, n: usize) -> Galaxy {
        Galaxy {
            state: State { repo: repo.into(), commit_sha: "c".into(), fingerprint: "f".into(), indexed_at: "t".into() },
            systems: vec!["src".into()],
            files: (0..n)
                .map(|i| GalaxyFile {
                    path: format!("src/handler{i:03}.go"),
                    sys: 0,
                    lang: "go".into(),
                    chunks: 1,
                    dim: false,
                    summary: None,
                })
                .collect(),
            ..Default::default()
        }
    }

    #[test]
    fn hidden_repositories_never_crowd_out_visible_matches() {
        let s = Store::memory().unwrap();
        s.put_galaxy(&many("aaa-hidden", 300)).unwrap();
        s.put_galaxy(&many("zzz-shown", 3)).unwrap();
        let shown = vec!["zzz-shown".to_string()];
        assert_eq!(s.search("handler", &shown, None, 10).unwrap().len(), 3, "prefix stage");
        assert_eq!(s.search("andler", &shown, None, 10).unwrap().len(), 3, "trigram stage");
        let mut lots: Vec<String> = (0..25).map(|i| format!("other{i}")).collect();
        lots.push("zzz-shown".into());
        assert_eq!(s.search("andler", &lots, Some("star"), 10).unwrap().len(), 3, "more than 20 repositories");
    }
}
