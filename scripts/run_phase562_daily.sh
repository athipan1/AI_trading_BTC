#!/usr/bin/env bash
set -Eeuo pipefail

CONFIG_FILE="${PHASE562_CONFIG:-$HOME/.config/ai_trading_btc/phase562_daily.env}"
if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "Phase 5.6.2 config not found: $CONFIG_FILE" >&2
  exit 2
fi

# shellcheck disable=SC1090
source "$CONFIG_FILE"

: "${REPO_DIR:?REPO_DIR is required}"
: "${RESEARCH_DIR:?RESEARCH_DIR is required}"
: "${PYTHON_BIN:?PYTHON_BIN is required}"

LOCK_DIR="${LOCK_DIR:-$RESEARCH_DIR/.phase562_daily.lock}"
LOG_DIR="${LOG_DIR:-$RESEARCH_DIR/logs}"
# The shell config is trusted operator input. Bind the gate to this checkout.
SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$REPO_DIR"
if [[ "$(pwd -P)" != "$SCRIPT_ROOT" ]]; then
  echo "Research runner checkout mismatch" >&2
  exit 75
fi
export REPO_DIR RESEARCH_DIR PYTHON_BIN LOCK_DIR LOG_DIR
export PYTHONPATH="${PYTHONPATH:-.}"
exec "$PYTHON_BIN" -m app.research.admission run
