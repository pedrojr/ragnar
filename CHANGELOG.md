# Changelog

All notable changes are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

[Português (Brasil)](CHANGELOG.pt-BR.md)

## [Unreleased]

### Fixed

- A `project` key that is text instead of a table in a config file stops with a clear error, not a Python `TypeError`.
- `ragnar smoke` shows the repository's own `list_repos` line, not the first one in the list.

## [0.3.0] - 2026-12-03

### Added

- Index events: `ragnar index`, `sync`, `remove` and `link` publish `ragnar.index.<repo>` (and `ragnar.index` after a link) on NATS once the index is committed, with the commit and the WAL position. New key `events.index_subject_prefix`. See [Index events](docs/mcp.md#index-events).
- [kg](kg/README.md), a Rust service that draws the index as a universe of knowledge, blinks the places each MCP call read, names files and folders as you zoom in, and records the calls in its own database with statistics of the most read areas. The demo indexes Online Boutique, one repository per microservice.
- ACBr in the benchmark: a large legacy Delphi project in Portuguese, with two new curated categories, `crosslang` (English question, Portuguese code) and `mixed` (Portuguese with English terms).
- An Ollama service in `benchmark/compose.yaml`, under the `summaries` profile, with an 8192-token context.

### Changed

- A file summary in the results gives its place to the best code chunk of the same file, when the search found one. Before, a summary in first place could push the code with the answer out of the results. The confidence of the search still counts the lists that ranked the summary.
- MCP tools return text only, with no output schema, and the server instructions are shorter: less definition text goes with each model turn.
- When the embedder does not answer, `search_code` in `hybrid` mode searches with the word, symbol and literal lists and tells the agent the search is degraded, instead of failing. `ragnar_search_degraded_total` counts these searches.
- The scripted grep arm of the benchmark drops Portuguese stopwords too, so Portuguese questions no longer grep for words such as `com` and `dos`.
- The benchmark report and READMEs cover search only, on 9 projects with ACBr. The 2026-11-14 real-agent run, on older code, is no longer in the results.
- `benchmark/bench.py evaluate --repo` keeps the rows of the other repositories.
- The documentation no longer recommends `retrieval.graph_weight` for cross-file flows: it was neutral or worse in the benchmark.
- The summaries guide explains Ollama's context length and request queue.
- Version 0.3.0. The example images are tagged `0.3.0`.

### Fixed

- The graph list query (`retrieval.graph_weight`) computes its neighbor set once per search. Before, the planner ran it again for every chunk, and a search on gin took 25 to 45 s.

## [0.2.0] - 2026-11-18

### Added

- Code graph edges between repositories (kind `xref`, migration 010): a routine that names a declaration of another indexed repository, in the same language family, is linked to it. `call_graph`, `find_references`, `trace_flow`, `repo_map` and the graph list of `search_code` follow these edges within the repositories the token may read. Each indexing run links its repository and then rescans, in the others, only the files that hold names that appeared or left; `ragnar sync` does the others once per pass. An edge whose declaration is in a repository the token cannot read is not shown. After upgrading, run `ragnar link` once: repositories that do not change are not linked until then.
- `ragnar gc` removes unused cached summaries, embedding checkpoints of runs that never resumed, and cross-repository names of repositories no longer indexed. Rows younger than `--older-than` (7 days) stay.
- `ragnar remove <repo>` takes a repository out of the index, and the other repositories' edges to it with it. `--dry-run` only counts.
- ACL globs: `"repos": ["billing-*"]` allows every repository whose name matches, including ones indexed later.
- Graph access events (`[events]`, extra `events`): the MCP server publishes to NATS where each tool call read the index, one message per repository on `ragnar.mcp.<repo>.<tool>`, without the query text. The NATS servers of the example take no credentials: keep them private. Publishing never blocks a call; when NATS is down, messages are dropped and counted in `ragnar_events_total`. The example Compose and Kubernetes run a NATS server with events on.

### Changed

- Version 0.2.0. The example images are tagged `0.2.0`.

## [0.1.0] - 2026-11-17

### Added

- Claude Code plugin at the repository root, with the `ragnarize`, `search`, `index`, `evaluate`, `tune`, `maintain` and `infra` skills.
- `.ragnar/config.toml` settings with presets, validation and per-layer overrides.
- Language profiles for Python, JavaScript, TypeScript, Java, Kotlin, C#, Go, Rust, C, C++, PHP, Ruby, Swift, Scala, Bash, SQL and Delphi.
- Delphi support: UTF-16 and CP-1252 sources, unit and method symbols, and form parsing.
- Configurable retrieval: weighted fusion, symbol boost, reranking, multi-query, HyDE, contextual retrieval, diversity, neighbor chunks and a token budget.
- `ragnar init` and `ragnar doctor`, including a managed `.gitignore` block.
- `ragnar sync` and an index worker that follows repository branches.
- `ragnar eval`, with variant comparison and context token estimates.
- Reference infrastructure in `example/`, with CI templates.
- Documentation in English and Brazilian Portuguese.
- `find_references`, `file_outline` and `read_code` MCP tools. `find_symbol` takes qualified names and matches any part of a name.
- Whole-file list in the fusion (`retrieval.file_weight`), and references for hits beyond the token budget (`retrieval.reference_hits`).
- `index.secret_action`, to leave files with findings out instead of stopping the run. Server scope only.
- `benchmark/`: before and after comparison on pinned open source projects in Delphi, Java, C# and Go.
- Binary Delphi forms (`TPF0`) are read as text, and image data in text forms stays out of chunks and the size limit.
- `llm.provider` and `summaries.provider` (`openai`, `ollama`, `anthropic`), with default URLs and models. The `anthropic` provider calls the Messages API, for Claude Haiku.
- `[summaries]` takes its own `provider`, `url`, `model` and `api_key_env`, falling back to `[llm]`, plus `language` for the language of the summaries.
- `summaries.exclude` on the server and `index.summary_exclude` in a repository leave folders out of file summaries.
- `ragnar summarize`, to preview summaries of local files with the configured model.
- [File summaries](docs/summaries.md) guide.
- `summaries.timeout` (300 seconds): summaries run at index time and no longer share the short `llm.timeout` that guards searches.
- `ragnar search --kind`, the same filter `search_code` has.
- `exclude` per repository in `repos.toml`.
- An interrupted first index resumes from its embedding checkpoint (migration 006).
- `RAGNAR_BENCH_SUITE` and `RAGNAR_BENCH_DSN` run the benchmark on a private suite, and `benchmark/summarize_suite.py` publishes its aggregates only.
- `RAGNAR_EMBED_THREADS` and `RAGNAR_EMBED_MEMORY` in the example infrastructure.
- `retrieval.rank_normalization`, the length discount of lexical ranking, formerly a constant.
- String literals (messages, form captions, SQL) get their own lexical field and a literal list in the fusion (`retrieval.literal_weight`). The list runs only when the question quotes text, and all quoted words must appear in the literals. Migration 007 rewrites `code_chunk`, and the chunker version change triggers a full reindex that reuses vectors.
- Delphi event handlers carry the component, class, caption and form of the controls that fire them, so screen words reach the `.pas`. Words for screen parts (botão, grade, duplo clique) also search the names code gives them.
- Excerpts (`retrieval.excerpts`, on by default): hits after the first keep only numbered lines around the query words, so more hits fit the token budget. `search_code` tells agents to read line ranges instead of whole files.
- `retrieval.doc_weight` scales documentation hits in the fusion, so overview documents stop taking the first place from code. It defaults to 0.5: +0.02 of MRR on the public benchmark, neutral on a large Delphi monorepo.
- Code graph (migration 008): the indexer links routines to the declarations they name, form events to their handlers, and routines to the tables their SQL reads or writes. New MCP tools `call_graph`, `trace_flow` and `find_table_usage`; `find_references` answers from the graph when it can. `retrieval.graph_weight` adds the graph neighbors of the best hits to the fusion (off by default).
- `search_code` marks results with `confidence="low"` and a short note when only one retrieval method found the top hit. Nothing is hidden.
- `repo_map` MCP tool: the files of a folder that the rest of the code refers to most, with their main declarations.
- File summaries (`[summaries]`, off by default, migration 009): a chat model writes two or three sentences per code file in the words a team would use, searched as chunks of kind `summary`. Cached by file content.
- `ragnar stats`: a usage report from the MCP audit lines (calls, tokens, empty and low-confidence searches, repeated questions), and with `--labels`, questions from real use: a search followed by `read_code` on a file it returned. Audit lines now carry the paths a search returned.
- `RAGNAR_STATEMENT_TIMEOUT` (default `30s`) caps each query of the MCP server, and its connections are read-only in the session as well as in the role.
- `RAGNAR_LOCAL_EMBED_MODEL` names the model baked into the example's embedder, apart from the model searches use.
- Agent runs in `benchmark/agent.py` include the questions with no answer in the repository, where the agent must answer NOT FOUND, and count invented citations: a cited file or line that does not exist at the snapshot. `--rescore` scores saved answers again without model calls, and `--category` and `--split all` pick the questions.

### Changed

- `ragnar init` writes the search rules into a managed block in `AGENTS.md`, and in `CLAUDE.md` when the project has one, by default. `--no-agent-notes` turns it off; `--agents-md` still parses. A rerun updates the block and replaces the older appended note. `ragnar doctor` warns when neither file has the rules.
- The plugin's `SessionStart` hook also runs after `/clear`, resume and compaction, and tells the agent that the project is indexed and that the `search` skill picks the tool. A new `PreToolUse` hook adds a one-line reminder of the index tools to the first `Grep`, `Glob` or shell search of a session. Both run only in projects with `.ragnar/config.toml` and never block a call.
- The `search` skill starts with three questions that pick between local tools and the index, covers shell `grep`, `rg` and `find`, and says how to check a low-confidence or possibly stale hit.
- **Breaking:** a project keeps Ragnar's files in two folders. `.ragnar/` is committed and holds `config.toml` (formerly the root `ragnar.toml`) and the golden questions in `eval/`. `.rag/` is ignored by git and holds `config.local.toml` (formerly `ragnar.local.toml`), a `.env` file the CLI loads, and generated reports. Ragnar no longer reads the root files, and `ragnar doctor` points them out. The `mcp` and `embedder` commands never load `.rag/.env`.
- `ragnar init` writes every key a repository can set into `.ragnar/config.toml`, commented out with its default, and creates the `.rag/` templates. `ragnar eval run` saves its report to `.rag/eval/report.json` by default.
- **Breaking:** renamed the project from `raglib` to Ragnar, including the CLI, environment variables, database, roles and images. Indexes built by the prototype must be rebuilt.
- The secret scan runs on normalized text, so it covers UTF-16 sources.
- `index.max_file_kb` defaults to 2048, and runs report what they leave out and why.
- Lexical ranking weighs terms by rarity, drops English and Portuguese stopwords, and matches by light stemming.
- Portuguese suffixes and accents no longer split a word from its variants, in queries and in identifiers.
- The whole-file list ranks files by BM25 over chunk counts, with a length penalty. `retrieval.file_weight` defaults to 2.0 and `retrieval.rrf_k` to 30.
- The secret scan reads forms as indexed, so image data no longer raises findings.
- History questions drop ticket prefixes and commit types from their subjects.
- `balanced` now returns 5 hits within 2,000 tokens, and `economy` 3 hits within 1,000: in real agent sessions, at 4,000 tokens the agent read more context than it needed.
- The agent note and the MCP instructions tell agents when to start with the index. With the previous wording, agents kept using grep.
- Reindexing reuses the vectors of unchanged chunks, and texts reach the embedder sorted by length.
- Migration 005 rewrites `code_chunk`, which rebuilds the vector index. Expect it to take a while on large indexes, and give parallel builds enough shared memory.
- `ragnar sync --watch` rereads `repos.toml` before each pass, so new repositories need no restart. A file that stops parsing keeps the previous list.
- Agent instruction files (`AGENTS.md`, `CLAUDE.md`, Copilot and Cursor rules) stay out of the index unless `index.index_agent_notes` is set: agents already read them, and they matched almost any question.
- The chunk total behind term rarity is cached until an indexer writes, instead of counted on every search.
- `index.include` and `index.exclude` accept a directory written with a trailing `/`, as `index.summary_exclude` does. Files already indexed under such a directory leave the index with `ragnar index --full`.
- In the Kubernetes example, the MCP server and the worker read `server.toml`, and `scripts/up.sh` passes the model keys from `.env` to them. `k8s/base/embed.env` holds every embedding setting, the URL included.
- History questions skip commit messages that say nothing, and drop from their answers the files changed by more than 5% of the commits. The benchmark also reports whether any right file is in the top 10 (`hit10`) and records the confidence of each search.
- **Breaking:** run inside a project, the CLI ignores `url`, `api_key_env` and `provider` in the committed `.ragnar/config.toml`, plus `index.secret_scan` and `index.secret_action`, and warns about them. A cloned repository could point embeddings at its own server with any key variable, or turn the secret scan off. Move those keys to `.rag/config.local.toml`; a file named by `RAGNAR_CONFIG` is still read in full.
- The chunker version changed, so indexes rebuild in full on the next run. Unchanged chunks keep their vectors.

### Fixed

- Contextual retrieval sends the model the text the indexer reads: legacy encodings decoded and form image data left out. A cp1252 file used to reach the model with replacement characters.
- The CI templates in `example/ci/` pin Ragnar to a commit in `RAGNAR_REF` instead of installing it from `main`.
- The CLI no longer trusts a `.rag/config.local.toml` or `.rag/.env` that git tracks. A repository can commit them even though `.gitignore` names them, and a clone could then point embeddings at another server. A tracked `config.local.toml` gets the rules of `.ragnar/config.toml`, a tracked `.env` is not loaded, and `ragnar doctor` fails on either.
- The grep baseline of `ragnar eval` keeps paths that hold `:`. It used to cut them at the second colon.
- Each file summary reaches the cache as the model returns it, and a failed model call leaves only that file without a summary. Before, one timeout stopped the whole indexing run and lost every summary already written. After three failed calls in a row, the run stops, so a model that is down does not leave every changed file without a summary.
- An error in one repository of `ragnar sync`, from the database or unexpected, no longer stops the worker: the other repositories and the next pass still run.
- A repository's `.ragnar/config.toml` can no longer hang or crash the index worker. `[index]` sizes must be positive, `legacy_encoding` must name a known encoding, and `[index]` and `[project]` must be tables.
- Fetches and clones give up on a stalled connection instead of freezing the worker.
- A malformed Delphi form no longer stops the index worker. A negative length in a binary form looped forever, and a character code outside Unicode or a form nested too deep raised an error that failed the whole repository. Now the form stays as it is, the bad code is dropped, and any file that still cannot be read is left out and counted as `unreadable`. The example CronJob has `activeDeadlineSeconds`, so one stuck run cannot block the later ones.
- Files without a grammar, documents and form components are cut to the chunk budget like code. One long line, such as a SQL dump with an extended `INSERT`, used to become a single chunk that Postgres refused (`string is too long for tsvector`), failing the repository on every run. The chunker version change triggers a full reindex.
- A file above `index.max_file_kb` is skipped before it is read, so a large dump no longer takes hundreds of megabytes of memory. Forms get 16 times the limit on disk, for the image data they drop. Files left out of the index for any reason also stay out of the secret scan, so a sample key in a generated file no longer stops the repository.
- A form skipped as too large no longer lends its control and event words to the handlers in its `.pas`. This only affects forms above `index.max_file_kb` after their image data is dropped.
- On Windows and macOS, the secret scan sees files whose names differ only in case, and accepts names Windows cannot write, such as `what?.txt`. Before, `cfg.py` overwrote `Cfg.py` in the scan folder and a key in it went unscanned, and an invalid name stopped the repository on every run.
- Files whose names are not UTF-8, such as a name committed in cp1252 by an old Git for Windows, are reported with a hint to rename them. Before, they were left out without a word.
- `index_state.skipped` lists each file left out with its reason (`too large`, `generated`, `secret`, `unreadable`, `name not UTF-8`, `unsafe path`...), instead of a count per reason. An incremental run keeps the files skipped by earlier runs and drops the ones it sees changed or deleted, so the list always describes the indexed commit.
- The line-window chunker no longer repeats the pieces of a long line that falls in the overlap of two windows.
- `index.legacy_encoding` must be a text encoding: `hex` or `rot13` passed the check and failed every run later.
- Chunking a large data literal (a byte array, a constant table) takes linear time. A 1 MB array took close to two minutes.
- Line numbers of windows, documents, forms and graph edges count only `\n`. A form feed used to shift every line after it.
- `ragnar init` counts accented file names when it detects languages, and `ragnar init-env` writes `.env` only after it reads `acl.json`.
- `ragnar eval` reads accented file names as they are. Git quoted them, so the golden set and the grep baseline left them out.
- `ragnar init-env` keeps the clients added by hand to `acl.json` and replaces only its own two entries. `ragnar token --repos "a, b"` no longer stores `" b"`.
- With `retrieval.graph_weight` on, graph neighbors honor `path_prefix` and `kind` like the other lists.
- Tree paths with `..`, a leading `/` or a control character such as a newline are left out of the index, and the secret scan refuses to write outside its folder. Git hosts reject such trees, but a local source or a host without fsck could carry one.
- `search_code` calls the embedder, the chat model and the reranker without holding a database connection, and waits at most 10 seconds per query vector. Before, a stalled embedder could take every pooled connection and fail the readiness check of every MCP replica.
- `exclude` in `repos.toml` and `repos` in the ACL must be lists. A string used to become its characters, so `"vendor/*"` excluded every file through its `*`.
- `project.languages` must name known languages, such as `python`, instead of indexing nothing for an unknown name.
- `ragnar init` keeps the line endings of `AGENTS.md`, `CLAUDE.md` and `.gitignore`, and leaves the file alone when its Ragnar markers are incomplete or out of order.
- The `PreToolUse` hook recognizes shell searches after a quoted argument, and still shows its reminder when the hook input has no session id.
- Every MCP tool that returns repository text labels it as data, and file summaries and contextual notes no longer let file content close the tags that frame it in the prompt.
- Accented words stay whole in the lexical index.
- Comments stay with the declaration that follows them.
- Folders named `build`, `target` or `Win32` no longer hide real sources.
- Delphi units the grammar cannot parse keep their routine boundaries and symbols.
- Oversized literals split into chunks that fit the budget.
- Chunks holding a whole file now name its declarations, and C# files their namespace.
- A 4xx from the embedder is a clear error, and retries back off.
- The token budget skips a hit that does not fit and keeps the smaller hits after it.
- The grep baseline keeps accented words whole and also searches their unaccented form, so Portuguese questions get a fair comparison.
- `ragnar migrate --resize-embeddings` also clears the code graph. Before, a token that listed a repository by name could still read its old edges.
- `ragnar sync --repo` applies to every pass of `--watch`, and a name missing from `repos.toml` is an error.
- `ragnar stats` reads audit lines with a prefix, such as the output of `docker compose logs`.
- `ragnar smoke` and `ragnar load` report a missing `RAGNAR_MCP_TOKEN` as an error message.
- A contextual note stays on one line, so `read_code` and excerpts keep the right line numbers.
- The Kubernetes migration Job reads the embedding dimension from `embed.env`.
- `scripts/index.sh --target k8s` runs the indexer in a temporary pod, through the Services. Before, it went through `kubectl port-forward`, which exits when Postgres closes a forwarded connection, so the run failed after its first queries. A local clone travels as a git bundle.
- `scripts/index.sh` under Compose uses `server.toml`, like the worker, so the worker's next pass does not reindex in full.
- An unreachable database is an error message from the CLI, not a traceback.
- A NUL byte anywhere in a file marks it binary. Past the first 8 KB it reached the final `COPY`, and Postgres refused the whole run on every pass.
- A code chunk that ends on a newline no longer reports one line too many, and a comment on the line of a statement stays in that statement's chunk.
- Two files with the same bytes but different grammars, such as `a.js` and `b.ts`, no longer share a parse tree.
- A mirror follows a new URL for its name in `repos.toml`, and a clone that stops halfway is no longer taken for a mirror on the next run.
- The guard against two indexers at once compares the model and the settings fingerprint, not only the commit.
- `search_code` no longer lists a reference twice when the token budget drops hits.
- `read_code` and `file_outline` prefer the exact path, and `file_outline` returns one file instead of mixing every file with that name.
- A failing reranker or query expansion falls back to the plain ranking instead of failing the search, and the reranker no longer drops the hits it leaves out.
- A token with every repository no longer counts every chunk on each call.
- `/readyz` checks the database without blocking the server, and database errors reach agents without host or role names. Model URLs lose their credentials in error messages.
- Repository text cannot open a `chunk` or `ref` tag in tool output, a query over 4,000 characters is refused, and an empty search says so.
- The embedder client retries a 429 and reports an answer without embeddings as an error.
- Config and `.env` files with a UTF-8 BOM load, and `A="q" # comment` in `.env` gives `q`.
- Integer settings refuse `true` and fractions, and `embedding.batch`, `embedding.dim`, `retrieval.default_k`, `retrieval.candidates` and `query.variants` must be 1 or more.
- The worker warns about `[index]` keys it ignores in a repository's `.ragnar/config.toml`, so a typo does not vanish.
- `ragnar eval run --variant` keeps list values whole and refuses a repeated name or `configured`. Hand-written golden lines are checked and named on error.
- `ragnar doctor` finds a branch that exists only as `origin/<branch>`.
- `ragnar init-env` writes `.env` readable by its owner only.
- In the example, a hosted embedding model no longer crashes the bundled embedder and every service that waits on it. `scripts/index.sh` keeps a hosted URL from `.env`, `RAGNAR_EMBED_BATCH` reaches the Compose embedder, the image installs gitleaks for its own architecture, and the primary's health check uses TCP so `migrate` does not start too early.
- `ragnar load` opens a new MCP session every 10 seconds. A kept-alive connection stays on the pod it first reached, so before, the pods the autoscaler added got no traffic. A failed connection now counts as an error instead of ending the test.
- The example docs and `SECURITY.md` say that Docker Desktop publishes the Kubernetes `LoadBalancer` on every network interface, and that WSL needs cgroup v2 for recent Kubernetes versions.
- `repos.toml` refuses a repository listed twice, an empty name, and a `name`, `url`, `branch` or `token_env` that is not text. Two entries with one name overwrote each other's index on every pass.
- `ragnar_tool_errors_total` also counts tool calls that fail with an unexpected error, such as a database error.
- Indexing stops when the embedder returns fewer vectors than the texts it received. Before, vectors could land on the wrong chunks.
- The bundled embedder answers 400 to a body that is not a JSON object. It used to answer 500.
- A reranker answer with a repeated or out-of-range index no longer repeats a hit or picks one from the end of the list.
- `scripts/up.sh` works with the kind provisioner of Docker Desktop. Its nodes keep their own images, so Kubernetes kept running the first image it had loaded. `up.sh` now copies each changed image into the nodes and restarts the embedder.
- The GitHub Actions template installs gitleaks instead of running `gitleaks-action`, which needs a license key in organization repositories. `ragnar index` already scans the files it indexes.
- `ragnar stats` skips audit lines that name no tool. They used to make it fail.
- In Compose, `ragnar-mcp` reaches an Ollama running on the host through `host.docker.internal`, the address `server.toml` now suggests for `[llm]`.
- `scripts/index.sh --target k8s` no longer prints Git's default branch hint when it clones the bundle in the pod.
