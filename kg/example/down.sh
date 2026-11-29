#!/usr/bin/env bash
# Stops the kg demo. Keeps the volumes (index, kg.db, activity.db); pass -v to remove them too.
set -euo pipefail
cd "$(dirname "$0")/../.."
W=kg/example/work
docker compose -p kg --env-file "$W/.env" -f kg/compose.yaml down "$@"
docker compose -p kg-demo --env-file "$W/.env" -f example/compose.yaml -f kg/example/compose.ragnar.yaml down "$@"
