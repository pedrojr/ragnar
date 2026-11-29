//! kg.toml and the environment. Every key can also come from KG__<SECTION>__<KEY>.

use std::collections::BTreeMap;
use std::path::Path;

use anyhow::{Context, Result, bail};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
#[derive(Default)]
pub struct Config {
    pub server: Server,
    pub ragnar: Ragnar,
    pub events: Events,
    pub build: Build,
    pub activity: Activity,
    pub ui: Ui,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Server {
    pub host: String,
    pub port: u16,
    /// Host header values accepted on /api and the page, compared without the port.
    pub allowed_hosts: Vec<String>,
    /// Variable holding the token that opens the UI to the network. Empty or unset: no login.
    pub ui_token_env: String,
    pub web_dir: String,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Ragnar {
    pub dsn_env: String,
    pub mcp_url: String,
    pub mcp_token_env: String,
    pub mcp_client_name: String,
    /// Extra filter over what list_repos returns for the kg token. Globs: * and ?.
    pub repos: Vec<String>,
    pub wait_replica: bool,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Events {
    pub nats_url: String,
    pub user_env: String,
    pub password_env: String,
    pub token_env: String,
    pub mcp_subject: String,
    pub index_subject_prefix: String,
    pub max_hits_per_second: u32,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Build {
    pub poll_seconds: u64,
    pub acl_poll_seconds: u64,
    pub debounce_seconds: u64,
    pub system_depth: usize,
    pub db_path: String,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Activity {
    pub db_path: String,
    pub retention_days: u32,
    /// Messages waiting for the writer. Beyond it new ones are dropped and counted.
    pub queue: usize,
    /// How long the writer gathers rows before one transaction.
    pub batch_ms: u64,
    /// Recent messages kept in memory for the Activity tab.
    pub recent: usize,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Ui {
    pub hit_ttl_seconds: u32,
    /// en, pt-BR or auto (the browser's language).
    pub lang: String,
}

impl Default for Server {
    fn default() -> Self {
        Self {
            host: "127.0.0.1".into(),
            port: 8090,
            allowed_hosts: vec!["127.0.0.1".into(), "localhost".into()],
            ui_token_env: "KG_UI_TOKEN".into(),
            web_dir: String::new(),
        }
    }
}

impl Default for Ragnar {
    fn default() -> Self {
        Self {
            dsn_env: "KG_DSN_READ".into(),
            mcp_url: "http://127.0.0.1:8080/mcp".into(),
            mcp_token_env: "KG_MCP_TOKEN".into(),
            mcp_client_name: "kg".into(),
            repos: vec!["*".into()],
            wait_replica: true,
        }
    }
}

impl Default for Events {
    fn default() -> Self {
        Self {
            nats_url: "nats://127.0.0.1:14222".into(),
            user_env: "KG_NATS_USER".into(),
            password_env: "KG_NATS_PASSWORD".into(),
            token_env: "KG_NATS_TOKEN".into(),
            mcp_subject: "ragnar.mcp.>".into(),
            index_subject_prefix: "ragnar.index".into(),
            max_hits_per_second: 200,
        }
    }
}

impl Default for Build {
    fn default() -> Self {
        Self { poll_seconds: 60, acl_poll_seconds: 600, debounce_seconds: 5, system_depth: 2, db_path: "data/kg.db".into() }
    }
}

impl Default for Activity {
    fn default() -> Self {
        Self { db_path: "data/activity.db".into(), retention_days: 30, queue: 50_000, batch_ms: 250, recent: 200 }
    }
}

impl Default for Ui {
    fn default() -> Self {
        Self { hit_ttl_seconds: 10, lang: "auto".into() }
    }
}

impl Config {
    /// Reads `path` (optional) and applies KG__SECTION__KEY overrides from `env`.
    pub fn load(path: Option<&Path>, env: &BTreeMap<String, String>) -> Result<Self> {
        let mut table: toml::Table = match path {
            Some(p) => {
                let text = std::fs::read_to_string(p).with_context(|| format!("cannot read {}", p.display()))?;
                text.parse().with_context(|| format!("invalid TOML in {}", p.display()))?
            }
            None => toml::Table::new(),
        };
        let defaults = toml::Table::try_from(Config::default()).context("default configuration")?;
        for (name, value) in env {
            let Some(rest) = name.strip_prefix("KG__") else { continue };
            let mut parts = rest.splitn(2, "__");
            let (Some(section), Some(key)) = (parts.next(), parts.next()) else {
                bail!("{name}: use KG__<SECTION>__<KEY>, such as KG__UI__HIT_TTL_SECONDS");
            };
            let section = section.to_lowercase();
            let key = key.to_lowercase();
            let entry = table.entry(section.clone()).or_insert_with(|| toml::Value::Table(toml::Table::new()));
            let toml::Value::Table(t) = entry else { bail!("{section} is not a section") };
            let kind = defaults.get(&section).and_then(|v| v.as_table()).and_then(|t| t.get(&key));
            t.insert(key, parse_value(value, kind));
        }
        let cfg: Config = toml::Value::Table(table).try_into().context("invalid kg configuration")?;
        cfg.validate()?;
        Ok(cfg)
    }

    pub fn validate(&self) -> Result<()> {
        if self.build.system_depth == 0 {
            bail!("build.system_depth must be 1 or more");
        }
        if self.build.poll_seconds == 0 || self.build.acl_poll_seconds == 0 {
            bail!("build.poll_seconds and build.acl_poll_seconds must be 1 or more");
        }
        if !(1..=120).contains(&self.ui.hit_ttl_seconds) {
            bail!("ui.hit_ttl_seconds must be between 1 and 120");
        }
        if !["auto", "en", "pt-BR"].contains(&self.ui.lang.as_str()) {
            bail!("ui.lang must be auto, en or pt-BR");
        }
        if self.activity.queue == 0 || self.activity.recent == 0 || self.activity.batch_ms == 0 {
            bail!("activity.queue, activity.recent and activity.batch_ms must be 1 or more");
        }
        if !subject_ok(&self.events.index_subject_prefix) {
            bail!("events.index_subject_prefix must be NATS tokens joined by dots, such as ragnar.index");
        }
        if self.events.mcp_subject.trim().is_empty() {
            bail!("events.mcp_subject must not be empty");
        }
        if self.server.allowed_hosts.is_empty() {
            bail!("server.allowed_hosts must name at least one host");
        }
        Ok(())
    }
}

/// A value from the environment, read as the type of the key's default: text stays text (a client named
/// 2024 is not a number), a list takes TOML (`["a", "b"]`) or comma-separated text (`a, b`), and anything
/// else is a TOML literal (number, boolean). An unknown key keeps the literal, and the load then rejects it.
fn parse_value(raw: &str, default: Option<&toml::Value>) -> toml::Value {
    let literal = || match format!("v = {raw}").parse::<toml::Table>() {
        Ok(mut t) => t.remove("v").unwrap_or_else(|| toml::Value::String(raw.into())),
        Err(_) => toml::Value::String(raw.into()),
    };
    match default {
        Some(toml::Value::String(_)) => toml::Value::String(raw.into()),
        Some(toml::Value::Array(_)) if raw.trim_start().starts_with('[') => literal(),
        Some(toml::Value::Array(_)) => toml::Value::Array(
            raw.split(',').map(str::trim).filter(|x| !x.is_empty()).map(|x| toml::Value::String(x.into())).collect(),
        ),
        _ => literal(),
    }
}

fn subject_ok(s: &str) -> bool {
    !s.is_empty() && s.split('.').all(|t| !t.is_empty() && !t.chars().any(|c| c.is_whitespace() || c == '*' || c == '>'))
}

/// Matches `name` against a glob with * and ?, as the ragnar ACL does.
pub fn glob_match(pattern: &str, name: &str) -> bool {
    let p: Vec<char> = pattern.chars().collect();
    let n: Vec<char> = name.chars().collect();
    let (mut pi, mut ni, mut star, mut mark) = (0usize, 0usize, None::<usize>, 0usize);
    while ni < n.len() {
        if pi < p.len() && (p[pi] == '?' || p[pi] == n[ni]) {
            pi += 1;
            ni += 1;
        } else if pi < p.len() && p[pi] == '*' {
            star = Some(pi);
            mark = ni;
            pi += 1;
        } else if let Some(s) = star {
            pi = s + 1;
            mark += 1;
            ni = mark;
        } else {
            return false;
        }
    }
    while pi < p.len() && p[pi] == '*' {
        pi += 1;
    }
    pi == p.len()
}

pub fn env_map() -> BTreeMap<String, String> {
    std::env::vars().collect()
}

/// The value of the variable named by `name`, when set and not empty.
pub fn secret(env: &BTreeMap<String, String>, name: &str) -> Option<String> {
    if name.is_empty() {
        return None;
    }
    env.get(name).filter(|v| !v.is_empty()).cloned()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
    }

    #[test]
    fn defaults_are_valid_and_local_only() {
        let c = Config::load(None, &BTreeMap::new()).unwrap();
        assert_eq!(c.server.host, "127.0.0.1");
        assert_eq!(c.ui.hit_ttl_seconds, 10);
        assert_eq!(c.build.system_depth, 2);
        assert_eq!(c.events.index_subject_prefix, "ragnar.index");
    }

    #[test]
    fn environment_overrides_any_key_with_typed_values() {
        let c = Config::load(
            None,
            &env(&[
                ("KG__UI__HIT_TTL_SECONDS", "15"),
                ("KG__RAGNAR__REPOS", "[\"shop-*\"]"),
                ("KG__SERVER__HOST", "0.0.0.0"),
                ("KG__RAGNAR__WAIT_REPLICA", "false"),
            ]),
        )
        .unwrap();
        assert_eq!(c.ui.hit_ttl_seconds, 15);
        assert_eq!(c.ragnar.repos, vec!["shop-*"]);
        assert_eq!(c.server.host, "0.0.0.0");
        assert!(!c.ragnar.wait_replica);
    }

    #[test]
    fn environment_text_keeps_the_type_of_the_key() {
        let c = Config::load(
            None,
            &env(&[
                ("KG__RAGNAR__MCP_CLIENT_NAME", "2024"),
                ("KG__SERVER__ALLOWED_HOSTS", "kg.local, 127.0.0.1"),
                ("KG__RAGNAR__REPOS", "cartservice"),
            ]),
        )
        .unwrap();
        assert_eq!(c.ragnar.mcp_client_name, "2024");
        assert_eq!(c.server.allowed_hosts, vec!["kg.local", "127.0.0.1"]);
        assert_eq!(c.ragnar.repos, vec!["cartservice"]);
        assert!(Config::load(None, &env(&[("KG__SERVER__PORT", "http")])).is_err());
    }

    #[test]
    fn file_then_environment() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("kg.toml");
        std::fs::write(&p, "[server]\nport = 9000\n[ui]\nhit_ttl_seconds = 20\n").unwrap();
        let c = Config::load(Some(&p), &env(&[("KG__UI__HIT_TTL_SECONDS", "30")])).unwrap();
        assert_eq!((c.server.port, c.ui.hit_ttl_seconds), (9000, 30));
    }

    #[test]
    fn rejects_bad_values_and_unknown_keys() {
        for (k, v) in [
            ("KG__UI__HIT_TTL_SECONDS", "0"),
            ("KG__BUILD__SYSTEM_DEPTH", "0"),
            ("KG__UI__LANG", "fr"),
            ("KG__EVENTS__INDEX_SUBJECT_PREFIX", "ragnar.>"),
            ("KG__UI__NOPE", "1"),
            ("KG__BAD", "1"),
            ("KG__SERVER__ALLOWED_HOSTS", "[]"),
        ] {
            assert!(Config::load(None, &env(&[(k, v)])).is_err(), "{k}={v} should fail");
        }
    }

    #[test]
    fn globs_like_the_ragnar_acl() {
        assert!(glob_match("*", "anything"));
        assert!(glob_match("shop-*", "shop-cart"));
        assert!(!glob_match("shop-*", "cart"));
        assert!(glob_match("c?rt", "cart"));
        assert!(glob_match("*service", "cartservice"));
        assert!(!glob_match("", "x"));
    }
}

#[cfg(test)]
mod example_file {
    #[test]
    fn the_example_file_is_valid_and_matches_the_defaults() {
        let p = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("kg.example.toml");
        let c = super::Config::load(Some(&p), &Default::default()).unwrap();
        let d = super::Config::default();
        assert_eq!(c.server.port, d.server.port);
        assert_eq!(c.activity.batch_ms, d.activity.batch_ms);
        assert_eq!(c.ragnar.repos, d.ragnar.repos);
        assert_eq!(c.build.db_path, d.build.db_path);
    }
}
