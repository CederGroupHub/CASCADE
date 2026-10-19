#!/usr/bin/env python3
"""Benchmark environment gate: verify every reference solution reproduces its
stored answer in THIS environment before running any agent evaluation.

Run after extracting the benchmark archive (see ../README.md):

    python verify_benchmark_setup.py                 # full sweep
    python verify_benchmark_setup.py --only md       # one benchmark file
    python verify_benchmark_setup.py --timeout 900   # tighter per-solution cap

Every benchmark entry names its reference solution (`solution_code_or_process`)
next to the stored answer and tolerance. This script executes each solution,
reads the answer it prints on its marker line

    FINAL_ANSWER: <value>

and checks it against the stored answer within the tolerance of each question
level. Each solution runs in a fresh temporary copy of its directory.

Outcomes:
  PASS     the stored answer is reproduced
  FAIL     wrong, missing, or erroring output
  TIMEOUT  no result within --timeout seconds
  MISSING  the named reference solution is not in the bank

Exit status: 0 if every entry passes, 1 otherwise. A FAIL means the environment
is missing a prerequisite (see ../README.md) or something the question depends on
has changed upstream.
"""
import argparse
import functools
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

print = functools.partial(print, flush=True)  # noqa: A001  progress shows up in logs

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from benchmark_evaluator import UniversalBenchmarkEvaluator  # noqa: E402

EV = UniversalBenchmarkEvaluator("__setup_gate__")

try:  # credentials such as MP_API_KEY may live in the repository .env
    from dotenv import load_dotenv
    load_dotenv(HERE.parents[1] / ".env")
except ImportError:
    pass


def resolve_solution(bank_file: Path, name: str):
    """Locate the named solution next to the bank file. The default location is
    <bank-stem>_solution_code/<name>; a few benchmarks keep their solutions in a
    differently named sibling *_solution_code directory, and the name may
    include a subdirectory (e.g. the ORCA input-deck runners)."""
    if not name:
        return None
    candidates = [bank_file.parent / f"{bank_file.stem}_solution_code" / name]
    candidates += [d / name for d in sorted(bank_file.parent.glob("*solution_code*"))
                   if d.is_dir()]
    for c in candidates:
        if c.is_file():
            return c
    return None


def iter_bank_entries(bank_root: Path):
    for bank_file in sorted(bank_root.rglob("*.json")):
        try:
            entries = json.loads(bank_file.read_text())
        except Exception:
            continue
        if not isinstance(entries, list):
            continue
        for idx, entry in enumerate(entries):
            if not isinstance(entry, dict) or "answer" not in entry:
                continue
            yield bank_file, idx, entry


def level_tolerances(entry):
    """The tolerance of every question level (the answer is shared)."""
    tol = entry.get("absolute_tolerance", "N/A")
    return list(tol.values()) if isinstance(tol, dict) else [tol]


def printed_answer(stdout: str):
    """The value on the last `FINAL_ANSWER: <value>` line, or None."""
    markers = [ln.strip()[len("FINAL_ANSWER:"):].strip() for ln in stdout.splitlines()
               if ln.strip().startswith("FINAL_ANSWER:")]
    return markers[-1] if markers else None


def matches(value: str, entry) -> bool:
    """True if `value` matches the stored answer under every level's tolerance."""
    expected = EV._parse_result(json.dumps(entry["answer"])
                                if isinstance(entry["answer"], (list, dict))
                                else str(entry["answer"]))
    try:
        for level_tol in level_tolerances(entry):
            tol = EV.scoring_tolerance(expected, EV._parse_tolerance(str(level_tol)))
            ok, _ = EV.compare_answers(EV._parse_result(value), expected, tol)
            if not ok:
                return False
        return True
    except Exception:
        return False


def solution_root(path: Path) -> Path:
    """The *_solution_code directory that holds the solution (and its helpers)."""
    for parent in path.parents:
        if parent.name.endswith("solution_code"):
            return parent
    return path.parent


