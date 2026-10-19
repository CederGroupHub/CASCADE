#!/bin/bash
# Container entrypoint: materialize Codex API-key auth from the environment at
# container start. The resulting auth.json exists only inside the ephemeral
# container (one per benchmark attempt), never in the image.
set -euo pipefail
if [ -n "${OPENAI_API_KEY:-}" ] && [ ! -f "${CODEX_HOME}/auth.json" ]; then
    printenv OPENAI_API_KEY | codex login --with-api-key >/dev/null
fi
# session logs are bind-mounted to the host: keep them removable by the host user
umask 0000
# Chain to the shared baseline entrypoint (MongoDB forwarding on the
# cascade-egress network, see ../claude_code/baseline_entrypoint.sh).
exec /usr/local/bin/baseline_entrypoint.sh "$@"
