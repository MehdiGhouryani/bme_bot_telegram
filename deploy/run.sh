#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:-start}
case "$mode" in
  start|check|setup|fresh|up|api|bot|web) ;;
  *) echo "usage: bash deploy/run.sh [setup|fresh|up|api|bot|web|check|start]" >&2; exit 2 ;;
esac
umask 077
exec 9>>.stack.lock
case "$mode" in
  api|bot|web)
    flock -sn 9 || { echo "stack=locked"; exit 1; }
    exec 8>>".stack.$mode.lock"
    flock -n 8 || { echo "service=locked"; exit 1; }
    export PYTHONPATH="$PWD/src"
    exec .venv/bin/python deploy/instance.py "$mode"
    ;;
esac
flock -n 9 || { echo "stack=locked"; exit 1; }
export PYTHONPATH="$PWD/src"
if [[ "$mode" == setup || "$mode" == fresh || "$mode" == up ]]; then
  node -e 'if (+process.versions.node.split(".")[0] < 22) process.exit(1)'
  command -v ffmpeg >/dev/null
  if [[ ! -x .venv/bin/python ]]; then python3.13 -m venv .venv; fi
  .venv/bin/python -m pip install -q -r requirements.txt
  .venv/bin/python -m pip check
fi
if [[ "$mode" == up ]]; then
  .venv/bin/python deploy/stack.py setup
  mode=start
fi
exec .venv/bin/python deploy/stack.py "$mode"