def run_solution(path: Path, timeout: int):
    """Run the solution in a fresh copy of its directory, so runs neither write
    into the bank nor see files left by earlier runs."""
    root = solution_root(path)
    with tempfile.TemporaryDirectory(prefix="cascade_ref_") as tmp:
        copy = Path(tmp) / root.name
        # a local MongoDB installation kept next to the pymatgen-db solutions is not copied
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns("mongodb-*", "test_db", "*.tgz", "mongodb.log"))
        script = copy / path.relative_to(root)
        cmd = ["bash", script.name] if path.suffix == ".sh" else [sys.executable, "-u", script.name]
        # own process group, so a timeout also stops what the solution started
        proc = subprocess.Popen(cmd, cwd=script.parent, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, errors="replace",
                                start_new_session=True)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default=str(HERE.parent / "questions_and_answers"),
                    help="benchmark bank directory (default: ../questions_and_answers)")
    ap.add_argument("--timeout", type=int, default=1800,
                    help="seconds allowed per reference solution (default 1800)")
    ap.add_argument("--only", default="", help="benchmark file name without .json (e.g. md, ase)")
    args = ap.parse_args()

    bank_root = Path(args.bank)
    if not bank_root.is_dir():
        sys.exit(f"Benchmark bank not found at {bank_root}. "
                 "Extract the archive first (see benchmark_tasks_and_results/README.md).")

    counts = {"PASS": 0, "FAIL": 0, "TIMEOUT": 0, "MISSING": 0}
    problems, seen = [], set()

    def report(status, label, entry, detail_lines=()):
        counts[status] += 1
        print(f"{status:<8} {label}")
        for ln in detail_lines:
            print(f"         | {ln}")
        if status != "PASS":
            problems.append(label)
            if entry.get("notes"):
                print(f"         note: {entry['notes']}")

    for bank_file, idx, entry in iter_bank_entries(bank_root):
        if args.only and args.only != bank_file.stem:
            continue
        sol_name = entry.get("solution_code_or_process", "")
        label = f"{bank_file.stem}[{idx}] {sol_name}"
        sol_path = resolve_solution(bank_file, sol_name)
        if sol_path is None:
            report("MISSING", label, entry)
            continue
        # a solution shared by several entries is re-run only when the stored
        # answers differ, so every distinct stored answer is checked
        key = (sol_path, json.dumps(entry["answer"], sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        try:
            proc = run_solution(sol_path, args.timeout)
        except subprocess.TimeoutExpired:
            report("TIMEOUT", label, entry, [f"no result within {args.timeout} s"])
            continue
        except Exception as e:
            report("FAIL", label, entry, [f"could not run the solution: {e}"])
            continue
        value = printed_answer(proc.stdout)
        if proc.returncode == 0 and value is not None and matches(value, entry):
            report("PASS", label, entry)
        else:
            tail = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-5:]
            report("FAIL", label, entry,
                   [f"expected {json.dumps(entry['answer'])} "
                    f"(tolerance {json.dumps(entry.get('absolute_tolerance'))})",
                    f"got {value} (exit code {proc.returncode})", "last output lines:"] + tail)

    print("\nSummary: " + ", ".join(f"{n} {s.lower()}" for s, n in counts.items()))
    if not any(counts.values()):
        print(f"No benchmark entries matched (bank {bank_root}, --only {args.only!r}).")
        sys.exit(1)
    if problems:
        print("\nSome reference solutions do not reproduce their stored answers in this "
              "environment. Check the prerequisites in benchmark_tasks_and_results/README.md; "
              "if a solution still fails, exclude that question from your evaluation.")
        sys.exit(1)
    scope = f" in {args.only}" if args.only else ""
    print(f"\nEnvironment verified: every reference solution{scope} reproduces its stored answer.")

if __name__ == "__main__":
    main()
