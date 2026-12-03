#!/bin/sh
set -eu
PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CLI2API_REPO=${CLI2API_REPO:-"$PROJECT_DIR/../cli2api"}
if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8003/v1/models 2>/dev/null | python3 -c 'import json,sys; x=json.load(sys.stdin); sys.exit(not any(m["id"]=="gpt-6.2-sol-high" for m in x.get("data",[])))' 2>/dev/null; then
  echo 'Daily Research model gateway is ready: http://127.0.0.1:8003/v1'
  exit 0
fi
if [ ! -f "$CLI2API_REPO/dist/cli.js" ]; then
  echo 'cli2api build not found. Set CLI2API_REPO and run npm run build in that repository.' >&2
  exit 1
fi
export CLI2API_HOME="$PROJECT_DIR/data/cli2api"
exec node "$CLI2API_REPO/dist/cli.js" codex gpt-6.2-sol high --port 8003 --name daily-research-gpt62 --workspace "$PROJECT_DIR/data/llm-workspace" -d
