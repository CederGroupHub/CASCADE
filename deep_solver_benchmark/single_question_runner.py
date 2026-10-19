#!/usr/bin/env python3
"""
Single question runner - executes one repetition of one question in isolation.
"""

import sys
import os
# Add the current directory to Python path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Add project root for absolute imports when invoked from benchmark
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Load environment variables from .env file (if exists)
# Priority: .env file > shell environment (.bashrc) > code defaults
from dotenv import load_dotenv
load_dotenv(override=True)

from utils.quiet_utils import setup_quiet_mode, silence_external_output, reapply_quiet_mode
from utils import get_supabase_client, clear_supabase_tables, retry_with_backoff, call_tool_with_retry

setup_quiet_mode()

import sys
import os
import asyncio
import logging
import traceback
import time
import argparse
from datetime import datetime

import mlflow

# MLflow configuration is handled in test_workflow.py to avoid duplication

def ensure_execution_sandbox():
    """Benchmark runs execute agent code in the sandbox container by default
    (EXECUTION_SANDBOX=docker), where benchmark answers and results are masked
    out of the filesystem. Fails fast with instructions when the container is
    not running; set EXECUTION_SANDBOX=local to opt out explicitly."""
    import subprocess
    mode = (os.getenv("EXECUTION_SANDBOX") or "").strip().lower() or "docker"
    os.environ["EXECUTION_SANDBOX"] = mode
    if mode != "docker":
        print("Warning: EXECUTION_SANDBOX=local: agent code runs on the host, protected "
              "only by the path/command filters.")
        return
    container = os.getenv("EXECUTION_SANDBOX_CONTAINER", "cascade_benchmark")
    try:
        probe = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", container],
            capture_output=True, text=True, timeout=15)
        running = probe.returncode == 0 and probe.stdout.strip() == "true"
    except Exception:
        running = False
    if not running:
        raise SystemExit(
            f"Execution sandbox container '{container}' is not running.\n"
            "Start it with:  docker compose --profile benchmark up -d benchmark\n"
            "(one-time setup: deep_solver_benchmark/DEVELOPMENT.md, Section 6.8)\n"
            "or opt out explicitly with:  export EXECUTION_SANDBOX=local")
    try:
        sandbox_uid = int(os.getenv("SANDBOX_UID", "1000") or "0")
    except ValueError:
        sandbox_uid = 0
    if sandbox_uid == 0:
        raise SystemExit("SANDBOX_UID must be a non-root user (the sandbox firewall exempts root); "
                         "set it to the owner of this checkout (id -u) in .env.") from None
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mounts = subprocess.run(
        ["docker", "inspect", "-f", "{{range .Mounts}}{{println .Destination}}{{end}}", container],
        capture_output=True, text=True, timeout=15).stdout.splitlines()
    if repo not in mounts:
        raise SystemExit(
            f"Execution sandbox container '{container}' does not mount this checkout ({repo}).\n"
            "Set REPO_ABS_PATH to this checkout and recreate it:  "
            "docker compose --profile benchmark up -d benchmark")
    print(f"Execution sandbox active (container: {container})")


def ensure_tool_services():
    """Fail fast when a service the agents' tools depend on is unreachable, so
    a benchmark never runs with silently degraded tools: the Supabase
    extracted-code cache, and the memory store in memory experiments."""
    try:
        get_supabase_client().table("extracted_code").select("id").limit(1).execute()
    except Exception as e:
        raise SystemExit(
            f"Supabase extracted-code cache is not reachable ({e}).\n"
            "Check SUPABASE_URL and SUPABASE_SERVICE_KEY, that the Supabase project is not "
            "paused, and that extracted_code.sql has been run "
            "(deep_solver_benchmark/DEVELOPMENT.md, Section 5.1).") from None
    memory_user = os.getenv("MEMORY_USER_ID")
    if memory_user:
        try:
            from mcp_servers_and_tools.direct_tools.memory_tools import mem0
            mem0.search("benchmark preflight", user_id=memory_user, limit=1)
        except Exception as e:
            raise SystemExit(
                f"Memory store is not reachable ({e}).\n"
                "Check SUPABASE_DATABASE_URL and the Neo4j settings "
                "(deep_solver_benchmark/DEVELOPMENT.md, Sections 5 and 6.7).") from None
    print("Tool services reachable (extracted-code cache" + (", memory store)" if memory_user else ")"))


# set once this attempt's record is written, so a later error does not add a second one
_ATTEMPT_RECORDED = False


