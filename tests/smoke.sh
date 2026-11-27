#!/usr/bin/env bash
# End-to-end check of the demo stack: start it, break the fake service, and wait
# until the fast-burn page shows up in Prometheus and reaches the webhook sink.
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f demo/docker-compose.yml)

finish() {
  local rc=$?
  if (( rc != 0 )); then
    echo "--- smoke test failed (exit $rc); container state and logs follow ---" >&2
    "${COMPOSE[@]}" ps >&2 || true
    "${COMPOSE[@]}" logs --no-color --tail 80 >&2 || true
  fi
  "${COMPOSE[@]}" down -v >/dev/null 2>&1 || true
  exit "$rc"
}
trap finish EXIT

wait_for() {
  local url=$1 limit=$2 deadline=$((SECONDS + $2))
  until curl -fsS "$url" >/dev/null 2>&1; do
    if (( SECONDS > deadline )); then
      echo "timed out after ${limit}s waiting for $url" >&2
      return 1
    fi
    sleep 2
  done
}

"${COMPOSE[@]}" up -d

wait_for http://127.0.0.1:9090/-/ready 120
wait_for http://127.0.0.1:9093/-/ready 60
wait_for http://127.0.0.1:8081/healthz 60

echo "stack is up; letting healthy traffic accumulate"
sleep 30

echo "injecting 30% 5xx errors"
curl -fsS 'http://127.0.0.1:8081/control?error_rate=0.3' >/dev/null

echo "waiting for SLOBurnPageFast in Prometheus"
deadline=$((SECONDS + 240))
while true; do
  alerts=$(curl -fsS http://127.0.0.1:9090/api/v1/alerts || true)
  if grep -q '"alertname":"SLOBurnPageFast"' <<<"$alerts"; then
    break
  fi
  if (( SECONDS > deadline )); then
    echo "SLOBurnPageFast never appeared" >&2
    exit 1
  fi
  sleep 5
done

echo "waiting for the page to reach the webhook sink"
deadline=$((SECONDS + 120))
while true; do
  sink_log=$("${COMPOSE[@]}" logs --no-color webhook-sink 2>/dev/null || true)
  if grep -q 'status=firing alertname=SLOBurnPageFast' <<<"$sink_log"; then
    break
  fi
  if (( SECONDS > deadline )); then
    echo "no SLOBurnPageFast notification reached the sink" >&2
    exit 1
  fi
  sleep 5
done

echo "ok: error injection -> burn-rate alert -> Alertmanager -> webhook"
