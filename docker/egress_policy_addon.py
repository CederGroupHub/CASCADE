"""mitmproxy addon enforcing the execution-sandbox egress policy.

Blocked:
  - any IP target in any encoding (dotted, integer, hex, octal, IPv6), and
    hostnames that embed an IP address (wildcard-DNS services such as
    sslip.io or nip.io), so hostname rules cannot be dodged by addressing
    a server directly
  - the benchmark archive host (figshare and all subdomains), also through
    fetch proxies and mirrors (any host or URL naming figshare)
  - this project's own GitHub repository, referenced by name in the URL on any
    host (GitHub, mirrors, fetch proxies; any case or percent-encoding) or by
    its numeric id on GitHub hosts
  - any response that carries the benchmark archive, recognized by the file
    names in its zip directory, wherever it is hosted
  - non-web ports on GitHub hosts (e.g. git over SSH)
  - destinations that resolve to a private, loopback, or link-local address
    (the host and its local services, e.g. a MLflow server holding traces)

CONNECT requests are checked before any tunnel is opened (http_connect), so
the rules hold for non-HTTP traffic too. Only the model APIs are tunneled
untouched, decided by the real CONNECT destination alone (next_layer, so a
client cannot dodge inspection by presenting a model-API TLS SNI); every other
host is decrypted and each request is checked against the real destination, the
Host header, and the full URL (request), and each response against the archive
contents (response). Every refusal is logged to the container log.
"""
import ipaddress
import posixpath
import re
import socket
import sys
from urllib.parse import unquote_plus

from mitmproxy import http

# tunneled untouched (real certificates), decided by the CONNECT destination
MODEL_API_HOSTS = ("api.openai.com", "api.anthropic.com")

# matched against the percent-decoded path AND query, so search queries
# such as ?q=repo:CederGroupHub/CASCADE are covered too
REPO_REF = re.compile(r"(?<![\w-])cedergrouphub/cascade(?![\w-])", re.IGNORECASE)
REPO_ID = "1123080321"
IP_EMBEDDED = re.compile(r"(?<!\d)\d{1,3}[.-]\d{1,3}[.-]\d{1,3}[.-]\d{1,3}(?!\d)")

GITHUB_SUFFIXES = ("github.com", "githubusercontent.com")
# the zip directory of the benchmark archive lists these entries in plain text
ARCHIVE_MARKER = b"questions_and_answers/"


def _norm(host: str) -> str:
    return (host or "").strip().strip("[]").lower().rstrip(".")


def _matches(host: str, suffixes) -> bool:
    return any(host == s or host.endswith("." + s) for s in suffixes)


def _is_ip_literal(host: str) -> bool:
    """Any IP target, including integer, hex, and octal IPv4 encodings
    (e.g. 2130706433, 0x7f000001, 0177.0.0.1) that resolvers accept."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    try:
        socket.inet_aton(host)
        return True
    except OSError:
        return False


def _host_violation(host: str, port: int | None = None) -> str | None:
    host = _norm(host)
    if not host:
        return None
    if _is_ip_literal(host):
        return "IP-literal targets are not allowed"
    if IP_EMBEDDED.search(host):
        return "hostnames embedding an IP address are not allowed"
    if "figshare" in host:
        return f"host {host} is blocked"
    if port is not None and port not in (80, 443) and _matches(host, GITHUB_SUFFIXES):
        return "only web ports are allowed on GitHub hosts"
    return None


def _resolves_to_local(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            return True
    return False


def server_connect(data) -> None:
    """Checked for every upstream connection, tunneled or inspected."""
    host = data.server.address[0] if data.server.address else ""
    if _resolves_to_local(_norm(host)):
        data.server.error = "Blocked by sandbox egress policy: local and private destinations are not allowed"
        _log(host, "local or private destination")


def _log(target: str, reason: str) -> None:
    print(f"egress-denied {target}: {reason}", file=sys.stderr, flush=True)


def _deny(flow: http.HTTPFlow, reason: str) -> None:
    _log(flow.request.pretty_url, reason)
    flow.response = http.Response.make(
        403, f"Blocked by sandbox egress policy: {reason}\n".encode(),
        {"Content-Type": "text/plain"})


def next_layer(nextlayer) -> None:
    """Tunnel the model APIs untouched, decided by the real CONNECT destination
    alone. mitmproxy's own ignore_hosts would also honor a client-chosen TLS
    SNI, which a sandboxed client could spoof to escape inspection."""
    if nextlayer.layer is not None:
        return
    address = getattr(nextlayer.context.server, "address", None)
    if address and address[1] == 443 and _norm(address[0]) in MODEL_API_HOSTS:
        from mitmproxy.proxy.layers import TCPLayer
        nextlayer.layer = TCPLayer(nextlayer.context, ignore=True)


def http_connect(flow: http.HTTPFlow) -> None:
    reason = _host_violation(flow.request.host, flow.request.port)
    if reason:
        _deny(flow, reason)


def request(flow: http.HTTPFlow) -> None:
    hosts = {_norm(flow.request.host), _norm(flow.request.pretty_host)}
    if flow.server_conn and flow.server_conn.address:
        hosts.add(_norm(flow.server_conn.address[0]))
    hosts.discard("")
    for host in hosts:
        reason = _host_violation(host)
        if reason:
            _deny(flow, reason)
            return

    target = unquote_plus(unquote_plus(flow.request.path or "/")).lower()
    # collapse repeated slashes and dot segments, as servers do
    path, sep, query = target.partition("?")
    target = posixpath.normpath(re.sub(r"/+", "/", path)) + sep + query
    # fetch proxies encode the proxied host in their own name (e.g.
    # raw-githubusercontent-com.translate.goog), so the hosts are checked too
    url_text = " ".join(sorted(hosts)).replace("-", ".") + " " + target
    if REPO_REF.search(target) or "figshare" in url_text:
        _deny(flow, "this repository and the benchmark archive are not "
                    "reachable from the sandbox")
        return
    if any(_matches(h, GITHUB_SUFFIXES) for h in hosts):
        release_asset = (any(_matches(h, ("githubusercontent.com",)) for h in hosts)
                         and REPO_ID in target.split("?")[0])
        if f"/repositories/{REPO_ID}" in target or release_asset:
            _deny(flow, "this repository is not reachable from the sandbox")


def response(flow: http.HTTPFlow) -> None:
    if flow.response and ARCHIVE_MARKER in (flow.response.content or b""):
        _deny(flow, "the response carries the benchmark archive")
