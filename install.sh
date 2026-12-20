#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "Installing Studio CLI..."

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Error: Python 3.10+ is required." >&2
  exit 1
fi

"$PYTHON_BIN" -m pip install --upgrade pip
"$PYTHON_BIN" -m pip install "$REPO_ROOT"

echo ""
echo "Installed successfully!"
echo "  1) First-time login:  studio login"
echo "  2) Interactive CLI:   studio"
echo "  3) One-shot call:     studio ask \"Hello\" -m neon"
echo "  4) MCP server:        studio-mcp"
