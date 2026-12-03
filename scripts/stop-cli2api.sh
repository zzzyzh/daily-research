#!/bin/sh
set -eu
PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CLI2API_REPO=${CLI2API_REPO:-"$PROJECT_DIR/../cli2api"}
export CLI2API_HOME="$PROJECT_DIR/data/cli2api"
exec node "$CLI2API_REPO/dist/cli.js" stop daily-research-gpt62
