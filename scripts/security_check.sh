#!/usr/bin/env bash
# Security checks on the running stack (plan S18.5, design §18, T10, T12). macOS or Linux.
#   scripts/security_check.sh
# 1. Only Caddy publishes a port: 443 on loopback and LAN_IP.
# 2. The backend network has no internet: postgres cannot open a connection out.
# 3. The webhook app answers 404 for any path but /webhooks/meta.
# 4. No password from secrets/ appears in any container's environment.
# 5. No password from secrets/ and no Meta token from .env appears in the logs.
set -uo pipefail
cd "$(dirname "$0")/.."
fail=0
pass() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }
project=eta-support
lan_ip="$(sed -n 's/^LAN_IP=//p' .env 2>/dev/null | tr -d '"' | tail -1)"

# Only published ports ("->"); an image's exposed but unpublished port ("5432/tcp") is fine.
ports="$(docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Names}} {{.Ports}}' | grep -- '->' || true)"
unexpected="$(echo "$ports" | tr ',' '\n' | grep -E -- '->' | grep -v -E "(127\.0\.0\.1|${lan_ip:-127.0.0.1}):443->443/tcp" || true)"
if echo "$ports" | grep -q caddy && [ -z "$unexpected" ] && [ "$(echo "$ports" | wc -l | tr -d ' ')" = 1 ]; then
  pass "only Caddy publishes 443 (loopback${lan_ip:+ and $lan_ip})"
else
  bad "published ports: $ports"
fi

# The same probe must reach Redis inside the network first, or a failed exec would pass.
probe() { docker compose exec -T postgres bash -c "timeout 5 bash -c '</dev/tcp/$1/$2'" 2>/dev/null; }
if ! probe redis 6379; then
  bad "could not test isolation: postgres cannot run the probe"
elif probe 1.1.1.1 443; then
  bad "postgres reached the internet"
else
  pass "the backend network has no internet"
fi

codes="$(docker compose exec -T webhook python - <<'PY'
import urllib.request as u, urllib.error as e
for path in ("/", "/docs", "/openapi.json", "/login", "/healthz", "/webhooks"):
    try:
        print(u.urlopen("http://127.0.0.1:8001" + path).status)
    except e.HTTPError as x:
        print(x.code)
PY
)"
if [ "$(echo "$codes" | sort -u)" = "404" ]; then pass "the webhook app has no other routes"; else bad "webhook answered: $codes"; fi

secrets=()
for f in secrets/*.txt; do [ -s "$f" ] && secrets+=("$(cat "$f")"); done
token="$(sed -n 's/^META_PAGE_ACCESS_TOKEN=//p' .env 2>/dev/null | tr -d "\"'" | tail -1)"
env_dump="$(docker ps -q --filter "label=com.docker.compose.project=$project" | xargs docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}')"
logs="$(docker compose logs --no-color 2>&1)"
leak=0
for s in ${secrets[@]+"${secrets[@]}"}; do  # macOS bash 3.2: an empty array is unbound
  case "$env_dump" in *"$s"*) bad "a password from secrets/ is in a container environment"; leak=1;; esac
done
[ "$leak" = 0 ] && pass "no password in container environments"
leak=0
for s in ${secrets[@]+"${secrets[@]}"} ${token:+"$token"}; do
  case "$logs" in *"$s"*) bad "a password or token is in the logs"; leak=1;; esac
done
[ "$leak" = 0 ] && pass "no password or token in the logs"

exit $fail
