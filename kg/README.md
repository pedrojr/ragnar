# kg: the universe of knowledge

kg draws the ragnar index as a universe and shows the MCP calls as they happen. Each repository is a galaxy, each folder a star system, each file a star, each symbol a planet and each SQL table a nebula. When an agent asks the ragnar MCP server something, the places the answer came from blink for a few seconds. Hover a star to see which call read it.

[Português (Brasil)](README.pt-BR.md) · [ragnar](../README.md)

![kg showing Online Boutique: agents ask the MCP server and the files they read blink](docs/kg.gif)

kg also records every call in its own database and ranks the most read files, folders and symbols. Those rankings point to what a cache in front of the MCP server would serve first.

It runs beside the ragnar infrastructure as one Rust process and never sits in the path of a search. It reads the index from a read replica, listens to the events ragnar already publishes on NATS, and calls the MCP server only when you ask a question from its sidebar. If any of those is down, kg keeps serving the last universe it built.

## How it works

```mermaid
flowchart LR
    indexer[ragnar indexer] -- "ragnar.index.*" --> nats[NATS]
    mcp[ragnar MCP server] -- "ragnar.mcp.*.*" --> nats
    replica[(Read replica)] -- "ragnar_reader, read only" --> kg[kg serve]
    nats --> kg
    kg -- "list_repos and sidebar questions, kg token" --> mcp
    kg --> kgdb[(kg.db: universe and search)]
    kg --> act[(activity.db: calls and statistics)]
    kg -- "HTTP and server-sent events" --> browser[Browser, WebGL2]
```

1. When the indexer commits a repository, it publishes `ragnar.index.<repo>` with the commit and the WAL position. kg waits until the replica has replayed that position, reads the repository in one read-only transaction and swaps its galaxy. A poller every 60 seconds catches what an event missed.
2. Each MCP call publishes where it read, one message per repository. kg drops repositories its token may not see, sends the rest to the open pages and queues it for `activity.db`.
3. The browser lays the universe out by hash, so the same index always gives the same picture and a new file does not move the others. It draws with WebGL2 and needs no build step and no library.

