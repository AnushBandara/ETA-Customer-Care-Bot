#!/usr/bin/env bash
# Deploy the committed code to the Oracle A1 server and start it there (design §30).
# Usage: scripts/oracle-deploy.sh [ubuntu@host]   (or set ORACLE_HOST)
#
# Sends `git archive HEAD` only: tracked files, so never Data/, .env, secrets/ or backups/.
# The server builds the image itself (ARM). Its .env and secrets/tunnel_token.txt are put
# there once by hand (runbook "Oracle server"); the other secrets are made on the server.
set -euo pipefail
cd "$(dirname "$0")/.."
host="${1:-${ORACLE_HOST:?give ubuntu@host or set ORACLE_HOST}}"
dir="eta-support"
version="$(git rev-parse --short HEAD)"

[ -z "$(git status --porcelain --untracked-files=no)" ] \
  || { echo "Commit your changes first: only committed code is sent." >&2; exit 1; }

git archive --format=tar HEAD | ssh "$host" "mkdir -p $dir && tar -x -C $dir"
ssh "$host" "cd $dir && set -e
  test -f .env || { echo 'No .env on the server (runbook: Oracle server).' >&2; exit 1; }
  grep -q '^COMPOSE_FILE=docker-compose.yml:docker-compose.oracle.yml' .env \
    || { echo '.env needs COMPOSE_FILE=docker-compose.yml:docker-compose.oracle.yml' >&2; exit 1; }
  scripts/dev-secrets.sh
  test -s secrets/tunnel_token.txt || { echo 'No secrets/tunnel_token.txt on the server.' >&2; exit 1; }
  # On Linux a bind-mounted secret keeps its host owner and mode: postgres (uid 999),
  # cloudflared (65532) and the app (1000) must all read theirs. The folder stays 700, so
  # no other account on the server can.
  chmod 700 secrets && chmod 644 secrets/*.txt
  mkdir -p backups
  APP_VERSION=$version docker compose up -d --build --wait
  docker compose ps --format '{{.Service}}: {{.Status}}'"
