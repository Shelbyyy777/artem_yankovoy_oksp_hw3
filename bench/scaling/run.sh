#!/usr/bin/env bash
# Isolated Ubuntu benchmark: local PostgreSQL, Nginx, one or two API processes.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PATH="${PG_BIN:-/usr/lib/postgresql/16/bin}:$PATH"
PYTHON=${PYTHON:-python3}
NGINX=${NGINX:-nginx}
if [ "$(id -u)" -eq 0 ]; then
  echo 'Run as a regular user: PostgreSQL initdb cannot run as root.' >&2
  exit 1
fi
for exe in "$PYTHON" "$NGINX" initdb pg_ctl psql createdb curl; do
  command -v "$exe" >/dev/null
done
PGPORT=${SCALE_PGPORT:-55448}
AP1=${SCALE_API1_PORT:-18781}
AP2=${SCALE_API2_PORT:-18782}
GP=${SCALE_GATEWAY_PORT:-18780}
out=${1:-"scale-results-$(date -u +%Y%m%dT%H%M%SZ)"}
mkdir "$out"
export RESULT_DIR="$(cd "$out" && pwd)"
export DATABASE_URL="postgresql://app@127.0.0.1:$PGPORT/oksp_scale"
export APP_SCHEMA=artem_yankovoy
export PERSONAL_PREFIX=artem_yankovoy
export DEMO_USERNAME=artem_yankovoy
export DEMO_PASSWORD=scale-stand-only
export SECRET_KEY="$("$PYTHON" -c 'import secrets; print(secrets.token_hex(32))')"
export SLOTS_REDIS_URL=off
export SCALE_URL="http://127.0.0.1:$GP"
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
state=$(mktemp -d)
cleanup() {
  for pid in ${proxy:-} ${api1:-} ${api2:-}; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
  pg_ctl -D "$state/db" stop -m fast >/dev/null 2>&1 || true
  rm -rf -- "$state"
}
trap cleanup EXIT
mkdir "$state/sock"
initdb -D "$state/db" -U app -A trust --no-locale -E UTF8 > "$RESULT_DIR/initdb.log"
pg_ctl -D "$state/db" -l "$RESULT_DIR/postgres.log" -o "-h 127.0.0.1 -p $PGPORT -c unix_socket_directories= -c shared_buffers=128MB" -w start
createdb -h 127.0.0.1 -p "$PGPORT" -U app oksp_scale
{
  cat /etc/os-release
  printf 'Accessible CPUs: '; nproc
  "$PYTHON" -c 'import sys, fastapi, httpx, psycopg, uvicorn; print("Python",sys.version.split()[0]); print("FastAPI", fastapi.__version__, "HTTPX", httpx.__version__, "Psycopg", psycopg.__version__, "Uvicorn", uvicorn.__version__)'
  "$NGINX" -v 2>&1
  psql "$DATABASE_URL" -Atc 'SHOW server_version'
} > "$RESULT_DIR/environment.txt"
"$PYTHON" seed.py --profile work > "$RESULT_DIR/seed.json"
"$PYTHON" -m tools.apply_optimization
if [ "${SCALE_TESTS:-0}" = "1" ]; then
  "$PYTHON" -m pytest -q > "$RESULT_DIR/tests.txt"
fi
wait_for() {
  local url="$1"
  for _ in {1..100}; do
    if curl --noproxy '*' -fsS --max-time 1 "$url/" >/dev/null 2>&1; then return; fi
    sleep .1
  done
  echo "Timed out: $url" >&2; return 1
}
"$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$AP1" --workers 1 --no-access-log > "$RESULT_DIR/api1.log" 2>&1 &
api1=$!
wait_for "http://127.0.0.1:$AP1"
for label in 1a 2a 2b 1b; do
  replicas=${label:0:1}
  second=""
  if [ "$replicas" = "2" ]; then
    if [ -z "${api2:-}" ]; then
      "$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$AP2" --workers 1 --no-access-log > "$RESULT_DIR/api2.log" 2>&1 &
      api2=$!
      wait_for "http://127.0.0.1:$AP2"
    fi
    second="server 127.0.0.1:$AP2;"
  elif [ -n "${api2:-}" ]; then
    kill "$api2"; wait "$api2" || true; unset api2
  fi
  if [ -n "${proxy:-}" ]; then kill "$proxy"; wait "$proxy" || true; unset proxy; fi
  cat > "$state/nginx.conf" <<CONF
worker_processes 1;
pid $state/nginx.pid;
error_log $RESULT_DIR/nginx.log warn;
events { worker_connections 128; }
http {
  access_log off;
  client_body_temp_path $state/body;
  proxy_temp_path $state/proxy;
  fastcgi_temp_path $state/fastcgi;
  uwsgi_temp_path $state/uwsgi;
  scgi_temp_path $state/scgi;
  upstream api { server 127.0.0.1:$AP1; $second }
  server {
    listen 127.0.0.1:$GP;
    location / { proxy_pass http://api; proxy_next_upstream off; add_header X-Upstream \$upstream_addr always; }
  }
}
CONF
  "$NGINX" -p "$state/" -c "$state/nginx.conf" -g 'daemon off;' &
  proxy=$!
  wait_for "$SCALE_URL"
  "$PYTHON" bench/scaling/scale.py "$replicas" "$label"
done
