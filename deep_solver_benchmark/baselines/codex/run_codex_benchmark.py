#!/usr/bin/env python3
# Codex CLI baseline benchmark runner: runs each SciSkillBench question through
# `codex exec --json` (GPT-5, Codex native tool set, AGENTS.md prompt), mirroring
# the claude_code baseline design (off-the-shelf coding agent, no CASCADE MCP
# tools). Every attempt runs in a fresh, fully isolated Docker container (image
# `cascade-codex`, see Dockerfile) with no repository mount, so the benchmark
# bank and answers do not exist inside it. Writes results in the same
# per-benchmark JSON layout so benchmark_evaluator.py can consume them unchanged.

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

try:  # read settings such as ATTEMPT_TIMEOUT_SECONDS from the repository .env
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[3] / ".env", override=True)
except ImportError:
    pass

CODEX_EXP = os.path.dirname(os.path.abspath(__file__))
CASCADE = os.path.dirname(os.path.dirname(os.path.dirname(CODEX_EXP)))
BENCHMARK_DATA = os.path.join(CASCADE, "benchmark_tasks_and_results")
DOCKER_IMAGE = os.getenv("CODEX_DOCKER_IMAGE", "cascade-codex:latest")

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


def run_one(query, timeout_s, log_f, attempt_sessions_dir):
    # One fresh container per attempt, same isolation design as the claude_code
    # baseline: no file mounts (the bank is absent inside), and the session log
    # bind-mounted out so the full agent trajectory is preserved next to the
    # results. The container runs on the internal cascade-egress network: its
    # only route to the internet is the filtering proxy on the benchmark
    # sandbox container, which blocks the benchmark archive host and this
    # project's repository; localhost:27017 is forwarded through the gateway
    # to the host MongoDB.
    container = f"codex_{uuid.uuid4().hex[:12]}"
    cmd = [
        "docker", "run", "--rm", "--name", container,
        "--network", "cascade-egress",
        "--security-opt=no-new-privileges:true", "--cap-drop=ALL",
        "--tmpfs", "/tmp:size=2G,exec",
        "--memory=8g", "--cpus=4",
        "-e", "OPENAI_API_KEY", "-e", "MP_API_KEY",
        "-e", "EGRESS_GATEWAY=cascade_benchmark",
        "-e", "HTTP_PROXY=http://cascade_benchmark:18080",
        "-e", "HTTPS_PROXY=http://cascade_benchmark:18080",
        "-e", "http_proxy=http://cascade_benchmark:18080",
        "-e", "https_proxy=http://cascade_benchmark:18080",
        "-e", "NO_PROXY=127.0.0.1,localhost",
        "-e", "no_proxy=127.0.0.1,localhost",
        "-e", "SSL_CERT_FILE=/etc/cascade-egress/ca-bundle.crt",
        "-e", "REQUESTS_CA_BUNDLE=/etc/cascade-egress/ca-bundle.crt",
        "-e", "CURL_CA_BUNDLE=/etc/cascade-egress/ca-bundle.crt",
        "-e", "GIT_SSL_CAINFO=/etc/cascade-egress/ca-bundle.crt",
        "-e", "NODE_EXTRA_CA_CERTS=/etc/cascade-egress/ca.crt",
        "-v", "cascade-egress-ca:/etc/cascade-egress:ro",
        # one empty session directory per attempt: a later repetition can never
        # read an earlier attempt's trajectory from inside the container
        "-v", f"{attempt_sessions_dir}:/codex-home/sessions",
        DOCKER_IMAGE,
        "codex", "exec", "--json", "--skip-git-repo-check", query,
    ]
    start = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        # Timeout = genuine task failure: scored as incorrect, not retried on resume.
        return f"Timeout ({timeout_s} s)", None, time.time() - start, "timeout"
    elapsed = time.time() - start
    log_f.write(f"--- exit={proc.returncode} {elapsed:.0f}s ---\n")
    log_f.write(proc.stderr[-4000:] + "\n")
    log_f.flush()
    messages, usage, turn_failed = [], None, None
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except Exception:
            continue
        item = ev.get("item") or {}
        if ev.get("type") == "item.completed" and item.get("type") == "agent_message":
            messages.append(item.get("text", ""))
        elif ev.get("type") == "turn.completed":
            usage = ev.get("usage")
        elif ev.get("type") == "turn.failed":
            turn_failed = (ev.get("error") or {}).get("message", "turn.failed")
    if turn_failed:
        return "Workflow Failed", usage, elapsed, f"turn.failed: {turn_failed[:200]}"
    if proc.returncode != 0:
        return "Workflow Failed", usage, elapsed, f"exit {proc.returncode}"
    text = "\n".join(messages)
    final = extract_final_json(text)
    if final is None:
        # Output-format failure by the agent, not a system error: counted wrong,
        # matching claude_code_runner.py which records extraction failures as
        # "Failed".
        log_f.write(f"UNPARSEABLE FINAL MESSAGE:\n{text[-2000:]}\n")
        return "Failed", usage, elapsed, "no final JSON in reply"
    return str(final.get("processed_output", "Failed")), usage, elapsed, None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gpt-5", help="informational; actual model set in config.toml")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--results-dir", required=True)
    parser.add_argument("--timeout", type=int, default=int(os.getenv("ATTEMPT_TIMEOUT_SECONDS") or "1800"))
    parser.add_argument("benchmarks", nargs="*",
                        help="benchmark paths relative to benchmark_tasks_and_results/ (default: full 15)")
    args = parser.parse_args()

    benches = args.benchmarks or FULL_SET
    probe = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}",
                            "cascade_benchmark"], capture_output=True, text=True)
    if probe.returncode != 0 or probe.stdout.strip() != "true":
        sys.exit("The benchmark sandbox container (the egress gateway for baseline "
                 "runs) is not running. Start it first:\n"
                 "  docker compose --profile benchmark up -d benchmark")
    os.makedirs(args.results_dir, exist_ok=True)
    sessions_dir = os.path.abspath(os.path.join(args.results_dir, "codex_sessions"))
    os.makedirs(sessions_dir, exist_ok=True)
    # the container user (uid 1000) must be able to write session logs here
    # even when the host user has a different uid
    os.chmod(sessions_dir, 0o777)
    log_f = open(os.path.join(args.results_dir, "codex_runner.log"), "a", encoding="utf-8")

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
                # Resume-skip: keyed on (question, level, rep); only "Workflow
                # Failed" (system error) records are re-run.
                done = any(
                    r["question"] == q["query"] and r["level_id"] == int(q["level"])
                    and r["repetition"] == rep and r["processed_output"] != "Workflow Failed"
                    for r in existing)
                if done:
                    print(f"  q{q['original_idx']} L{q['level']} rep{rep}: skip (done)", flush=True)
                    continue

                attempt_dir = os.path.join(
                    sessions_dir,
                    f"{bench_name}_q{q['original_idx']}_L{q['level']}_rep{rep}_{int(time.time())}")
                os.makedirs(attempt_dir, exist_ok=True)
                os.chmod(attempt_dir, 0o777)
                out, usage, elapsed, err = run_one(enhanced, args.timeout, log_f, attempt_dir)
                # codex writes session files as the container user; restore them
                # to the host user so the results tree stays owned by the caller
                subprocess.run(["docker", "run", "--rm", "--network", "none",
                                "-v", f"{attempt_dir}:/s", "--entrypoint", "chown",
                                DOCKER_IMAGE, "-R", f"{os.getuid()}:{os.getgid()}", "/s"],
                               capture_output=True)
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
