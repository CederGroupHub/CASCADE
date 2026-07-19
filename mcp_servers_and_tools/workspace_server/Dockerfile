FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl bash \
    && rm -rf /var/lib/apt/lists/*

# Download and install uv using the official installer
ADD https://astral.sh/uv/install.sh /uv-installer.sh
RUN sh /uv-installer.sh && rm /uv-installer.sh

# Ensure the installed binary is on the PATH
ENV PATH="/root/.local/bin:$PATH"

# Install the server and its dependencies
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

# Create required directories
RUN mkdir -p /app/generated_code
RUN mkdir -p /app/saved_files
RUN mkdir -p /app/.venvs/ai
RUN mkdir -p /app/forbidden

# Create a virtual environment
RUN uv venv /app/.venvs/ai

# Set the environment variables
ENV CODE_STORAGE_DIR=/app/generated_code
ENV SAVED_FILES_DIR=/app/saved_files
ENV ENV_TYPE=venv-uv
ENV UV_VENV_PATH=/app/.venvs/ai
ENV PROJECT_ROOT=/app
ENV FORBIDDEN_PATH=/app/forbidden
ENV PATH="/app/.venvs/ai/bin:$PATH"

# Specify the command to run the Workspace Server
ENTRYPOINT ["python", "src/workspace_mcp.py"]
