#!/bin/bash
# Stdio MCP entry point for OpenClaw: loads the repository environment (.env)
# and execs the tool bridge with the repo virtual environment's Python, so tool
# behavior matches CASCADE's DeepSolver benchmark runs.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
if [ -f "$REPO/.env" ]; then
    set -a
    # UID/GID (docker compose user mapping) are readonly in bash: skip them
    # shellcheck disable=SC1090
    source <(grep -vE '^[[:space:]]*(export[[:space:]]+)?(UID|GID)=' "$REPO/.env")
    set +a
fi
# Tool code runs in the benchmark sandbox even if OpenClaw does not pass the
# launcher's environment to this MCP server.
export EXECUTION_SANDBOX="${EXECUTION_SANDBOX:-docker}"
# Python recorded by run_openclaw_benchmark.sh, else the repository virtualenv
[ -f "$HERE/.mcp_env" ] && [ -z "${PYTHON:-}" ] && . "$HERE/.mcp_env"
PYTHON="${PYTHON:-$REPO/.venv/bin/python}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"
exec "$PYTHON" "$HERE/cascade_tools_mcp.py"
