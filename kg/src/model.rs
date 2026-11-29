//! What kg reads from ragnar and sends to the browser. The browser lays the universe out from this
//! (deterministically, by hash), so the server sends structure, not coordinates.

use serde_json::{Value, json};

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct State {
    pub repo: String,
    pub commit_sha: String,
    pub fingerprint: String,
    pub indexed_at: String,
}

#[derive(Debug, Clone, Default)]
pub struct GalaxyFile {
    pub path: String,
    pub sys: u32,
    pub lang: String,
    pub chunks: u32,
    /// Mostly tests or docs: drawn dimmer.
    pub dim: bool,
    pub summary: Option<String>,
}

#[derive(Debug, Clone, Default)]
pub struct GalaxySymbol {
    pub file: u32,
    pub name: String,
    pub symbol: String,
    pub node_type: String,
    pub ranges: Vec<[i32; 2]>,
}

#[derive(Debug, Clone, Default)]
pub struct GalaxyTable {
    pub name: String,
    pub aliases: Vec<String>,
    pub weight: u32,
}

#[derive(Debug, Clone, Default)]
pub struct Galaxy {
    pub state: State,
    pub systems: Vec<String>,
    pub files: Vec<GalaxyFile>,
    pub symbols: Vec<GalaxySymbol>,
    pub tables: Vec<GalaxyTable>,
    /// [src file, dst file, kind (0 ref, 1 event), weight]
    pub edges: Vec<[u32; 4]>,
    /// [file, table, kind (0 read, 1 write), weight]
    pub tedges: Vec<[u32; 4]>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Xref {
    pub src_repo: String,
    pub src_path: String,
    pub dst_repo: String,
    pub dst_path: String,
    pub weight: u32,
}

impl Galaxy {
    /// Compact JSON: arrays instead of objects, so 50 thousand files stay a few megabytes before gzip.
    pub fn to_json(&self) -> Value {
        json!({
            "repo": self.state.repo,
            "commit": self.state.commit_sha,
            "fingerprint": self.state.fingerprint,
            "indexed_at": self.state.indexed_at,
            "systems": self.systems,
            // [path, system, language, chunks, dim, summary]
            "files": self.files.iter().map(|f| json!([f.path, f.sys, f.lang, f.chunks, u8::from(f.dim), f.summary])).collect::<Vec<_>>(),
            // [file, name, qualified symbol, node type, [[start, end], ...]]
            "symbols": self.symbols.iter().map(|s| json!([s.file, s.name, s.symbol, s.node_type, s.ranges])).collect::<Vec<_>>(),
            // [name, aliases, weight]
            "tables": self.tables.iter().map(|t| json!([t.name, t.aliases, t.weight])).collect::<Vec<_>>(),
            "edges": self.edges,
            "tedges": self.tedges,
        })
    }
}

pub fn xrefs_json(x: &[Xref]) -> Value {
    Value::Array(x.iter().map(|e| json!([e.src_repo, e.src_path, e.dst_repo, e.dst_path, e.weight])).collect())
}
