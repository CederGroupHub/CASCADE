#!/bin/bash
# Execution-sandbox entrypoint (runs as root; sandboxed code runs as
# SANDBOX_UID:SANDBOX_GID via docker exec, see mcp_servers_and_tools/direct_tools/workspace_tools.py).
#
# Network policy (see DEVELOPMENT.md 6.8):
#   - Non-root users, including SANDBOX_UID (agent code), may only reach
#     loopback; every external request must go through the filtering proxy
#     started here.
#   - The proxy decrypts all traffic except the model APIs (tunneled by the
#     policy addon's next_layer by CONNECT destination) and blocks the
#     benchmark archive (by host, URL, and content), this project's own
#     repository, IP-literal targets, and local or private destinations
#     (egress_policy_addon.py).
#   - The proxy's per-container CA is exported so standard clients (python,
#     curl, git, node) trust the intercepted hosts; see the SSL_CERT_FILE /
#     *_CA_BUNDLE / NODE_EXTRA_CA_CERTS variables in docker-compose.yml.
set -euo pipefail

PROXY_PORT=18080  # constant: docker-compose.yml and the baseline runners use it

if [ -z "${REPO_ABS_PATH:-}" ]; then
    echo "error: REPO_ABS_PATH is not set. Set it in .env (or the shell) to the" >&2
    echo "absolute path of the checkout and recreate the container (DEVELOPMENT.md, 6.8)." >&2
    exit 1
fi
CA_DIR=/etc/cascade-egress

# Only root (the proxy and the MongoDB forward) may open external connections;
# every other uid, including SANDBOX_UID, is limited to loopback.
for ipt in iptables ip6tables; do
    command -v "$ipt" >/dev/null || continue
    "$ipt" -A OUTPUT -o lo -j ACCEPT
    "$ipt" -A OUTPUT -m owner --uid-owner 1-4294967294 -j REJECT
done

# Listen on all interfaces: the proxy serves this container's own sandboxed
# code (via 127.0.0.1) and the baseline containers on the internal
# cascade-egress network, whose only route to the internet is this proxy.
# The proxy CA lives in the shared CA volume, so every sandbox instance on this
# host (and the baseline containers that trust it) uses the same CA; its
# private key stays readable by root only.
MITM_DIR="$CA_DIR/mitmproxy"
mkdir -p "$MITM_DIR"
chmod 700 "$MITM_DIR"
/opt/mitmproxy-venv/bin/mitmdump \
    --mode "regular@${PROXY_PORT}" \
    --set "confdir=${MITM_DIR}" \
    --listen-host 0.0.0.0 \
    -s /opt/egress_policy_addon.py \
    --set connection_strategy=lazy \
    --set block_global=false \
    -q &

# Export the proxy CA for the sandbox clients once it exists.
MITM_CA="$MITM_DIR/mitmproxy-ca-cert.pem"
for _ in $(seq 1 60); do
    [ -f "$MITM_CA" ] && break
    sleep 0.5
done
cp "$MITM_CA" "$CA_DIR/ca.crt"
cat /etc/ssl/certs/ca-certificates.crt "$CA_DIR/ca.crt" > "$CA_DIR/ca-bundle.crt"
cp "$CA_DIR/ca.crt" /usr/local/share/ca-certificates/cascade-egress.crt
update-ca-certificates >/dev/null 2>&1 || true
chmod a+rx "$CA_DIR"
chmod a+r "$CA_DIR/ca.crt" "$CA_DIR/ca-bundle.crt"

# Forward port 27017 to the MongoDB used by the benchmark tasks (they address
# localhost). The target defaults to the host; MongoDB must listen on an address
# reachable from containers (see DEVELOPMENT.md, Section 6.8). Listening on all
# interfaces also serves the baseline containers, whose entrypoints forward
# their own localhost:27017 here.
python3 /opt/port_forward.py 27017 "${MONGODB_FORWARD_HOST:-host.docker.internal}" "${MONGODB_FORWARD_PORT:-27017}" 0.0.0.0 &

echo "sandbox network policy active: non-root egress -> filtering proxy 127.0.0.1:${PROXY_PORT}"
exec sleep infinity
