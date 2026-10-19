#!/usr/bin/env python3
# OpenClaw baseline benchmark runner: runs each SciSkillBench question through
# `openclaw agent --local --json` (GPT backbone, CASCADE MCP tool set, AGENTS.md
# prompt) and writes results in the same per-benchmark JSON layout as the
# claude_code baseline so benchmark_evaluator.py can consume them unchanged.
# A fresh --session-id per (question, level, rep) guarantees run isolation.

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime

OPENCLAW_EXP = os.path.dirname(os.path.abspath(__file__))
CASCADE = os.path.dirname(os.path.dirname(os.path.dirname(OPENCLAW_EXP)))
BENCHMARK_DATA = os.path.join(CASCADE, "benchmark_tasks_and_results")

FULL_SET = [
    "questions_and_answers/data/data_management/pymatgen-db.json",
    "questions_and_answers/data/data_retrieval/matminer_data_retrieval.json",
    "questions_and_answers/data/data_retrieval/mpcontribs.json",
    "questions_and_answers/data/data_retrieval/materials_project.json",
    "questions_and_answers/data/data_retrieval/datasets_from_paper.json",
    "questions_and_answers/data/data_processing/rdkit.json",
    "questions_and_answers/data/data_processing/matminer_data_processing.json",
    "questions_and_answers/data/data_processing/robocrystallographer.json",
    "questions_and_answers/data/data_processing/pymatgen_data_processing.json",
    "questions_and_answers/computation/simulation/xtb.json",
    "questions_and_answers/computation/simulation/ase.json",
    "questions_and_answers/computation/simulation/md.json",
    "questions_and_answers/computation/simulation/orca.json",
    "questions_and_answers/computation/specialized_models_and_toolkits/mlip.json",
    "questions_and_answers/data/data_analysis/pymatgen_data_analysis.json",
]

# Identical to deep_solver_benchmark/baselines/claude_code/claude_code_runner.py
ENHANCED_SUFFIX = (
    " You MUST provide the successful code solution and the execution result. "
    "Importantly, you MUST output a final answer according to the execution result "
    "in the format of {output_type}, considering the unit {unit} (if any). But you "
    "should NOT output unit in the answer. CRITICAL FORMAT REQUIREMENTS: Your final "
    "answer must use standard Python data types only (int, float, list, str) - do "
    "NOT use numpy array format like 'array([...])'. All lists should be in standard "
    "Python list format like [1.2, 3.4, 5.6]. The shape information in the "
    "output_type is for your reference to ensure correct dimensions."
)


def load_questions(json_path):
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    questions = []
    for idx, entry in enumerate(data):
        for level in ("0", "1"):
            query = (entry.get("user_query") or {}).get(level, "")
            if not query or not query.strip():
                continue
            tolerance = entry.get("absolute_tolerance", "N/A")
            if isinstance(tolerance, dict):
                tolerance = tolerance.get(level, "N/A")
            questions.append({
                "original_idx": idx,
                "level": level,
                "query": query,
                "output_type": entry.get("output_type", ""),
                "unit": entry.get("unit", ""),
                "answer": entry.get("answer", "N/A"),
                "tolerance": tolerance,
            })
    return questions


def extract_final_json(text):
    """Find the last balanced JSON object containing 'processed_output'."""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and "processed_output" in obj:
            return obj
    except Exception:
        pass
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL):
        try:
            obj = json.loads(m.group(1))
            if "processed_output" in obj:
                return obj
        except Exception:
            continue
    # Scan brace-balanced candidates from the last '{' backwards.
    starts = [i for i, ch in enumerate(text) if ch == "{"]
    for start in reversed(starts):
        depth = 0
        for end in range(start, len(text)):
            if text[end] == "{":
                depth += 1
            elif text[end] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start:end + 1])
                        if isinstance(obj, dict) and "processed_output" in obj:
                            return obj
                    except Exception:
                        pass
                    break
    return None