async def run_single_question(question_idx, query, rep, experiment_name, results_file, expected_answer, tolerance, benchmark):
    """Run a single question repetition."""
    
    import os
    # Create directory for results file if it doesn't exist
    results_dir = os.path.dirname(results_file)
    if results_dir:  # Only create directory if there's a path
        os.makedirs(results_dir, exist_ok=True)
    
    # Clear Supabase tables before each question to ensure independent queries
    supabase_client = get_supabase_client()
    clear_supabase_tables(supabase_client)

    # Import the complete workflow function
    from test_workflow import materials_agent_workflow, clean_temp_code_directory

    # Remove agent-generated files of earlier attempts, so attempts stay
    # independent however this runner is invoked. In the sandbox the files are
    # owned by the sandbox user, so they are also removed from inside it.
    clean_temp_code_directory()
    if os.getenv("EXECUTION_SANDBOX", "").lower() == "docker":
        from mcp_servers_and_tools.direct_tools.workspace_tools import reset_sandbox_workspace
        reset_sandbox_workspace()
    
    # Reapply quiet mode after imports to silence any newly created loggers
    reapply_quiet_mode()
    
    print("Starting complete materials agent workflow for this run...")
    
    mlflow.set_experiment(experiment_name)
    run_name = f"workflow_batch_q{question_idx}_rep{rep}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    
    with mlflow.start_run(run_name=run_name):
        mlflow.log_param("query", query)
        mlflow.log_param("query_type", "materials_science")
        mlflow.log_param("tracking_enabled", True)
        mlflow.log_param("repeat_index", rep)
        
        # Record start time for execution
        workflow_start_time = time.time()
        
        # Memory experiments: the memory-enabled agents expect the user id inside
        # the message (same format as conversational_system/core/deep_solver.py).
        # Results files keep the original question text.
        memory_user = os.getenv("MEMORY_USER_ID")
        wf_query = f"User ID: {memory_user}\nQuery: {query}" if memory_user else query

        try:
            result = await materials_agent_workflow(wf_query)
            
            # Calculate execution time
            workflow_end_time = time.time()
            execution_time = workflow_end_time - workflow_start_time
            # Ensure we have a proper FinalResult object
            if not hasattr(result, 'processed_output'):
                # If somehow we get an invalid result, treat as failure
                print("[warn] Warning: Invalid result object, treating as failure")
                result_data = {
                    "level_id": question_idx,
                    "question": query,
                    "repetition": rep,
                    "timestamp": datetime.now().isoformat(),
                    "execution_time_seconds": execution_time,
                    "answer": str(expected_answer),
                    "tolerance": str(tolerance),
                    "processed_output": "Workflow Failed",
                    "benchmark": benchmark
                }
            else:
                # Normal successful workflow result
                result_data = {
                    "level_id": question_idx,
                    "question": query,
                    "repetition": rep,
                    "timestamp": datetime.now().isoformat(),
                    "execution_time_seconds": execution_time,
                    "answer": str(expected_answer),
                    "tolerance": str(tolerance),
                    "processed_output": result.processed_output,
                    "benchmark": benchmark
                }
        except Exception as e:
            # Calculate execution time even for failures
            workflow_end_time = time.time()
            execution_time = workflow_end_time - workflow_start_time
            
            print(f"[warn] Workflow failed: {e}")
            print(traceback.format_exc())
            # Always record failure as a result
            result_data = {
                "level_id": question_idx,
                "question": query,
                "repetition": rep,
                "timestamp": datetime.now().isoformat(),
                "execution_time_seconds": execution_time,
                "answer": str(expected_answer),
                "tolerance": str(tolerance),
                "processed_output": "Workflow Failed",
                "benchmark": benchmark
            }
            result = f"[error] Workflow failed.\n\nError: {str(e)}\n\nTraceback:\n{traceback.format_exc()}"
        
        # Handle both FinalResult objects and string errors for display
        if hasattr(result, 'processed_output'):
            output = f"""
WORKFLOW RESULTS:
================
Success: {result.success}
Original Query: {result.original_user_query}

Final Code:
-----------
{result.final_code}

Execution Results:
-----------------
{result.execution_results}

===FINAL_PROCESSED_OUTPUT_START===
{result.processed_output}
===FINAL_PROCESSED_OUTPUT_END===
"""
        else:
            output = f"{str(result)}\n\n===FINAL_PROCESSED_OUTPUT_START===\nWorkflow Failed\n===FINAL_PROCESSED_OUTPUT_END==="
        
        print(f"\n{'='*80}\nFINAL OUTPUT\n{'='*80}\n{output}")
        
        # Use the result_data we already created (ensures all cases are recorded)
        import json
        
        # When saving results:
        # Use results_file directly
        if os.path.exists(results_file):
            with open(results_file, "r") as f:
                all_results = json.load(f)
        else:
            all_results = []
        
        all_results.append(result_data)

        tmp = results_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(all_results, f, indent=2, ensure_ascii=False)
        os.replace(tmp, results_file)
        global _ATTEMPT_RECORDED
        _ATTEMPT_RECORDED = True

        # Memory experiments: a solution is saved to memory only if it scores correct.
        if memory_user and os.getenv("MEMORY_READ_ONLY", "").lower() != "true" \
                and hasattr(result, "processed_output"):
            try:
                sys.path.insert(0, os.path.join(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "benchmark_tasks_and_results", "evaluation"))
                from benchmark_evaluator import UniversalBenchmarkEvaluator
                ev = UniversalBenchmarkEvaluator("__guardrail_no_file__")
                expected_parsed = ev._parse_result(str(expected_answer))
                ok, _ = ev.compare_answers(
                    ev._parse_result(str(result.processed_output)),
                    expected_parsed,
                    ev.scoring_tolerance(expected_parsed, ev._parse_tolerance(str(tolerance))),
                )
                if ok:
                    import hashlib
                    import json
                    ledger_path = os.path.join(
                        os.path.dirname(results_file) or ".",
                        f"memory_ledger_{memory_user}.json")
                    task_key = f"{benchmark}|{question_idx}|{hashlib.md5(query.encode()).hexdigest()[:12]}"
                    try:
                        with open(ledger_path) as lf:
                            ledger = set(json.load(lf))
                    except Exception:
                        ledger = set()
                    if task_key in ledger:
                        print("Memory save skipped (verified solution for this task already stored)")
                    else:
                        from mcp_servers_and_tools.direct_tools.memory_tools import mem0
                        # Store code only, never the answer value: the next run must
                        # re-execute the code to derive the result (prevents answer
                        # memorization and keeps cross-model transfer clean).
                        content = (f"Task: {query}\n\n"
                                   f"Verified working solution code:\n{result.final_code}\n\n"
                                   f"This code was verified to produce a correct answer.")
                        # Two-phase save: LLM-extracted facts (vector + graph), then
                        # the VERBATIM solution (vector only) so the exact working
                        # code is retrievable on later passes.
                        mem0.add(content, user_id=memory_user,
                                 metadata={"benchmark": benchmark}, infer=True)
                        _orig_graph = mem0.enable_graph
                        mem0.enable_graph = False
                        try:
                            mem0.add(content, user_id=memory_user,
                                     metadata={"benchmark": benchmark}, infer=False)
                        finally:
                            mem0.enable_graph = _orig_graph
                        ledger.add(task_key)
                        with open(ledger_path, "w") as lf:
                            json.dump(sorted(ledger), lf, indent=1)
                        print("Memory saved (answer verified within tolerance)")
                else:
                    print("Memory not saved (answer did not verify)")
            except Exception as me:
                print(f"Memory guardrail error (nothing saved): {me}")

        # Cleanup crawler/browser WITHIN async context to prevent hanging on exit
        try:
            from mcp_servers_and_tools.direct_tools.research_tools import cleanup_crawler
            await cleanup_crawler()
        except Exception:
            pass  # Ignore cleanup errors

