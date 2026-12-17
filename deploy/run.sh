#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:-start}
case "$mode" in
  start|check|setup|fresh) ;;
  *) echo "usage: bash deploy/run.sh [setup|fresh|check|start]" >&2; exit 2 ;;
esac
umask 077
export PYTHONPATH="$PWD/src"
if [[ "$mode" == setup || "$mode" == fresh ]]; then
  node -e 'if (+process.versions.node.split(".")[0] < 22) process.exit(1)'
  command -v ffmpeg >/dev/null
  if [[ ! -x .venv/bin/python ]]; then python3.13 -m venv .venv; fi
  .venv/bin/python -m pip install -q -r requirements.txt
  .venv/bin/python -m pip check
fi
exec .venv/bin/python deploy/stack.py "$mode"