def clear_code_cache(log_f):
    """Clear the extracted_code cache before each rep (same per-question
    independence as single_question_runner.py). Requires the repo environment
    (.env) to be loaded, as done by run_openclaw_benchmark.sh."""
    code = (
        f"import sys; sys.path.insert(0, {CASCADE!r}); "
        "from utils.supabase_utils import get_supabase_client, clear_supabase_tables; "
        "clear_supabase_tables(get_supabase_client())"
    )
    try:
        proc = subprocess.run([sys.executable, "-c", code],
                              capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            log_f.write(f"cache clear failed: {proc.stderr[-500:]}\n")
    except Exception as e:
        log_f.write(f"cache clear error: {e}\n")


def ensure_sandbox_mount():
    """The tools execute agent code in the benchmark sandbox, which must mount
    this checkout (see deep_solver_benchmark/DEVELOPMENT.md, Section 6.8)."""
    mounts = subprocess.run(
        ["docker", "inspect", "-f", "{{range .Mounts}}{{println .Destination}}{{end}}",
         "cascade_benchmark"], capture_output=True, text=True, timeout=15).stdout.splitlines()
    if CASCADE not in mounts:
        sys.exit(f"The benchmark sandbox (cascade_benchmark) does not mount this checkout ({CASCADE}).\n"
                 "Set REPO_ABS_PATH to this checkout and recreate it:  "
                 "docker compose --profile benchmark up -d benchmark")


def ensure_code_cache():
    """Stop before the run if the extracted-code cache the CASCADE tools use is
    unreachable (same preflight as single_question_runner.py)."""
    code = (
        f"import sys; sys.path.insert(0, {CASCADE!r}); "
        "from utils.supabase_utils import get_supabase_client; "
        "get_supabase_client().table('extracted_code').select('id').limit(1).execute()"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        sys.exit("Supabase extracted-code cache is not reachable:\n"
                 f"{proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else 'unknown error'}\n"
                 "Check SUPABASE_URL and SUPABASE_SERVICE_KEY, that the Supabase project is not "
                 "paused, and that extracted_code.sql has been run "
                 "(deep_solver_benchmark/DEVELOPMENT.md, Section 5.1).")


# Removes the files of earlier attempts from the tools' code directory (also
# inside the sandbox, where they belong to the sandbox user, as in
# single_question_runner.py) and from the OpenClaw workspace.
_CLEAN_TEMP_CODE = """
import shutil, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from mcp_servers_and_tools.direct_tools import workspace_tools as w
for p in Path(w.CODE_STORAGE_DIR).iterdir():
    if p.name == ".gitkeep":
        continue
    try:
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    except OSError:
        pass
if w.sandbox_active():
    w.reset_sandbox_workspace()
# the OpenClaw workspace holds only the prompt between attempts
workspace = Path(sys.argv[2])
for p in workspace.iterdir():
    if p.name != "AGENTS.md":
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
"""


def clean_temp_code(log_f):
    try:
        proc = subprocess.run([sys.executable, "-c", _CLEAN_TEMP_CODE, CASCADE,
                               os.path.join(OPENCLAW_EXP, "workspace")],
                              capture_output=True, text=True, timeout=240)
        if proc.returncode != 0:
            log_f.write(f"temp_code clean failed: {proc.stderr[-500:]}\n")
    except Exception as e:
        log_f.write(f"temp_code clean error: {e}\n")


def run_one(query, model, timeout_s, log_f):
    session_id = str(uuid.uuid4())
    cmd = [
        "openclaw", "agent", "--local", "--json",
        "--session-id", session_id,
        "--model", model,
        "--timeout", str(timeout_s),
        "-m", query,
    ]
    start = time.time()
    # own process group, so a timeout also stops the MCP bridge and its children
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, cwd=OPENCLAW_EXP, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s + 120)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        # Timeout = genuine task failure: scored as incorrect, not retried on resume.
        return f"Timeout ({timeout_s} s)", None, time.time() - start, session_id, "timeout"
    proc = subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    elapsed = time.time() - start
    log_f.write(f"--- session {session_id} exit={proc.returncode} {elapsed:.0f}s ---\n")
    log_f.write(proc.stderr[-4000:] + "\n")
    log_f.flush()
    if elapsed >= timeout_s:
        # the attempt used up its time limit
        return f"Timeout ({timeout_s} s)", None, elapsed, session_id, "timeout"
    if proc.returncode != 0:
        return "Workflow Failed", None, elapsed, session_id, f"exit {proc.returncode}"
    if "failed to start server" in proc.stderr:
        # the CASCADE tool bridge did not start: the agent had no tools
        return "Workflow Failed", None, elapsed, session_id, "MCP tool server failed to start"
    try:
        out = json.loads(proc.stdout)
        text = "\n".join(p.get("text", "") for p in out.get("payloads") or [])
        usage = ((out.get("meta") or {}).get("agentMeta") or {}).get("usage")
    except Exception as e:
        return "Workflow Failed", None, elapsed, session_id, f"bad CLI JSON: {e}"
    final = extract_final_json(text)
    if final is None and (any(p.get("isError") for p in out.get("payloads") or [])
                          or (out.get("meta") or {}).get("stopReason") == "error"):
        # the model provider failed, so the agent produced no answer
        return "Workflow Failed", usage, elapsed, session_id, "provider error"
    if final is None:
        # Output-format failure by the agent, not a system error: counted wrong,
        # matching claude_code_runner.py which records extraction failures as
        # "Failed".
        log_f.write(f"UNPARSEABLE FINAL MESSAGE:\n{text[-2000:]}\n")
        return "Failed", usage, elapsed, session_id, "no final JSON in reply"
    return str(final.get("processed_output", "Failed")), usage, elapsed, session_id, None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="openai/gpt-5")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--results-dir", required=True)
    parser.add_argument("--timeout", type=int, default=int(os.getenv("ATTEMPT_TIMEOUT_SECONDS") or "1800"))
    parser.add_argument("benchmarks", nargs="*",
                        help="benchmark paths relative to benchmark_tasks_and_results/ (default: full 15)")
    args = parser.parse_args()

    benches = args.benchmarks or FULL_SET
    ensure_sandbox_mount()
    ensure_code_cache()
    os.makedirs(args.results_dir, exist_ok=True)
    log_path = os.path.join(args.results_dir, "openclaw_runner.log")
    log_f = open(log_path, "a", encoding="utf-8")

    for bench_rel in benches:
        bench_path = os.path.join(BENCHMARK_DATA, bench_rel)
        bench_name = os.path.splitext(os.path.basename(bench_rel))[0]
        results_file = os.path.join(args.results_dir, f"results_{bench_name}.json")
        if not os.path.isfile(bench_path):
            sys.exit(f"Benchmark file not found: {bench_path}\n"
                     "Extract the benchmark archive into benchmark_tasks_and_results/ first "
                     "(see benchmark_tasks_and_results/README.md).")
        questions = load_questions(bench_path)
        print(f"=== {bench_name}: {len(questions)} questions x {args.repeat} reps ===", flush=True)

        for q in questions:
            enhanced = q["query"] + ENHANCED_SUFFIX.format(
                output_type=q["output_type"], unit=q["unit"])
            for rep in range(1, args.repeat + 1):
                existing = []
                if os.path.exists(results_file):
                    with open(results_file) as f:
                        existing = json.load(f)
                # Resume-skip: keyed on (question, level, rep); a slot is re-attempted
                # only if its existing record is "Workflow Failed".
                done = any(
                    r["question"] == q["query"] and r["level_id"] == int(q["level"])
                    and r["repetition"] == rep and r["processed_output"] != "Workflow Failed"
                    for r in existing)
                if done:
                    print(f"  q{q['original_idx']} L{q['level']} rep{rep}: skip (done)", flush=True)
                    continue

                clear_code_cache(log_f)
                clean_temp_code(log_f)
                out, usage, elapsed, session_id, err = run_one(
                    enhanced, args.model, args.timeout, log_f)
                record = {
                    "level_id": int(q["level"]),
                    "question": q["query"],
                    "repetition": rep,
                    "timestamp": datetime.now().isoformat(),
                    "execution_time_seconds": elapsed,
                    "answer": str(q["answer"]),
                    "tolerance": str(q["tolerance"]),
                    "processed_output": out,
                    "benchmark": bench_rel.split("questions_and_answers/", 1)[-1],
                    "model": args.model,
                    "session_id": session_id,
                    "usage": usage,
                }
                if err:
                    log_f.write(f"attempt note: {err}\n")
                # a re-attempted slot replaces its earlier "Workflow Failed" record
                existing = [r for r in existing
                            if not (r["question"] == q["query"] and r["level_id"] == int(q["level"])
                                    and r["repetition"] == rep)]
                existing.append(record)
                tmp_file = f"{results_file}.tmp"
                with open(tmp_file, "w") as f:
                    json.dump(existing, f, indent=2, ensure_ascii=False)
                os.replace(tmp_file, results_file)
                status = "ok" if out not in ("Workflow Failed", "Failed") and not out.startswith("Timeout (") else out
                print(f"  q{q['original_idx']} L{q['level']} rep{rep}: {status} "
                      f"{elapsed:.0f}s -> {out[:60]}", flush=True)

    log_f.close()
    print(f"ALL DONE. Results in {args.results_dir}")


if __name__ == "__main__":
    main()
