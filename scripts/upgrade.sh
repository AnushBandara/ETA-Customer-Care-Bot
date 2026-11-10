#!/usr/bin/env bash
# Upgrade this machine to a release tag, with a backup first and a rollback if the smoke
# check fails (Docs/runbook.md, "Upgrade"). macOS. Windows: scripts/upgrade.ps1.
#
#   scripts/upgrade.sh release-20261110-1
set -euo pipefail
cd "$(dirname "$0")/.."

tag="${1:?Usage: scripts/upgrade.sh release-YYYYMMDD-N}"
git rev-parse -q --verify "refs/tags/$tag" >/dev/null || { echo "No release tag $tag." >&2; exit 1; }
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "This copy has local changes. Stop and ask the developer." >&2
  exit 1
fi
previous="$(git rev-parse HEAD)"

ops() { docker compose run --rm --no-deps migrate python -m "$@"; }
smoke() { ops app.ops.smoke && curl -fsk -o /dev/null https://localhost/login; }

echo "1/4 Backing up the database"
ops app.ops.backup --label pre-upgrade
echo "2/4 Switching to $tag"
git checkout -q "$tag"
echo "3/4 Building and starting (migrations run first)"
if docker compose up -d --build --wait && smoke; then
  echo "4/4 Upgrade to $tag done."
  exit 0
fi

echo "The new version failed its checks. Rolling back to $previous." >&2
git checkout -q "$previous"
# Not `migrate`: the old code does not know a migration the new one may have applied, and
# migrations stay compatible with the previous release (design §19.4).
services="$(docker compose config --services | grep -vx migrate)"
# shellcheck disable=SC2086  # one word per service
if docker compose up -d --build --wait --no-deps $services && smoke; then
  echo "Rolled back. The old version is running. Tell the developer." >&2
else
  echo "Rollback started but its checks failed too. Follow 'Restore' in Docs/runbook.md." >&2
fi
exit 1
