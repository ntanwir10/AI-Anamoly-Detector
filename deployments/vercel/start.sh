#!/usr/bin/env bash
# Runs the demo pipeline. If any part stops, everything stops and Vercel restarts the instance.
set -u
: "${REDIS_URL:?Set REDIS_URL}"
trap 'trap - TERM; kill 0; exit 0' TERM

export DATA_COLLECTOR_URL=http://127.0.0.1:4000 DEMO_UPSTREAM_URL=http://127.0.0.1:3000

traffic() {
  sleep 5
  while true; do
    DEMO_MODE=baseline timeout "${BASELINE_SECONDS:-540}" node service-a/index.js
    DEMO_MODE=incident timeout "${INCIDENT_SECONDS:-60}" node service-a/index.js
  done
}

node service-b/index.js &
python data-collector/collector.py &
python aggregator/aggregator.py &
python ai-service/detector.py &
traffic > /dev/null &

wait -n
echo "A process stopped, so the instance is restarting."
trap - TERM
kill 0
