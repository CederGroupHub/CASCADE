# SciSkillBench Benchmark Data

The benchmark questions and answers for SciSkillBench are available at Figshare:

**https://doi.org/10.6084/m9.figshare.30924998**

## Setup Instructions

1. Download the zip file from the Figshare link above
2. Extract the zip file outside the repository with password
   `YXH0zE7OzFuLhLAZJLufBY6z`:
   `unzip -P YXH0zE7OzFuLhLAZJLufBY6z SciSkillBench_v2.2.zip -d sciskillbench`
3. Move `sciskillbench/questions_and_answers/` into this directory (the
   execution sandbox masks this directory, so keep the benchmark here and
   nowhere else in the repository)
4. Verify the environment before benchmarking:

```bash
cd evaluation
python verify_benchmark_setup.py
```

The verification runs every reference solution (each in a temporary copy of its
directory) and checks that it still reproduces its stored answer within the
tolerance of both question levels. A full run takes about 10 to 60 minutes
depending on hardware; `--only <benchmark>` (e.g. `--only md`) checks one
benchmark file and `--timeout <seconds>` caps each solution (default 1800).

| Outcome | Meaning |
|---|---|
| PASS | the stored answer is reproduced |
| FAIL | the solution did not reproduce its stored answer; expected and obtained values are printed |
| TIMEOUT | no result within `--timeout` seconds |
| MISSING | the named reference solution is absent |

The exit status is 0 when every entry passes and 1 otherwise. If an entry still
fails with the prerequisites below installed, exclude that question from your
evaluation; we would be grateful if you reported it to xu_huang@berkeley.edu so we can look into it.

The reference solutions run on the host with the Python that launches the
check. They need:

- the Python packages in `../deep_solver_benchmark/requirements-lock.txt`
- `MP_API_KEY` and network access (Materials Project, MPContribs, MDF, Zenodo, Hugging Face)
- MongoDB with the Li2O data for the pymatgen-db tasks
- xTB, Open Babel (`obabel`), LAMMPS (`lmp` and the Python module), enumlib, and `robocrys` on `PATH`
- `LAMMPS_POTENTIALS` pointing to a LAMMPS `potentials/` directory with `Cu_u3.eam` (the `lammps` wheel ships one, see DEVELOPMENT.md, Section 6.5)
- for the five ORCA entries, ORCA 6.1 (license-restricted and optional: without
  it those entries FAIL here and should be excluded from evaluations)

See [../deep_solver_benchmark/DEVELOPMENT.md](../deep_solver_benchmark/DEVELOPMENT.md)
for installation details.
