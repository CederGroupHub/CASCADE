#!/bin/bash
# Launch the OpenClaw baseline benchmark.
# Usage:
#   run_openclaw_benchmark.sh <model> [REPEAT] [bench_rel_path ...]
# Example:
#   run_openclaw_benchmark.sh openai/gpt-5 3
# Set RESUME_DIR=<existing results dir> to continue an interrupted run.
set -euo pipefail

MODEL="${1:?model, e.g. openai/gpt-5}"
REPEAT="${2:-3}"
shift 2 2>/dev/null || shift $#

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"

if [ -f "$REPO/.env" ]; then
    set -a
    # UID/GID (docker compose user mapping) are readonly in bash: skip them
    # shellcheck disable=SC1090
    source <(grep -vE '^[[:space:]]*(export[[:space:]]+)?(UID|GID)=' "$REPO/.env")
    set +a
fi
PYTHON="${PYTHON:-$REPO/.venv/bin/python}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"

# Benchmark runs execute agent code in the sandbox container and enable the
# benchmark-data protections (EXECUTION_SANDBOX gates both).
export EXECUTION_SANDBOX="${EXECUTION_SANDBOX:-docker}"
if [ "$EXECUTION_SANDBOX" = "docker" ] && \
   ! docker inspect -f '{{.State.Running}}' cascade_benchmark 2>/dev/null | grep -q true; then
    echo "Error: the benchmark sandbox container is not running. Start it first:"
    echo "  docker compose --profile benchmark up -d benchmark"
    exit 1
fi

# Resolve the config template against this checkout's absolute path.
sed "s|__BASELINE_DIR__|$HERE|g" "$HERE/openclaw.json" > "$HERE/openclaw.resolved.json"
# OpenClaw starts the tool bridge without this environment: record the Python
# that has the repository's packages for it.
printf 'PYTHON=%q\n' "$PYTHON" > "$HERE/.mcp_env"
export OPENCLAW_CONFIG_PATH="$HERE/openclaw.resolved.json"

MODEL_TAG="${MODEL//[^a-zA-Z0-9]/}"
TS=$(date +%Y%m%d_%H%M%S)
RESULTS_DIR="${RESUME_DIR:-$REPO/benchmark_tasks_and_results/test_results/openclaw_${MODEL_TAG}_${TS}}"

echo "[run_openclaw_benchmark] model=$MODEL repeat=$REPEAT results -> $RESULTS_DIR"
exec "$PYTHON" "$HERE/run_openclaw_benchmark.py" \
  --model "$MODEL" --repeat "$REPEAT" --results-dir "$RESULTS_DIR" "$@"
