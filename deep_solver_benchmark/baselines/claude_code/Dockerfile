# Dockerfile for Claude Code baseline evaluation with xtb
FROM python:3.12-slim

# Set working directory (not used by agent, but required by Dockerfile)
WORKDIR /tmp

# Install system dependencies and Node.js (required for Claude Code)
# Also install X11 libraries for Open Babel, procps for ps command, gfortran for enumlib, and OpenBLAS for LAMMPS
RUN apt-get update && apt-get install -y \
    git \
    curl \
    build-essential \
    ca-certificates \
    gnupg \
    procps \
    libxrender1 \
    libxext6 \
    libsm6 \
    libice6 \
    gfortran \
    libgfortran5 \
    libopenblas0 \
    libopenmpi40 \
    libhwloc-dev \
    libevent-dev \
    zlib1g \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_20.x nodistro main" | tee /etc/apt/sources.list.d/nodesource.list \
    && apt-get update \
    && apt-get install -y nodejs \
    && rm -rf /var/lib/apt/lists/*

# Install UV package manager
RUN pip install uv

# Copy and install Python packages
# This baseline's own requirements.txt. The override forces lxml>=6.1
# (pymatgen-core needs it; crawl4ai declares <6 but runs on 6) so the
# closure resolves.
COPY requirements.txt /tmp/requirements.txt
COPY requirements-overrides.txt /tmp/requirements-overrides.txt
RUN uv pip install --system --override /tmp/requirements-overrides.txt -r /tmp/requirements.txt

# Install Claude Agent SDK (pinned to the evaluated version)
RUN uv pip install --system claude-agent-sdk==0.1.4

# LAMMPS python module and the serial `lmp` executable, same pinned PyPI wheel
# as the benchmark sandbox (deep_solver_benchmark/requirements-lock.txt)
RUN uv pip install --system lammps==2025.7.22.0.0

# Install Claude Code CLI globally (pinned to the evaluated version)
RUN npm install -g @anthropic-ai/claude-code@2.0.19

# Copy xtb binary from host (statically linked, no dependencies needed)
# This adds the xtb computational chemistry software to the container
COPY xtb /usr/local/bin/xtb
RUN chmod +x /usr/local/bin/xtb

# Copy ORCA directory from host (includes main executable and all auxiliary programs)
# ORCA is a quantum chemistry software package for molecular and periodic calculations
# ORCA is optional: the wildcard copies nothing when orca_6_1_0/ is absent
# (BuildKit), and the ORCA benchmarks then fail while all others work
COPY orca_6_1_0* /opt/orca/
RUN if [ -f /opt/orca/orca ]; then \
        chmod +x /opt/orca/orca /opt/orca/orca_* /opt/orca/autoci_* && \
        ln -s /opt/orca/orca /usr/local/bin/orca; \
    fi

# Copy enumlib executables from host (required for pymatgen EnumerateStructureTransformation)
# These executables are used for structure enumeration in materials science
COPY enum.x /usr/local/bin/enum.x
COPY makeStr.py /usr/local/bin/makeStr.py
RUN chmod +x /usr/local/bin/enum.x /usr/local/bin/makeStr.py

# Copy LAMMPS potential files directory
# This contains 257 potential files for various materials (EAM, MEAM, ADP, etc.)
COPY lammps_potentials /usr/local/share/lammps/potentials
ENV LAMMPS_POTENTIALS=/usr/local/share/lammps/potentials

# Copy runner script to system path (not visible in agent workspace)
# This ensures agent cannot see or modify the runner script
COPY claude_code_runner.py /usr/local/bin/claude_code_runner.py
RUN chmod +x /usr/local/bin/claude_code_runner.py

# Create user (no need for workspace directories since agent uses /tmp)
RUN useradd -m -u 1000 claude_user

# Set environment variables
ENV MP_API_KEY=""
ENV ANTHROPIC_API_KEY=""
ENV PATH="/opt/orca:/usr/local/lib/node_modules/.bin:${PATH}"

# Entrypoint: on the internal cascade-egress network, forward localhost:27017
# to the host MongoDB through the egress gateway (see baseline_entrypoint.sh)
COPY port_forward.py /usr/local/bin/port_forward.py
COPY baseline_entrypoint.sh /usr/local/bin/baseline_entrypoint.sh
RUN chmod +x /usr/local/bin/baseline_entrypoint.sh
ENTRYPOINT ["/usr/local/bin/baseline_entrypoint.sh"]

USER claude_user

# Default command shows help
CMD ["python", "claude_code_runner.py", "--help"]
