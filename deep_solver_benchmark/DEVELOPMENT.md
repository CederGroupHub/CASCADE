# Local Development & Benchmark Guide

This guide covers the local setup of the conversational system (without Docker) and running benchmarks, which execute agent code in a Docker sandbox (Section 6.8). For quick start with Docker, see the [main README](../README.md).

## Prerequisites
- Python 3.12 (the pinned lock file was generated with 3.12.10; with uv, create the environment with `uv venv -p 3.12`)
- Node.js (to run the third-party Tavily MCP server via npx)
- Git

## 1. Clone and Navigate
```bash
git clone https://github.com/CederGroupHub/CASCADE.git
cd CASCADE
```

## 2. Install uv Package Manager
```bash
# Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## 3. Set Up Virtual Environment
```bash
# Create a new virtual environment
uv venv -p 3.12

# Activate the virtual environment
source .venv/bin/activate  # for Linux/Mac
# or
.venv\Scripts\activate     # for Windows
```

## 4. Install Dependencies
```bash
# Pinned benchmark environment (the same pins as docker/Dockerfile.benchmark)
uv pip install --no-deps -r deep_solver_benchmark/requirements-lock.txt

# Or, for product use only (looser pins, not the benchmark environment):
# uv pip install --override deep_solver_benchmark/requirements-overrides.txt -r deep_solver_benchmark/requirements.txt

