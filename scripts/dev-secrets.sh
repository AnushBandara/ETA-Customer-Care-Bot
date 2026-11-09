#!/usr/bin/env bash
# Create random dev passwords in secrets/ when missing. Never overwrites an existing one.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p secrets
for name in pg_password redis_password; do
  file="secrets/$name.txt"
  if [ ! -s "$file" ]; then
    # Hex is safe inside database and Redis URLs. No trailing newline.
    printf '%s' "$(openssl rand -hex 24)" > "$file"
    echo "created $file"
  fi
done
