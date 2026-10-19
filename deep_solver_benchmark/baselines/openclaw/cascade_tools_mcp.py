#!/usr/bin/env python3
# Generic MCP (stdio) bridge exposing the CASCADE DeepSolver tool set to an
# external agent framework (the OpenClaw baseline). It re-registers the exact
# FunctionTool objects the DeepSolver agents use, so tool names, descriptions,
# JSON schemas, and behavior (including the Supabase-backed code cache) are
# identical to CASCADE's DeepSolver benchmark runs. Memory tools are deliberately excluded
# (memory is a separate experiment).
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from mcp_servers_and_tools.direct_tools.search_tool import tavily_search
from mcp_servers_and_tools.direct_tools.research_tools import (
    extract_code_from_url,
    retrieve_extracted_code,
    quick_introspect,
    runtime_probe_snippet,
    parse_local_package,
    query_knowledge_graph,
)
from mcp_servers_and_tools.direct_tools.workspace_tools import (
    read_file,
    install_dependencies,
    check_installed_packages,
    check_package_version,
    save_file,
    execute_shell_command,
    create_and_execute_script,
    execute_code,
)

FUNCTION_TOOLS = [
    tavily_search,
    extract_code_from_url,
    retrieve_extracted_code,
    quick_introspect,
    runtime_probe_snippet,
    parse_local_package,
    query_knowledge_graph,
    read_file,
    install_dependencies,
    check_installed_packages,
    check_package_version,
    save_file,
    execute_shell_command,
    create_and_execute_script,
    execute_code,
]
TOOL_MAP = {t.name: t for t in FUNCTION_TOOLS}

server = Server("cascade-tools")


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(name=t.name, description=t.description, inputSchema=t.params_json_schema)
        for t in FUNCTION_TOOLS
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    tool = TOOL_MAP.get(name)
    if tool is None:
        return [types.TextContent(type="text", text=f"Unknown tool: {name}")]
    try:
        # None context is safe: none of these tools reads the run context.
        result = await tool.on_invoke_tool(None, json.dumps(arguments or {}))
        return [types.TextContent(type="text", text=str(result))]
    except Exception as e:
        return [types.TextContent(type="text", text=f"Tool error: {e}")]


async def main():
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
