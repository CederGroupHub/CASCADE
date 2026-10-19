#!/usr/bin/env python3
"""
Deep Solver Agents

The 4-agent multi-agent system for computational materials science tasks:
- Solution Researcher: Research solutions using web search and code extraction
- Code Agent: Write and execute Python code
- Debug Agent: Systematic debugging with multiple strategies
- Output Processor: Select best result and format output

Set USE_ADAPTIVE_AGENTS=true to use adaptive agents for local/self-hosted models.

Names are imported lazily, on first access, so that a submodule can be imported
on its own. The baseline and ablation variants (DEVELOPMENT.md, Section 6.6)
replace some of these files with versions that do not define every name below
(e.g. no debug agent), and still import cleanly.
"""

import importlib
import os

# Check if adaptive agents should be used (for local/self-hosted models)
USE_ADAPTIVE_AGENTS = os.getenv('USE_ADAPTIVE_AGENTS', 'false').lower() == 'true'

if USE_ADAPTIVE_AGENTS:
    # Use adaptive agents for local/self-hosted models
    _AGENT_EXPORTS = {
        "create_solution_researcher_agent": ("adaptive_solution_researcher", "create_adaptive_solution_researcher"),
        "create_code_agent": ("adaptive_code_agent", "create_adaptive_code_agent"),
        "create_debug_agents": ("adaptive_debug_agent", "create_adaptive_debug_agents"),
        "SolutionResearcherAgent": ("adaptive_solution_researcher", "AdaptiveSolutionResearcher"),
        "CodeAgent": ("adaptive_code_agent", "AdaptiveCodeAgent"),
        "DebugAgent": ("adaptive_debug_agent", "AdaptiveDebugAgent"),
    }
    print("Using adaptive agents for local/self-hosted models")
else:
    # Use standard agents for OpenAI models
    _AGENT_EXPORTS = {
        "create_solution_researcher_agent": ("solution_researcher", "create_solution_researcher_agent"),
        "create_code_agent": ("code_agent", "create_code_agent"),
        "create_debug_agents": ("debug_agent", "create_debug_agents"),
        "SolutionResearcherAgent": ("solution_researcher", "SolutionResearcherAgent"),
        "CodeAgent": ("code_agent", "CodeAgent"),
        "DebugAgent": ("debug_agent", "DebugAgent"),
    }

_EXPORTS = {
    **_AGENT_EXPORTS,
    "create_output_processor_agent": ("output_processor_agent", "create_output_processor_agent"),
    "OutputProcessorAgent": ("output_processor_agent", "OutputProcessorAgent"),
    "FinalResult": ("output_types", "FinalResult"),
    "SolutionResponse": ("output_types", "SolutionResponse"),
    "ExecutionReport": ("output_types", "ExecutionReport"),
    "DebugResult": ("output_types", "DebugResult"),
}


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr = _EXPORTS[name]
    value = getattr(importlib.import_module(f".{module_name}", __name__), attr)
    globals()[name] = value
    return value


__all__ = list(_EXPORTS)
