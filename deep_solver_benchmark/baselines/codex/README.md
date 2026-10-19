# Codex CLI Baseline

Runs every SciSkillBench question through OpenAI's off-the-shelf
[Codex CLI](https://github.com/openai/codex) (`codex exec`), with GPT-5 and
Codex's native tool set. This is the external-framework counterpart of the
`claude_code` baseline: a general-purpose coding agent working in a plain
workspace, prompted only by `workspace/AGENTS.md` plus the question text.

Each `(question, level, repetition)` runs in a fresh Docker
container with no repository mount, so the benchmark bank and answers do not
exist inside it. The container runs on the internal `cascade-egress` network:
its only route to the internet is the filtering proxy on the benchmark sandbox
container, which blocks the benchmark archive host and this project's
repository; MongoDB-backed tasks reach the host MongoDB through the gateway's
port forward (`localhost:27017` inside the container). The Codex session log is
bind-mounted out next to the results, preserving the full agent trajectory of
every attempt.

## Components

| File | Role |
|---|---|
| `Dockerfile` | Baseline image `cascade-codex`: the `claude_code` baseline environment (full scientific software stack) with the Codex CLI installed, plus the configuration and prompt baked in |
| `docker-entrypoint.sh` | Container entrypoint: turns `OPENAI_API_KEY` into Codex auth inside the ephemeral container, then chains to the shared baseline entrypoint (MongoDB forwarding) |
| `run_codex_benchmark.py` | Benchmark driver: enumerates questions, launches one container per attempt, parses the final structured answer, writes per-benchmark `results_*.json` in the standard layout consumed by `benchmark_tasks_and_results/evaluation/benchmark_evaluator.py` |
| `config.toml` | Codex configuration (model `gpt-5`, reasoning effort `medium`, approvals off, full sandbox access, `web_search` enabled) |
| `workspace/AGENTS.md` | The system prompt: task constraints and the required structured output format (identical to the OpenClaw baseline prompt) |

## Setup

1. Build the `claude_code` baseline image `claude_code-claude-code-baseline:latest`
   first (it provides the scientific software stack; see
   [../claude_code/README.md](../claude_code/README.md)).
2. Build the Codex image from this directory:

```bash
docker build -t cascade-codex .
```

3. Start the benchmark sandbox; it is the egress gateway for the baseline
   containers (the runner refuses to start without it):

```bash
docker compose --profile benchmark up -d benchmark   # from the repository root; one-time setup in DEVELOPMENT.md, Section 6.8
```

4. Set the credentials the runs need in the repository `.env`, which the runner loads:

```bash
OPENAI_API_KEY=...   # GPT-5 access for Codex
MP_API_KEY=...       # Materials Project access for the task code
```

MongoDB-backed tasks additionally need the host MongoDB described in
`deep_solver_benchmark/DEVELOPMENT.md`.

## Run

From this directory:

```bash
python run_codex_benchmark.py --repeat 3 \
    --results-dir ../../../benchmark_tasks_and_results/test_results/codex_gpt5_$(date +%Y%m%d_%H%M%S)
```

Each attempt has a 30-minute limit (`--timeout`, default `ATTEMPT_TIMEOUT_SECONDS`).
Scoring is the same as for the other runners: `Failed` and `Timeout (<limit> s)`
count as incorrect, and `Workflow Failed` (the run stopped without a final
answer) is excluded.
Re-running with the same `--results-dir` resumes, re-attempting only
`Workflow Failed` records. Session trajectories accumulate under
`<results-dir>/codex_sessions/`.
