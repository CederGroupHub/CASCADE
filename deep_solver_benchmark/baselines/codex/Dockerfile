# Codex CLI baseline image: the claude_code baseline environment (full
# scientific software stack; build that image first, see
# ../claude_code/README.md) with the Codex CLI installed in place of
# Claude Code. Build from this directory:
#
#   docker build -t cascade-codex .
#
# Each benchmark question runs in a fresh, fully isolated container
# (no file mounts, see run_codex_benchmark.py): the benchmark bank and
# answers simply do not exist inside it.
FROM claude_code-claude-code-baseline:latest

USER root
RUN npm install -g @openai/codex@0.144.0

# Codex configuration and the workspace prompt are baked into the image.
ENV CODEX_HOME=/codex-home
COPY config.toml /codex-home/config.toml
COPY workspace/AGENTS.md /workspace/AGENTS.md
# Session logs land in /codex-home/sessions; the runner bind-mounts a host
# directory there so the full agent trajectories survive the container.
RUN mkdir -p /codex-home/sessions && \
    chown -R claude_user:claude_user /codex-home /workspace

# The entrypoint turns the OPENAI_API_KEY environment variable into Codex
# API-key auth inside the ephemeral container.
COPY docker-entrypoint.sh /usr/local/bin/codex-entrypoint.sh
RUN chmod +x /usr/local/bin/codex-entrypoint.sh
ENTRYPOINT ["/usr/local/bin/codex-entrypoint.sh"]

WORKDIR /workspace
USER claude_user