async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--question-idx", type=int, required=True)
    parser.add_argument("--query", type=str, required=True)
    parser.add_argument("--rep", type=int, required=True)
    parser.add_argument("--experiment-name", type=str, required=True)
    parser.add_argument("--results-file", type=str, required=True)
    parser.add_argument("--expected-answer", type=str, required=True)
    parser.add_argument("--tolerance", type=str, required=True)
    parser.add_argument("--benchmark", type=str, required=True)
    args = parser.parse_args()
    ensure_execution_sandbox()
    ensure_tool_services()
    
    # Record start time for critical error handling
    main_start_time = time.time()
    
    try:
        await run_single_question(
            args.question_idx,
            args.query,
            args.rep,
            args.experiment_name,
            args.results_file,
            args.expected_answer,
            args.tolerance,
            args.benchmark
        )
    except Exception as e:
        if _ATTEMPT_RECORDED:
            print(f"[error] Error after the attempt was recorded: {e}")
            sys.exit(1)
        print(f"[error] Critical error on question {args.question_idx} repetition {args.rep}: {e}")
        
        # Save critical error to consolidated JSON file (e.g., import errors, MLflow setup failures)
        import json
        import os
        from datetime import datetime
        
        # Record execution time for critical errors (time from start of main to error)
        critical_error_time = time.time()
        # Use actual time elapsed before critical error occurred
        execution_time = critical_error_time - main_start_time
        
        critical_error_data = {
            "level_id": args.question_idx,
            "question": args.query,
            "repetition": args.rep,
            "timestamp": datetime.now().isoformat(),
            "execution_time_seconds": execution_time,
            "answer": str(args.expected_answer),
            "tolerance": str(args.tolerance),
            "processed_output": "Workflow Failed",
            "benchmark": args.benchmark
        }
        
        # Append to results file
        results_file = args.results_file
        if os.path.exists(results_file):
            with open(results_file, "r") as f:
                all_results = json.load(f)
        else:
            all_results = []
        
        all_results.append(critical_error_data)

        tmp = results_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(all_results, f, indent=2, ensure_ascii=False)
        os.replace(tmp, results_file)
        
        print(f"Critical error recorded to: {results_file}")
        sys.exit(1)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nSingle run interrupted by user")
        # MCP servers are now managed by MCPServerManager
    except Exception as e:
        print(f"\nSingle run failed: {e}")
        sys.exit(1)
    finally:
        # Explicitly cleanup crawler/browser to prevent hanging on exit
        try:
            from mcp_servers_and_tools.direct_tools.research_tools import cleanup_crawler
            asyncio.run(cleanup_crawler())
        except Exception:
            pass  # Ignore cleanup errors
