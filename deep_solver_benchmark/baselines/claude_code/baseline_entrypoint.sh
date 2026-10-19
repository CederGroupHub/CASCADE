#!/bin/bash
# Container entrypoint for the baseline images (claude_code, and codex via its
# own entrypoint). The baseline containers run on the internal cascade-egress
# network: their only route to the internet is the filtering proxy on the
# benchmark sandbox container (EGRESS_GATEWAY), which blocks the benchmark
# archive host and this project's repository. MongoDB-backed tasks address
# localhost:27017, so forward it to the gateway, which forwards to the host.
set -euo pipefail
if [ -n "${EGRESS_GATEWAY:-}" ]; then
    python3 /usr/local/bin/port_forward.py 27017 "$EGRESS_GATEWAY" 27017 &
fi
exec "$@"