# Install Playwright browser (required for web crawling in research_server)
playwright install chromium
```

`requirements-lock.txt` is complete (every transitive dependency is pinned), so it is installed with `--no-deps`; `requirements.txt` is the looser install for product use and may resolve to different versions.

## 5. Configure Environment Variables

```bash
cp .env.example .env
# Edit .env with your API keys and credentials
```

The `.env.example` file contains all required variables with comments. The Python runners and the web app read `.env`, and its values take precedence over the shell environment, so remove placeholder lines you do not fill in; for `docker compose` variable substitution, the shell environment takes precedence over `.env`. Keep the `.env` file even if you export variables in your shell: the benchmark sandbox requires it (Section 6.8).

### 5.1 Supabase Database Setup

The project uses Supabase for storing extracted code blocks and enabling semantic search. Follow these steps:

1. **Create a Supabase Project**:
   - Go to [supabase.com](https://supabase.com)
   - Sign up or log in
   - Create a new project
   - Wait for the project to be set up

2. **Get Your Supabase Credentials**:
   - In your Supabase project dashboard, go to **Project Settings**:
     - **Data API** → Copy **Project URL** → `SUPABASE_URL`
     - **API Keys** → Click **Legacy anon, service_role API keys** → Click **Reveal** on service_role → `SUPABASE_SERVICE_KEY`
     - Click **Connect** (top center) → Change Method to **Session pooler** → Copy and replace `[YOUR-PASSWORD]` with your password → `SUPABASE_DATABASE_URL`

   *Note: Supabase UI may change over time. Look for API keys and connection strings in Project Settings. Free-tier Supabase projects may be paused after inactivity - check your project status and resume if needed before running the system.*

3. **Set Up the Database Schema**:
   - In your Supabase project dashboard, go to SQL Editor
   - Copy and paste the contents of `mcp_servers_and_tools/research_server/extracted_code.sql`
   - Run the SQL script to create the required table and functions

   The script creates:
   - `extracted_code` table for storing code blocks with embeddings
   - Indexes for efficient querying
   - `match_code_blocks` function for semantic search
   - Unique constraints to prevent duplicates

4. **Fill in Supabase credentials in your `.env` file** (SUPABASE_URL, SUPABASE_SERVICE_KEY, SUPABASE_DATABASE_URL)

### 5.2 Neo4j Database Setup (for Knowledge Graph)
Here we use Neo4j for knowledge graph storage. Choose one of the following setup methods:

#### Option A: Neo4j Desktop
1. **Install Neo4j Desktop**:
   - Download from [neo4j.com/download](https://neo4j.com/download/)
   - Install and launch Neo4j Desktop

2. **Create a New Database**:
   - Open Neo4j Desktop
   - Create a new project and database
   - Set a password for the `neo4j` user
   - Start the database

3. **Fill in Neo4j credentials in your `.env` file** (NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD)

#### Option B: Command Line (Linux)
For running Neo4j on a Linux server: 

1. **Download and Install Neo4j**:
   ```bash
   # Download Neo4j 2025.08.0
   # **Prerequisite:** Neo4j 2025.08.0 requires Java 21. You need to install Java 21 first.
   cd /tmp
   wget https://dist.neo4j.org/neo4j-community-2025.08.0-unix.tar.gz
   
   # Extract to user directory
   tar -xzf neo4j-community-2025.08.0-unix.tar.gz
   mv neo4j-community-2025.08.0 ~/neo4j
   
   # Configure security settings (bind to localhost only)
   echo "server.bolt.listen_address=localhost:7687" >> ~/neo4j/conf/neo4j.conf
   echo "server.http.listen_address=localhost:7474" >> ~/neo4j/conf/neo4j.conf
   ```

2. **Start Neo4j with Java 21**:

   **Note:** The `JAVA_HOME` path may vary. Find yours with: `find /usr/lib/jvm -name "java-21*" -type d 2>/dev/null | head -1`

   **Tip:** Add `export JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64` to your `~/.bashrc` to avoid repeating it.

   ```bash
   ~/neo4j/bin/neo4j start    # Start server
   ~/neo4j/bin/neo4j status   # Check status
   ~/neo4j/bin/neo4j stop     # Stop server
   ```

3. **Set Initial Password**:
   ```bash
   # Connect (default password is 'neo4j'), then set your new password
   ~/neo4j/bin/cypher-shell -u neo4j -p neo4j
   ```

4. **Fill in Neo4j credentials in your `.env` file** (NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD)

## 6. Test the Setup

### 6.1 Start MLflow Server
In a separate terminal window, start MLflow from the appropriate directory based on your use case:

**For Benchmark Tests (deep_solver_benchmark):**
```bash
cd deep_solver_benchmark
nohup mlflow server --host 127.0.0.1 --port 5001 --backend-store-uri ./mlruns --default-artifact-root ./mlruns > mlflow.log 2>&1 &
```

**For Conversational System:**
```bash
cd conversational_system
nohup mlflow server --host 127.0.0.1 --port 5001 --backend-store-uri ./mlruns --default-artifact-root ./mlruns > mlflow.log 2>&1 &
```

*Note: MLflow data is stored in the `mlruns/` directory where you start the server. Choose the directory based on which component you're testing. Run one MLflow server at a time: the Docker setup's `mlflow` service also uses port 5001, so stop it (`docker compose stop mlflow`) before starting the benchmark server here.*

**Security Note:** The MLflow server binds to localhost (127.0.0.1) only. To view the MLflow UI from your local machine while running on a remote server, set up an SSH tunnel:

```bash
ssh -f -N -L 5001:localhost:5001 username@your_remote_server_ip
```

### 6.2 Verify Supabase Setup

Make sure your Supabase project is properly configured:

1. **Login to Supabase**: Visit [https://supabase.com](https://supabase.com) and ensure you're logged in
2. **Check Project Status**: Verify your Supabase project is active
3. **Verify Database Schema**: Ensure the `extracted_code` table exists in your project
4. **Test API Connection**: Verify your `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` are working

You can test the connection by running a simple query in your Supabase SQL Editor:
```sql
SELECT COUNT(*) FROM extracted_code;
```

### 6.3 Start Neo4j

#### Option A: Local Neo4j Desktop
Make sure Neo4j Desktop is running:

1. Open the Neo4j Desktop application.
2. Ensure your Local instance shows a green "RUNNING" status.
3. Usually, the `neo4j` database will start automatically (you should see `neo4j` listed under Databases).

**Access Local Neo4j from Remote Server:**
```bash
# When running tests on a remote server while Neo4j runs locally (e.g., on your laptop)
ssh -N -f -R 7687:localhost:7687 -R 7474:localhost:7474 username@your_remote_server_ip
```

#### Option B: Remote Neo4j Server
If you installed Neo4j on a remote Linux server, start it with `~/neo4j/bin/neo4j start` (see section 5.2 for details).

#### Remote Access via SSH Tunnel
To access Neo4j running on a remote server from your local machine:

**From Mac/Linux to Remote Server:**
```bash
# Establish SSH tunnel for Neo4j access
ssh -f -N -L 17474:localhost:7474 -L 17687:localhost:7687 username@remote_server_ip

# Access Neo4j Browser in your local browser:
# http://localhost:17474