What kg reads from ragnar is in [Index events](../docs/mcp.md#index-events) and [Graph access events](../docs/mcp.md#graph-access-events).

## Try it

The demo indexes [Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo) (Apache-2.0), eleven microservices in Go, C#, Node.js, Python and Java, as one repository per service. You need Docker, git and [uv](https://docs.astral.sh/uv/).

```bash
bash kg/example/up.sh                  # ragnar (Compose project kg-demo) and kg
uv run python kg/example/traffic.py    # three agents ask questions for 3 minutes
```

Open <http://127.0.0.1:8090>. The first index takes a few minutes; each galaxy appears as its service is indexed. `bash kg/example/down.sh` stops everything, and `-v` also removes the data.

The demo runs on its own host ports (MCP 18080, NATS 24222, Postgres 25432, embedder 18001), so it does not collide with a ragnar Compose project or the Kubernetes example. Its passwords, tokens and clones stay in `kg/example/work/`, which git ignores.

## Next to your ragnar

1. Give kg its own MCP client, with the repositories it may draw:

   ```bash
   uv run ragnar token --name kg --repos "*"
   ```

   Add the printed entry to ragnar's `acl.json`, restart `ragnar-mcp` (it reads the ACL at start), and keep the token for `KG_MCP_TOKEN`.

2. Turn on the index events of the indexer, if they are off: `RAGNAR__EVENTS__PROVIDER=nats` on the indexer, as in `example/compose.yaml`. Without them kg still updates, through its poller.

3. Start kg on ragnar's Compose network:

   ```bash
   KG_MCP_TOKEN=... docker compose -f kg/compose.yaml --env-file example/.env up -d --build
   ```

   `RAGNAR_NETWORK` names another network (default `ragnar_default`).

Without Docker: `cargo run --release -- serve --config kg.toml` from `kg/`, with `KG_DSN_READ` pointing at a replica, or at the primary with `wait_replica = false`. Copy [kg.example.toml](kg.example.toml) to start. `kg check` tests the database, NATS and the MCP token, and fails when the MCP server lists repositories the database does not have, which happens when two environments answer on one port.

## Using it

The mouse and the zoom work together. Far away, hovering picks a galaxy; closer, a folder; up close, a file. The focus dims everything else. Links it uses turn blue, and links that use it turn pink.

Names come in as you zoom in, so you can find files and groups by eye:

| Zoom | Shows |
| --- | --- |
| Far | Repository names, with files, symbols and commit |
| Middle | Folder names, with their number of files and main languages |
| Close | File names, biggest first, never covering each other |
| Closer | Under each name, the file summary written by ragnar (when summaries are on) or its main symbols |
| Very close | Symbol names |

Files that blink jump the queue, so the place an agent is reading gets its name first. The tooltip keeps the full detail: path, last call (when, which client, which tool, how long), and what the file uses and what uses it.

The sidebar has five tabs:

| Tab | What it does |
| --- | --- |
| Terms | Searches file, folder, symbol and table names in kg.db and flies to the result |
| MCP | Asks `search_code`, `find_symbol`, `find_references` or `trace_flow` with the kg token. Results open on the map, and a `trace_flow` path is drawn |
| Activity | The last 200 MCP messages, one per repository a call touched. Click one to blink it again, or open its payload |
| Stats | Calls per hour, time per tool (average and p95), the most read files, folders, symbols, repositories and clients, and the cache candidates |
| Settings | Blink duration, links, the distance between items at each level and per repository, which names to show, language |

Settings stay in the browser. The defaults come from `kg.toml`. The page draws up to 120 galaxies; past that it says so, and `ragnar.repos` narrows the list.

## Statistics and cache candidates

`activity.db` is a separate SQLite file. The NATS reader puts each call on a bounded queue and goes on; one thread writes what arrived every 250 ms in one transaction. When the queue is full, new calls are dropped and counted, so a burst never slows kg down, and the MCP server never waits for kg anyway. Calls older than `activity.retention_days` are deleted.

| Endpoint | Returns |
| --- | --- |
| `GET /api/stats?hours=24&repo=` | Calls, calls per hour, time per tool, top files, folders, symbols, repositories and clients |
| `GET /api/stats/hot?hours=24&min_calls=3` | Files and folders read by at least `min_calls` calls: candidates for a cache in front of the MCP server |

Ragnar publishes one message per repository a call touched, and kg counts messages: a call that read three repositories counts once in each. A file is ranked by how many calls read it, then by how many times. The number of distinct clients tells a hot spot of one agent from one the whole team reads.

## Configuration

`kg.toml`, or the environment with `KG__<SECTION>__<KEY>`, such as `KG__UI__HIT_TTL_SECONDS=15`. A variable takes the type of its key: text stays text, and a list takes `["a", "b"]` or `a, b`. See [kg.example.toml](kg.example.toml).

| Key | Default | Meaning |
| --- | --- | --- |
| `server.host`, `server.port` | `127.0.0.1`, `8090` | Where kg listens |
| `server.allowed_hosts` | `["127.0.0.1", "localhost"]` | `Host` headers accepted, without the port |
| `server.ui_token_env` | `KG_UI_TOKEN` | Variable with the token that opens kg to the network |
| `server.web_dir` | `""` | Serves the page from this folder instead of the binary, for development |
| `ragnar.dsn_env` | `KG_DSN_READ` | Variable with the DSN of the read replica (`ragnar_reader`) |
| `ragnar.mcp_url` | `http://127.0.0.1:8080/mcp` | The ragnar MCP server |
| `ragnar.mcp_token_env` | `KG_MCP_TOKEN` | Variable with the token of the `kg` client |
| `ragnar.mcp_client_name` | `kg` | That client's name in `acl.json`: its calls blink in cyan |
| `ragnar.repos` | `["*"]` | Globs that narrow what the token sees |
| `ragnar.wait_replica` | `true` | Wait for the replica to replay an event's WAL position. `false` when reading the primary |
| `events.nats_url` | `nats://127.0.0.1:14222` | NATS server |
| `events.user_env`, `password_env`, `token_env` | `KG_NATS_*` | NATS credentials, read when set |
| `events.mcp_subject` | `ragnar.mcp.>` | MCP calls |
| `events.index_subject_prefix` | `ragnar.index` | Index events: the prefix and `<prefix>.>` |
| `events.max_hits_per_second` | `200` | Messages shown live per second; the rest are counted and left out of the page, but still recorded in `activity.db` |
| `build.poll_seconds` | `60` | Poller interval |
| `build.acl_poll_seconds` | `600` | How often `list_repos` is read again |
| `build.debounce_seconds` | `5` | Events of one repository within this window become one rebuild |
| `build.system_depth` | `2` | Folder levels that make a star system: `src/billing/invoice/x.py` belongs to `src/billing` |
| `build.db_path` | `data/kg.db` | The universe and the term search |
| `activity.db_path` | `data/activity.db` | Calls and statistics |
| `activity.retention_days` | `30` | Days of calls kept |
| `activity.queue` | `50000` | Calls waiting for the writer |
| `activity.batch_ms` | `250` | How long the writer gathers calls before a transaction |
| `activity.recent` | `200` | Calls kept in memory for the Activity tab |
| `ui.hit_ttl_seconds` | `10` | How long a node blinks, 1 to 120 |
| `ui.lang` | `auto` | `en`, `pt-BR`, or the browser's language |

Without `KG_MCP_TOKEN`, kg shows every indexed repository and the MCP tab is off. Use that only on your own machine.

## Security

- kg reads ragnar with `ragnar_reader` in a read-only session. It writes only its own two files.
- The galaxies are what `list_repos` returns for the kg token, narrowed by `ragnar.repos`. Events, search results, cross-repository links and answers from other repositories never reach the page. kg keeps the last list for when the MCP server is down.
- The MCP token stays on the server. The browser never sees it.
- Listening on `127.0.0.1` does not stop a page in the same browser from reaching kg through DNS rebinding. So every route except `/healthz`, `/readyz` and `/metrics` checks the `Host` header against `server.allowed_hosts`, kg sends no CORS headers, and `/api/ask` takes only `application/json`, which forces a preflight.
- To open kg to the network, set `KG_UI_TOKEN` and add the public host to `allowed_hosts`. The browser sends the token once to `POST /login` and gets an `HttpOnly`, `SameSite=Strict` cookie that every `/api` route needs.
- Text from the index, NATS and the MCP server is written with `textContent`, never as HTML, and the page has a strict Content Security Policy.
- No metric carries a repository name or a path.

## Operation

| Route | Purpose |
| --- | --- |
| `GET /healthz` | The process is up |
| `GET /readyz` | `kg.db` answers |
| `GET /metrics` | Prometheus: builds, events shown, hidden, throttled and invalid, calls recorded and dropped, open pages, dependencies up |

kg scales apart from ragnar. Each instance keeps its own `kg.db` and `activity.db`, so give each one its own volume. It needs no more than one CPU core: the heavy work happens once per index change.

On a restart kg serves the universe in `kg.db` at once and rebuilds what changed in the background. `Ctrl+C` and `docker stop` end open event streams, so it stops in a second or two.

## Development

```bash
cd kg
cargo test                 # unit tests, the MCP reply readers against ragnar's own output
cargo clippy --all-targets
```

The readers of the MCP replies run against fixtures that ragnar's renderers write. In the ragnar repository, `tests/test_kg_contract.py` fails when a reply format changes, and `KG_UPDATE_FIXTURES=1 uv run pytest tests/test_kg_contract.py` writes them again. The same test checks that `src/families.json` matches ragnar's language families.

`server.web_dir = "web"` serves the page from the folder instead of the binary, so a change to `web/` shows on reload.
