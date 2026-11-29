---
name: maintain
description: Checks the health of a ragnarized project and its index, and fixes what it finds. Covers settings, .gitignore, index freshness, worker failures and access. Use for "check Ragnar", "the index is stale", "search is failing", "manutenção da base", "ragnar doctor", or after upgrading the plugin.
---

# Maintain the index

## Steps

1. Call `list_repos`. Find this project and note its indexed commit. A failure here means the MCP server is unreachable or the token is wrong: go to "Common problems".
2. Fetch, then run the local checks:
   ```bash
   git fetch --quiet
   ragnar doctor --indexed-commit <sha>
   ```
3. Act on each line:

   | Result | Action |
   | --- | --- |
   | `[fail] .ragnar/config.toml` | Run the `ragnarize` skill, or fix the setting the message names |
   | `[warn] .rag/` | Run `ragnar init`: it keeps the settings and restores the `.gitignore` block |
   | `[warn] ragnar.toml` or `ragnar.local.toml` | Ragnar no longer reads it. Move it to the path the message names |
   | `[fail] branch` | `project.branch` does not exist here; fix it or fetch |
   | `[warn] index ... behind` | Check the worker (below) |
   | `[warn] index ... not in this clone` | Fetch. If it persists, the branch was rewritten, and the next pass does a full reindex by itself |

4. Check the worker when the index falls behind:
   ```bash
   docker compose -f "$RAGNAR_HOME/example/compose.yaml" logs --tail 50 indexer
   kubectl -n ragnar get cronjob,jobs                 # Kubernetes
   ```
5. Report what you found, what you fixed, and what needs the user.

## Common problems

| Symptom | Cause | Action |
| --- | --- | --- |
| `401` or `missing or invalid token` | Wrong token, or the ACL was not reloaded | Set `mcp_token` in `/plugin` config; restart `ragnar-mcp` after changing `acl.json` |
| `no permission for repository` | The token does not list this repository | Add it to `repos` in `acl.json` and restart `ragnar-mcp` |
| `read database unavailable` | Replicas are down, or the connection pool is full | `docker compose ps`; `kubectl -n ragnar get cluster`; the server log has the database error |
| `the query ran past the server's statement timeout` | One call asked for too much, such as a deep `trace_flow` | Narrow it with `repo` or `path_prefix`; raise `RAGNAR_STATEMENT_TIMEOUT` only if it keeps happening |
| `warning: ... ignored embedding.url` (or another key) | The committed `.ragnar/config.toml` sets an endpoint, a key name or the secret scan, which only local files may set | Move those keys to `.rag/config.local.toml` |
| `secret found` in the worker logs | A credential reached the branch. The index stays on the last good commit | Rotate the credential and remove it; the next pass resumes |
| `embedder unavailable` | Embedder down or out of memory | Read its logs; lower `RAGNAR_EMBED_BATCH` |
| `Vector search is unavailable` in search results | The MCP server cannot reach the embedder; searches use word lists only | Same as above; `ragnar_search_degraded_total` shows how often |
| Worker logs `... is empty` | `token_env` names a variable that is not set | Set `RAGNAR_GIT_TOKEN` in `.env` and restart `indexer` |

## Periodic care

- After the first month, run the `evaluate` skill on recent commits. Codebases drift, and so does retrieval quality.
- Run the `tune` skill after a large refactor or a model change.
- Review `index.exclude` when the language mix changes: `ragnar init --force` shows the new detection, but it rewrites `.ragnar/config.toml`, so confirm with the user first.