# Connect via cypher-shell (if installed locally):
cypher-shell -u neo4j -p your_password -a localhost:17687
```

### 6.4 Run Conversational System
To run the conversational system locally:

```bash
cd conversational_system
./launch.sh
```

This starts the Streamlit web interface at http://localhost:8501.

**Remote access:** If running on a remote server, set up SSH tunnels first:
```bash
ssh -f -N -L 8501:localhost:8501 username@your_remote_server
```
Then access http://localhost:8501 on your local machine.

### 6.5 Run Benchmark Tests for DeepSolver
Choose one of the following testing modes:

**Note on Tool Configuration**: The agents use direct tools by default. To switch to MCP servers, modify the agent files: uncomment the MCP-based agent block and comment out the direct-tools agent block. 

**Single-Query Mode** (recommended when you want to quickly ask a single question):
```bash
cd deep_solver_benchmark
python -u test_workflow.py
```
This starts a single-query session where you can input questions one by one.

**Batch Mode** (for automated testing):
```bash
cd deep_solver_benchmark
python -u test_workflow.py --batch --repeat REPEAT --results-file RESULTS_FILE
```
This runs the questions listed in `QUESTIONS` in `test_workflow.py` (empty by default; add your own) with multiple repetitions; `RESULTS_FILE` is a directory here, and a timestamped subdirectory is created in it. In `--benchmark` mode `--results-file` is the path of a results JSON file.

**Benchmark Mode** (run benchmark JSONs and compute accuracy):

**Note 1:** Before running pymatgen-db related benchmarks, you need to set up MongoDB and ensure it is active:

```bash
# From the repository root, navigate to the pymatgen-db solution directory
cd benchmark_tasks_and_results/questions_and_answers/data/data_management/pymatgen-db_solution_code

# Download the MongoDB archive for linux from the official MongoDB CDN (only needed once)
# (sha256: d3f1e74549d34f25ce4788f46e03174e0a4c9c4cca741c0fa406b98fa789fc92)
wget https://fastdl.mongodb.org/linux/mongodb-linux-x86_64-ubuntu2204-7.0.8.tgz

# Extract MongoDB archive for linux (only needed once)
tar -xzf mongodb-linux-x86_64-ubuntu2204-7.0.8.tgz

# Create test database directory (only needed once)
mkdir test_db

# Start MongoDB server (172.17.0.1 is the default Docker bridge address, which
# lets the execution sandbox reach it; see Section 6.8). Docker must be running,
# otherwise binding 172.17.0.1 fails
./mongodb-linux-x86_64-ubuntu2204-7.0.8/bin/mongod --dbpath test_db --bind_ip 127.0.0.1,172.17.0.1 --logpath mongodb.log --fork

# In a new terminal window at the repository root, make sure the virtual environment is activated
source .venv/bin/activate

# IMPORTANT: Verify you're using the venv's mgdb (not system version)
which mgdb  # Should show: .venv/bin/mgdb

cd benchmark_tasks_and_results/questions_and_answers/data/data_management/pymatgen-db_solution_code

# Insert VASP data (only needed once)
mgdb insert -c db.json Li2O

# Test if pymatgen-db is working correctly
python -u pymatgen-db_density_change.py
```

*Note: If `which mgdb` shows a path outside the virtual environment (e.g., `~/.local/bin/mgdb`), you may get "ModuleNotFoundError: No module named 'pymatgen.db'". In that case, use the full path: `.venv/bin/mgdb insert -c db.json Li2O`*

**NOTE 2**: XTB is required for xtb benchmarks and must be installed separately: Download from: https://github.com/grimme-lab/xtb/releases
We used xtb version 6.7.1 (edcfbbe).

**NOTE 3**: The `EnumerateStructureTransformation` in pymatgen is needed for a disorder-order transformation task in the pymatgen_data_processing benchmark. It requires the enumlib library to be installed on the system. Instructions for installing enumlib can be found at its Github page: https://github.com/msg-byu/enumlib . Overall, you need to make sure that enum.x and makestr.x (or makeStr.py for more recent versions) are properly compiled and in your executable PATH.

**NOTE 4**: LAMMPS and its Python interface are required for md benchmarks. Installing `requirements-lock.txt` provides both: the pinned PyPI wheel `lammps==2025.7.22.0.0` (a serial build without MPI) includes the Python module and the `lmp` executable (installers warn that this release is yanked; the warning is expected). The md tasks also need `LAMMPS_POTENTIALS` set to a LAMMPS `potentials/` directory containing `Cu_u3.eam`; the wheel ships one:

```bash
export LAMMPS_POTENTIALS="$(python -c 'import lammps, os; print(os.path.join(os.path.dirname(lammps.__file__), "share/lammps/potentials"))')"
```

 [LAMMPS_INSTALLATION_README.md](LAMMPS_INSTALLATION_README.md) describes a full source build if you need additional packages.

**Run benchmark tests:** first extract the benchmark archive and verify the environment as described in `benchmark_tasks_and_results/README.md`, then start the execution sandbox (Section 6.8). Every attempt deletes all rows of the Supabase `extracted_code` table, so use a Supabase project dedicated to benchmarking.
```bash
cd deep_solver_benchmark
# Example: run a benchmark JSON file and save results to a JSON file
python -u test_workflow.py --benchmark ../benchmark_tasks_and_results/questions_and_answers/computation/specialized_models_and_toolkits/mlip.json --repeat 3 --results-file ../benchmark_tasks_and_results/test_results/results_timestamp/results_mlip.json

