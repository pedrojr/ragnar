#!/usr/bin/env bash
# The kg demo with one command: ragnar (Compose project kg-demo) indexing Online Boutique, one repository per
# service, and kg next to it (project kg). Idempotent. Needs Docker, git and uv. Open http://127.0.0.1:8090.
# Host ports: MCP 18080, NATS 24222, Postgres 25432, embedder 18001, kg 8090.
set -euo pipefail
cd "$(dirname "$0")/../.."
W=kg/example/work
step() { printf '\n== %s\n' "$*"; }

step "Online Boutique repositories"
bash kg/example/boutique.sh
step "passwords, tokens and the ACL (kg/example/work, ignored by git)"
[ -f "$W/.env" ] || uv run ragnar init-env --dir "$W"
uv run python kg/example/clients.py "$W"
DEMO="docker compose -p kg-demo --env-file $W/.env -f example/compose.yaml -f kg/example/compose.ragnar.yaml"
step "ragnar: database, replica, embedder, NATS, MCP server and indexer"
$DEMO up -d --build --scale db-replica=1
step "kg"
RAGNAR_NETWORK=kg-demo_default docker compose -p kg --env-file "$W/.env" -f kg/compose.yaml up -d --build
for _ in $(seq 1 60); do
  curl -fsS http://127.0.0.1:8090/healthz >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS http://127.0.0.1:8090/healthz >/dev/null
echo
echo "kg: http://127.0.0.1:8090 (the galaxies appear as the indexer finishes each service; the first run takes a few minutes)"
echo "agent traffic for the demo: uv run python kg/example/traffic.py"
