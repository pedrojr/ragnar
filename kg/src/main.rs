use std::path::PathBuf;

use anyhow::Result;
use clap::{Parser, Subcommand};

use kg::config::{Config, env_map, secret};

#[derive(Parser)]
#[command(name = "kg", version, about = "The ragnar index drawn as a universe, with the MCP calls shown live")]
struct Cli {
    /// kg.toml; every key can also come from KG__<SECTION>__<KEY>
    #[arg(long, global = true, env = "KG_CONFIG")]
    config: Option<PathBuf>,
    #[command(subcommand)]
    cmd: Cmd,
}

#[derive(Subcommand)]
enum Cmd {
    /// Serves the page, keeps the graph current and records the MCP calls
    Serve,
    /// Builds the graph once (one repository or all) and exits
    Build { repo: Option<String> },
    /// Checks the database, NATS and the MCP server, and that the MCP and the database are one environment
    Check,
}

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::try_from_env("KG_LOG").unwrap_or_else(|_| "info".into()))
        .with_target(false)
        .with_ansi(std::io::IsTerminal::is_terminal(&std::io::stdout()))
        .init();
    let cli = Cli::parse();
    let rt = tokio::runtime::Builder::new_multi_thread().enable_all().build().expect("tokio runtime");
    if let Err(e) = rt.block_on(run(cli)) {
        eprintln!("error: {e:#}");
        std::process::exit(1);
    }
}

async fn run(cli: Cli) -> Result<()> {
    let cfg = Config::load(cli.config.as_deref(), &env_map())?;
    match cli.cmd {
        Cmd::Serve => kg::serve(cfg).await,
        Cmd::Build { repo } => {
            let (app, _jobs) = kg::make_app(cfg)?;
            let n = kg::builder::build_now(app, repo).await?;
            println!("built {n} galaxies");
            Ok(())
        }
        Cmd::Check => check(cfg).await,
    }
}

async fn check(cfg: Config) -> Result<()> {
    let env = env_map();
    let mut failed = false;
    let mut indexed = Vec::new();
    match secret(&env, &cfg.ragnar.dsn_env) {
        None => {
            println!("database: {} is not set", cfg.ragnar.dsn_env);
            failed = true;
        }
        Some(dsn) => match kg::source::connect(&dsn).await {
            Ok(c) => match kg::source::poll(&c).await {
                Ok((states, lsn, _)) => {
                    indexed = states.iter().map(|s| s.repo.clone()).collect();
                    println!(
                        "database: ok, {} repositories, {}",
                        indexed.len(),
                        lsn.map_or("primary".to_string(), |l| format!("replica at {l}"))
                    );
                }
                Err(e) => {
                    println!("database: {e:#}");
                    failed = true;
                }
            },
            Err(e) => {
                println!("database: {e:#}");
                failed = true;
            }
        },
    }
    let mut opts = async_nats::ConnectOptions::new().connection_timeout(std::time::Duration::from_secs(5));
    if let (Some(u), Some(p)) = (secret(&env, &cfg.events.user_env), secret(&env, &cfg.events.password_env)) {
        opts = opts.user_and_password(u, p);
    } else if let Some(t) = secret(&env, &cfg.events.token_env) {
        opts = opts.token(t);
    }
    match opts.connect(cfg.events.nats_url.as_str()).await {
        Ok(_) => println!("nats: ok at {}", cfg.events.nats_url),
        Err(e) => {
            println!("nats: {e} (kg still works: the poller keeps the graph current, without live MCP calls)");
        }
    }
    let token = secret(&env, &cfg.ragnar.mcp_token_env);
    if token.is_none() {
        println!("mcp: {} is not set (every indexed repository is shown; the MCP tab is off)", cfg.ragnar.mcp_token_env);
    } else {
        let c = kg::mcp::Client::new(&cfg.ragnar.mcp_url, token)?;
        match c.list_repos().await {
            Ok(list) => {
                println!("mcp: ok, the kg token sees {} repositories", list.len());
                let unknown: Vec<_> = list.iter().filter(|r| !indexed.contains(r)).collect();
                if !indexed.is_empty() && !unknown.is_empty() {
                    println!(
                        "warning: the MCP server lists repositories this database does not have ({}): \
                              they may be two environments (Compose and Kubernetes on one port?)",
                        unknown.iter().map(|s| s.as_str()).collect::<Vec<_>>().join(", ")
                    );
                    failed = true;
                }
            }
            Err(e) => {
                println!("mcp: {e:#}");
                failed = true;
            }
        }
    }
    if failed {
        anyhow::bail!("check failed");
    }
    Ok(())
}