# Or you can modify the run_benchmark.sh to run more benchmark files
nohup ./run_benchmark.sh > benchmark_output.log 2>&1 &

# After runs finish, evaluate accuracy for a single result file:
cd ../benchmark_tasks_and_results/evaluation
python -u benchmark_evaluator.py --results-file ../test_results/results_timestamp/results_mlip.json
# Or evaluate accuracy across all result files in a directory
python -u benchmark_evaluator.py --results-dir ../test_results/results_timestamp
```
Results for run_benchmark.sh:
- Run logs are saved under the `benchmark_tasks_and_results/test_log/` directory
- Result JSON files are saved under the `benchmark_tasks_and_results/test_results/results_timestamp` directory (`results_timestamp` is a placeholder; replace it with an actual timestamp (default) or your custom directory name)
- The evaluator writes a consolidated JSON to `benchmark_tasks_and_results/evaluation/evaluation_and_accuracy/` (or `--output-dir`) and prints overall, each level (0 or 1), per benchmark JSON file, and per-question accuracy and average execution time to the console
- Evaluation rule: each attempt is recorded with its answer, `Failed` (no answer from the agent), `Timeout (<limit> s)` (the attempt exceeded `ATTEMPT_TIMEOUT_SECONDS`, default 1800), or `Workflow Failed` (the run stopped without a final answer). `Failed` and `Timeout` count as incorrect; `Workflow Failed` attempts are excluded from the accuracy and average-time calculations.

**For vLLM and Non-OpenAI Models:**
To use vLLM or other non-OpenAI models, set these environment variables in your `.env` file or shell:

```bash
OPENAI_BASE_URL=http://localhost:8000/v1
AGENT_MODEL_NAME=your-model-name
REQUIRE_OPENAI_API_KEY=false
USE_ADAPTIVE_AGENTS=true
```

Note: You also need to modify the openai-agents SDK. See [ADAPTIVE_AGENTS.md](../conversational_system/ADAPTIVE_AGENTS.md) for the required SDK modification and vLLM server setup.

**For Anthropic Claude Models:**
Claude backbones are routed through LiteLLM by `deep_solver/model_factory.py` (install it with `uv pip install 'openai-agents[litellm]==0.2.8'` if you did not install from `requirements-lock.txt`). Set these in your `.env` file or shell:

```bash
AGENT_MODEL_NAME=claude-sonnet-4-5   # or claude-opus-4-5
ANTHROPIC_API_KEY=sk-ant-...
USE_ADAPTIVE_AGENTS=true
```

Claude backbones run through the adaptive agents, so apply the SDK modification in [ADAPTIVE_AGENTS.md](../conversational_system/ADAPTIVE_AGENTS.md) first. `OPENAI_API_KEY` is still required (tracing and the memory/embedding services use OpenAI models).

### 6.6 Using Baselines/Ablation Studies
The `deep_solver_benchmark/baselines/` and `deep_solver_benchmark/ablation_studies/` folders contain baseline and ablation study implementations. For the Claude Code baseline, see [baselines/claude_code/README.md](baselines/claude_code/README.md). For other baselines:

1. **Replace the corresponding code files in `deep_solver_benchmark/deep_solver/`** with the agent files (all `.py` files except `test_workflow*.py`) in the `baselines/` or `ablation_studies/` folder. Files a variant does not ship (e.g. the debug agent) stay in place unused.
2. **If the variant folder ships a `test_workflow.py`** (Native, Search & Debug, no self-reflection), copy it over `deep_solver_benchmark/test_workflow.py`: these variants run a workflow without the debugging step. For non-OpenAI backbones (vLLM, Claude), copy the variant's `test_workflow_non_openai.py` to `deep_solver_benchmark/test_workflow.py` instead.
3. **Run the tests as usual** using the methods described in Section 6.5 (also supporting vLLM with non-OpenAI models). The MLflow experiment name defaults to the variant's name for variants that ship a `test_workflow.py` (otherwise `deepsolver_benchmark`); set `MLFLOW_EXPERIMENT_NAME` to choose another.

For example, for the Native baseline (from `deep_solver_benchmark/`; restore the originals afterwards with `git checkout -- deep_solver test_workflow.py && git clean -f deep_solver`):

```bash
cp baselines/native_baseline/test_workflow.py .
find baselines/native_baseline -maxdepth 1 -name '*.py' ! -name 'test_workflow*' -exec cp {} deep_solver/ \;
```

For the Codex and OpenClaw baselines, see [baselines/codex/README.md](baselines/codex/README.md) and [baselines/openclaw/README.md](baselines/openclaw/README.md).

### 6.7 Memory Experiments

The memory-enabled agents in `conversational_system/deep_solver_with_memory/` can be run on the benchmark to study solution memory. The experiments are configured with environment variables:

```bash
# Select the memory-enabled agent implementation for the benchmark workflow
DEEP_SOLVER_AGENT_PACKAGE=conversational_system.deep_solver_with_memory
# Identity under which memories are searched and saved
MEMORY_USER_ID=<agent-id>
# Vector-store namespace for this memory store (isolates experiments)
MEM0_COLLECTION_NAME=<collection>
```

The memory store uses the same services as the conversational system: the Supabase vector store (`SUPABASE_DATABASE_URL`), OpenAI embeddings, and, when `ENABLE_GRAPH_MEMORY=true` (the default), the Neo4j graph. Under the benchmark harness, the memory-enabled agents return only the final answer so that it can be scored.

- **Mem-Off** (reference): leave `DEEP_SOLVER_AGENT_PACKAGE` and `MEMORY_USER_ID` unset and run the standard workflow.
- **Self-Mem**: set the variables above with a fresh collection and run the benchmark as in Section 6.5. After each attempt the runner verifies the produced answer against the reference within tolerance and, only if it matches, saves the task solution to memory (never the answer value). A per-user ledger prevents duplicate saves.
- **Trans-Mem**: point a second model (`AGENT_MODEL_NAME`; the memory-enabled agents use OpenAI-compatible endpoints) at the first agent's memory store (same `MEMORY_USER_ID` and `MEM0_COLLECTION_NAME`) and set `MEMORY_READ_ONLY=true` so the receiving model reads the stored solutions without writing.

Example (Self-Mem, three repetitions of one benchmark file):

```bash
cd deep_solver_benchmark
export DEEP_SOLVER_AGENT_PACKAGE=conversational_system.deep_solver_with_memory
export MEMORY_USER_ID=agent_a MEM0_COLLECTION_NAME=mem_agent_a
python -u test_workflow.py --benchmark ../benchmark_tasks_and_results/questions_and_answers/computation/simulation/ase.json --repeat 3 --results-file ../benchmark_tasks_and_results/test_results/memory_agent_a/results_ase.json
```

Saved tasks are tracked in `memory_ledger_<MEMORY_USER_ID>.json` next to the results file; delete it together with the collection to start over.

### 6.8 Execution Sandbox (default for benchmark runs)

Benchmark evaluations execute agent-generated code, scripts, shell commands, and dependency installs inside a dedicated Docker container. Inside the sandbox:

- `benchmark_tasks_and_results/` (questions, answers, and recorded results) is masked out of the filesystem entirely;
- the MLflow trace directories are masked as well, and services on the host (such as the MLflow server) are unreachable, so a run cannot read the recorded traces (and hence the final answers) of earlier runs;
- the benchmark archive (on figshare or anywhere else, recognized by its contents) and this project's GitHub repository are unreachable at the network level, also through mirrors and fetch proxies; refused requests are listed in the container log (`docker logs cascade_benchmark`);
- the repository `.env` (credentials) and git history are masked; sandboxed code receives only `MP_API_KEY`, which the Materials Project tasks need;
- the repository is mounted read-only at the same absolute path as on the host (agent code writes only to `deep_solver_benchmark/temp_code` and `saved_code`), and `localhost:27017` is forwarded to the MongoDB used by the pymatgen-db tasks, so task semantics are unchanged. MongoDB must listen on an address reachable from containers (the Section 6.5 command binds the Docker bridge address); if it runs elsewhere, set `MONGODB_FORWARD_HOST` and `MONGODB_FORWARD_PORT` in `.env`.

Create `.env` from `.env.example` (Section 5; the sandbox masks this file, so it must exist) and set `REPO_ABS_PATH` in it (or in the shell) to the absolute path of your checkout; the sandbox mounts the repository there, and the sandbox container refuses to start if it is unset. Sandboxed code runs as `SANDBOX_UID:SANDBOX_GID` (default `1000:1000`). Set both in `.env` to the host user that owns the checkout (`id -u`, `id -g`; it must not be root), otherwise sandboxed code cannot write its outputs. The benchmark image builds on the application image, so build that first; its build also copies xTB, enumlib and the LAMMPS potential files from `baselines/claude_code/` (LAMMPS itself comes from the pinned `lammps==2025.7.22.0.0` wheel), so obtain those first as described in [baselines/claude_code/README.md](baselines/claude_code/README.md). Then start the sandbox and verify it before benchmarking (from the repository root):

```bash
export REPO_ABS_PATH="$(pwd -P)"                    # or set it in .env
# and in .env: SANDBOX_UID=<output of id -u>, SANDBOX_GID=<output of id -g>
docker compose build cascade                        # application image (once)
mkdir -p .git                                       # only if the code was downloaded as an archive, not git-cloned
docker compose --profile benchmark up -d benchmark
python deep_solver_benchmark/sandbox_selftest.py   # 25 checks, all must pass
```

One benchmark sandbox per host is supported: the container (`cascade_benchmark`), the `cascade-egress` network, and the `cascade-egress-ca` volume have fixed names. Run one benchmark job per checkout at a time, since every attempt clears the code directories and the Supabase `extracted_code` cache (see Section 6.5).

`single_question_runner.py` defaults to `EXECUTION_SANDBOX=docker` and refuses to start if the container is not running or does not mount this checkout, or if the Supabase extracted-code cache (and, in memory experiments, the memory store) is unreachable, so a run never proceeds with degraded tools (`test_workflow.py` checks this once before a batch or benchmark run). Set `EXECUTION_SANDBOX=local` to opt out explicitly; the path and command filters in `mcp_servers_and_tools/direct_tools/workspace_tools.py` then remain the only protection.

The sandbox container is also the egress gateway for the Dockerized baseline containers (`claude_code`, `codex`): those run on the internal `cascade-egress` network, whose only route to the internet is the sandbox's filtering proxy, so the same network policy applies to every request these containers make themselves (web search tools that run on the model provider's servers, such as Codex `web_search`, are outside the proxy). Start the sandbox before running those baselines.

During benchmark runs the host-side web tools follow the same source policy: search results from, and fetches of, the benchmark archive host, this project's repository, and local addresses are refused (`tavily_search`, `extract_code_from_url`), and the tools write files only to the code directories. Ordinary conversational use of CASCADE is not restricted.

Credentials used by benchmark runs (see Section 5 and `.env.example` for setup):

| Variable | Used by |
|---|---|
| `OPENAI_API_KEY` | GPT backbones (DeepSolver and the in-repo baselines), the Codex and OpenClaw baselines |
| `ANTHROPIC_API_KEY` | Claude backbones, the `claude_code` baseline |
| `MP_API_KEY` | Materials Project tasks |
| `TAVILY_API_KEY` | the CASCADE web-search tool |
| Supabase variables (Section 5.1) | extracted-code cache |
| Neo4j variables (Section 5.2) | knowledge graph tools |

The benchmark image (`docker/Dockerfile.benchmark`) bundles the scientific software the benchmarks execute (LAMMPS, xTB, enumlib, Open Babel, and the pinned Python stack). ORCA is license-restricted and optional: to run the ORCA benchmarks, bind-mount your installation into the `benchmark` service at `/opt/orca` (see the commented volume line in `docker-compose.yml`); the `claude_code` baseline image instead copies ORCA in at build time if it is present (see its README).
