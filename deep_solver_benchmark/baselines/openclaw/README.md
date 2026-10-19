# OpenClaw Baseline

Runs every SciSkillBench question through the off-the-shelf
[OpenClaw](https://openclaw.ai) agent runtime (`openclaw agent --local`) with a
GPT-5 backbone. Unlike the `claude_code` and `codex` baselines (which use each
framework's native tool set), this baseline mounts the **CASCADE tool set**
through a generic MCP bridge, so the framework contributes its agent loop while
the tool surface is CASCADE's DeepSolver tool set, exposed through MCP.

OpenClaw's own filesystem and execution tools are denied, so the agent acts only
through the CASCADE MCP tools, whose code runs in the benchmark sandbox where the
question bank and answers are masked; the agent never sees the answers.

## Components

| File | Role |
|---|---|
| `run_openclaw_benchmark.py` | Benchmark driver: one fresh OpenClaw session per `(question, level, repetition)`, parses the final structured answer, writes per-benchmark `results_*.json` consumed by `benchmark_tasks_and_results/evaluation/benchmark_evaluator.py` |
| `run_openclaw_benchmark.sh` | Launcher: loads the repo `.env`, resolves `openclaw.json` for this checkout, picks the results directory |
| `openclaw.json` | Configuration template (JSON5): GPT-5 on the embedded runtime, built-in tools denied, bundled skills and persona overlays disabled, 30-minute session timeout |
| `cascade_tools_mcp.py` / `.sh` | Stdio MCP server exposing the exact DeepSolver `FunctionTool` objects (search, research, workspace, and execution tools; memory tools excluded) |
| `workspace/AGENTS.md` | The system prompt: task constraints and the required structured output format (identical to the Codex baseline prompt) |

## Setup

```bash
npm install -g openclaw@2026.6.11   # pinned to the evaluated version; requires Node.js 22.19 or newer
# Repo environment: .venv + .env as described in deep_solver_benchmark/DEVELOPMENT.md
```

`OPENAI_API_KEY` (for GPT-5) and the tool-side credentials (`MP_API_KEY`,
`TAVILY_API_KEY`, Supabase, Neo4j) come from the repo `.env`.

Start the benchmark sandbox (agent code runs inside it; the launcher refuses
to start without it). From the repository root, with the one-time setup in
`deep_solver_benchmark/DEVELOPMENT.md`, Section 6.8:

```bash
docker compose --profile benchmark up -d benchmark
```

## Run

From this directory:

```bash
./run_openclaw_benchmark.sh openai/gpt-5 3
```

Scoring is the same as for the other runners: `Failed` and `Timeout (<limit> s)`
count as incorrect, and `Workflow Failed` (the run stopped without a final
answer) is excluded.
Setting `RESUME_DIR` to an existing results directory resumes it, re-attempting only `Workflow Failed` records. The
extracted-code cache, the code directories and the OpenClaw workspace are
cleared before every attempt so questions stay independent. OpenClaw keeps each
session transcript under `~/.openclaw/agents/main/sessions/`.
