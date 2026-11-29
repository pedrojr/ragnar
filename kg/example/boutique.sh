#!/usr/bin/env bash
# Online Boutique (GoogleCloudPlatform/microservices-demo, Apache-2.0) as one git repository per service,
# so each service becomes a galaxy. Idempotent; pinned to a tag. Output: kg/example/work/repos/<service>.
set -euo pipefail
cd "$(dirname "$0")"
TAG="${BOUTIQUE_TAG:-v0.10.7}"
WORK=work
mkdir -p "$WORK/repos"
if [ ! -d "$WORK/microservices-demo/.git" ] || [ "$(git -C "$WORK/microservices-demo" describe --tags 2>/dev/null)" != "$TAG" ]; then
  rm -rf "$WORK/microservices-demo"
  git clone -q --depth 1 --branch "$TAG" -c advice.detachedHead=false -c core.autocrlf=false \
    https://github.com/GoogleCloudPlatform/microservices-demo.git "$WORK/microservices-demo"
fi
SRC="$WORK/microservices-demo"
# a fixed author and date: the same tag always gives the same commits
export GIT_AUTHOR_NAME="Online Boutique" GIT_AUTHOR_EMAIL="boutique@example.invalid"
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
export GIT_AUTHOR_DATE="2026-01-01T00:00:00Z" GIT_COMMITTER_DATE="2026-01-01T00:00:00Z"
split() { # name, source folder
  local dst="$WORK/repos/$1"
  if [ -d "$dst/.git" ] && [ "$(git -C "$dst" log -1 --format=%s 2>/dev/null)" = "Online Boutique $TAG: $1" ]; then return; fi
  rm -rf "$dst"; mkdir -p "$dst"
  cp -r "$2"/. "$dst"/
  cp "$SRC/LICENSE" "$dst/LICENSE"
  git -C "$dst" init -q -b main
  git -C "$dst" config core.autocrlf false   # the files as the tag has them, on Windows too
  git -C "$dst" add -A
  git -C "$dst" commit -q -m "Online Boutique $TAG: $1"
}
repos=()
for d in "$SRC"/src/*/; do
  name=$(basename "$d")
  [ "$name" = "loadgenerator" ] && continue   # a load test, not a service
  split "$name" "$d"; repos+=("$name")
done
# protos/ holds only .proto files, which ragnar does not index: it would be an empty galaxy
{
  echo "# Written by kg/example/boutique.sh. Online Boutique $TAG, one repository per service."
  for r in "${repos[@]}"; do printf '[[repo]]\nname = "%s"\nurl = "/src/boutique/%s"\nbranch = "main"\n\n' "$r" "$r"; done
} > "$WORK/repos.toml"
echo "boutique: ${#repos[@]} repositories in kg/example/$WORK/repos (Online Boutique $TAG)"
