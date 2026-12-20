#!/usr/bin/env bash
# Create random dev passwords in secrets/ when missing. Never overwrites an existing one.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p secrets
for name in pg_password redis_password; do
  file="secrets/$name.txt"
  if [ ! -s "$file" ]; then
    # A separate assignment, so set -e stops the script if openssl fails.
    value="$(openssl rand -hex 24)"
    [ -n "$value" ] || { echo "openssl produced no password" >&2; exit 1; }
    # Hex is safe inside database and Redis URLs. No trailing newline.
    printf '%s' "$value" > "$file"
    echo "created $file"
  fi
done
# The secret Telegram sends with every webhook call (design §32.3): 64 hex characters, which
# Telegram allows. The customer bot token comes from BotFather; an empty file keeps it off.
file="secrets/telegram_webhook_secret.txt"
if [ ! -s "$file" ]; then
  value="$(openssl rand -hex 32)"
  [ ${#value} -eq 64 ] || { echo "openssl produced no secret" >&2; exit 1; }
  printf '%s' "$value" > "$file"
  echo "created $file"
fi
file="secrets/telegram_customer_bot_token.txt"
if [ ! -e "$file" ]; then
  : > "$file"
  echo "created $file (empty: Telegram Business off)"
fi
# The browser bridge's secret (design §33): 64 hex characters, the same on the bridge computer.
file="secrets/fbweb_secret.txt"
if [ ! -s "$file" ]; then
  value="$(openssl rand -hex 32)"
  [ ${#value} -eq 64 ] || { echo "openssl produced no secret" >&2; exit 1; }
  printf '%s' "$value" > "$file"
  echo "created $file"
fi
# The Fernet key that encrypts Page tokens (design §26.2): 32 random bytes, URL-safe base64.
file="secrets/page_token_key.txt"
if [ ! -s "$file" ]; then
  value="$(openssl rand -base64 32 | tr '+/' '-_')"
  [ ${#value} -eq 44 ] || { echo "openssl produced no key" >&2; exit 1; }
  printf '%s' "$value" > "$file"
  echo "created $file"
fi
