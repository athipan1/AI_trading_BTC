#!/usr/bin/env bash
# Source only the trusted operator configuration used by the daily runner.
set -Eeuo pipefail

ACTION="${1:-scope}"
if [[ $# -gt 0 ]]; then shift; fi
case "$ACTION" in
  scope|guest-scope|review|prepare|retire-native|activate|accept|bootstrap) ;;
  *) echo "Unsupported research retirement action" >&2; exit 2 ;;
esac

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
CONFIG_FILE="${PHASE562_CONFIG:-$HOME/.config/ai_trading_btc/phase562_daily.env}"
if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "Research configuration unavailable" >&2
  exit 1
fi
CONFIG_FILE="$(cd "$(dirname "$CONFIG_FILE")" && pwd -P)/$(basename "$CONFIG_FILE")"
# shellcheck disable=SC1090
source "$CONFIG_FILE" >/dev/null 2>&1
: "${REPO_DIR:?REPO_DIR required}"
: "${RESEARCH_DIR:?RESEARCH_DIR required}"
: "${PYTHON_BIN:?PYTHON_BIN required}"
LOCK_DIR="${LOCK_DIR:-$RESEARCH_DIR/.phase562_daily.lock}"
if [[ "$(cd "$REPO_DIR" && pwd -P)" != "$ROOT" ]]; then
  echo "Research checkout mismatch" >&2
  exit 1
fi
cd "$ROOT"
export REPO_DIR RESEARCH_DIR PYTHON_BIN LOCK_DIR
export PHASE562_CONFIG="$CONFIG_FILE"
export PYTHONPATH="$ROOT"

if [[ "$ACTION" == bootstrap ]]; then
  if [[ $# != 2 || "$1" != --confirm || "$2" != START_PROOT_OWNER_IN_DRAIN ]]; then
    echo "Explicit bootstrap confirmation required" >&2
    exit 2
  fi
  if [[ "$PYTHON_BIN" != /root/ai-trading-research-venv/bin/python ]]; then
    echo "Selected guest interpreter required" >&2
    exit 1
  fi
  "$PYTHON_BIN" -m app.research.retirement bootstrap-check \
    --research-dir "$RESEARCH_DIR" --research-lock "$LOCK_DIR" \
    --pipeline-python "$PYTHON_BIN"
  exec "$PYTHON_BIN" scripts/run_phase562_termux_scheduler.py \
    --bootstrap-confirm LEGACY_RESEARCH_OFFLINE_CONFIRMED \
    --bootstrap-research-lock "$LOCK_DIR"
fi

if [[ "$ACTION" == guest-scope ]]; then
  INTERPRETER="$PYTHON_BIN"
else
  INTERPRETER=python
fi
exec "$INTERPRETER" -m app.research.retirement "$ACTION" "$@" \
  --research-dir "$RESEARCH_DIR" --research-lock "$LOCK_DIR" --pipeline-python "$PYTHON_BIN"
