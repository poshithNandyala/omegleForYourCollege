#!/usr/bin/env bash
# Browser end-to-end run: builds the React app, serves it with the real
# backend (in-memory MongoDB), and drives two headless Chromium users through
# a full call. Writes test_reports/e2e_browser_call.json.
#
# Usage: e2e/run.sh [trials] [screenshot-dir]
# Needs: backend virtualenv (backend/.venv) and Playwright for Node with
#        Chromium (npm i -g playwright && npx playwright install chromium).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PYTHON=${PYTHON:-$ROOT/backend/.venv/bin/python}
TRIALS=${1:-15}
SHOTS=${2:-}

(cd "$ROOT/frontend" && npm run build >/dev/null)
"$PYTHON" "$ROOT/e2e/serve_demo_backend.py" &
BACKEND=$!
python3 "$ROOT/e2e/serve_spa.py" "$ROOT/frontend/build" 3000 &
SPA=$!
trap 'kill $BACKEND $SPA 2>/dev/null || true' EXIT

for _ in $(seq 1 100); do
  curl -sf http://127.0.0.1:8001/api/health >/dev/null && break
  sleep 0.2
done

ARGS=(--trials "$TRIALS" --out "$ROOT/test_reports/e2e_browser_call.json")
if [ -n "$SHOTS" ]; then ARGS+=(--shots "$SHOTS"); fi
node "$ROOT/e2e/two_browser_call.js" "${ARGS[@]}"
