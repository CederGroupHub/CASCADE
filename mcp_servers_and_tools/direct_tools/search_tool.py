#!/usr/bin/env python3
"""
Direct Tavily Search Tool
A direct implementation of Tavily search without MCP server overhead
"""

import os
import posixpath
import re
from urllib.parse import unquote_plus, urlparse

from agents import function_tool
from tavily import TavilyClient


# Global Tavily client instance
_tavily_client = None


def get_tavily_client():
    """Get Tavily client instance"""
    global _tavily_client
    if _tavily_client is None:
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            raise ValueError("TAVILY_API_KEY environment variable is not set")
        _tavily_client = TavilyClient(api_key=api_key)
    return _tavily_client


def _benchmark_mode() -> bool:
    """True during benchmark runs: the benchmark runners always set
    EXECUTION_SANDBOX (see single_question_runner.py); ordinary conversational
    use never does, so product users are not restricted."""
    return bool(os.getenv("EXECUTION_SANDBOX"))


def _is_local_host(host: str) -> bool:
    """True if `host` is, or resolves to, a loopback, private, or link-local address."""
    import ipaddress
    import socket
    if not host:
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return any(not ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)


def _is_restricted_source(url: str) -> bool:
    """Benchmark egress guard, mirroring the sandbox policy
    (docker/egress_policy_addon.py): during benchmark runs the benchmark
    archive host (figshare) and this project's own repository are not
    retrievable through any tool surface. URLs are normalized the way a
    browser would (view-source: prefix, backslashes, percent-encoding,
    full-width and ideographic dots, dot segments) before matching, and the
    repository name or the archive host anywhere in the URL (mirrors, fetch
    proxies, DOI resolvers, web archives) is treated as a reference to it.
    """
    try:
        raw = unquote_plus(str(url)).strip()
        while raw.lower().startswith("view-source:"):
            raw = raw[len("view-source:"):].strip()
        raw = raw.replace("\\", "/")
        parsed = urlparse(raw if "://" in raw else f"https://{raw}")
        host = (parsed.hostname or "").rstrip(".")
        try:
            host = host.encode("idna").decode("ascii")
        except Exception:
            pass
        host = host.lower().rstrip(".")
        path = posixpath.normpath(parsed.path or "/")
        full = f"{host}{path}?{parsed.query}".lower()
    except Exception:
        return True  # unparseable input is refused rather than fetched
    if parsed.scheme.lower() not in ("http", "https"):
        return True  # e.g. file:// would read host files
    if host == "figshare.com" or host.endswith(".figshare.com") or "figshare" in full:
        return True
    if _is_local_host(host):
        return True  # the host machine and its services (e.g. MLflow traces)
    if (re.search(r"(?<![\w-])cedergrouphub/cascade(?![\w-])", full)
            or "/repositories/1123080321" in full):
        return True
    return False


@function_tool(name_override="tavily-search")
def tavily_search(
    query: str,
    search_depth: str = "advanced",
    max_results: int = 5
) -> str:
    """
    Perform a web search using Tavily and return a summarized result.
    
    Args:
        query: The search query string
        search_depth: Search depth - "basic" or "advanced" (default: "advanced")
        max_results: Maximum number of results to return (default: 5)
    
    Returns:
        Search results as a formatted string
    """
    try:
        tavily_client = get_tavily_client()
        
        response = tavily_client.search(
            query=query,
            search_depth=search_depth,
            max_results=max_results
        )
        
        results = response.get("results", [])
        if _benchmark_mode():
            results = [r for r in results
                       if not _is_restricted_source(str(r.get("url", "")))]
        return results or "No results found."
        
    except Exception as e:
        return f"Search error: {str(e)}"

# Export the tool for easy importing
__all__ = ["tavily-search"]

