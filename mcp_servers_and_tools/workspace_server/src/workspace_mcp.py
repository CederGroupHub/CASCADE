"""
Workspace MCP Server
Provides code execution, file management, and dependency handling tools in
Conda / venv / uv virtual environments.

Environment variables:
- CODE_STORAGE_DIR (required): where execute_code writes and runs scripts
- SAVED_FILES_DIR (required): where save_file writes files
- PROJECT_ROOT (required): security boundary for file access
- FORBIDDEN_PATH (required): directory that agents are forbidden to touch
- ENV_TYPE: 'conda' | 'venv' | 'venv-uv' (default 'conda')
- CONDA_ENV_NAME / VENV_PATH / UV_VENV_PATH: matching path for ENV_TYPE
"""

import asyncio
import json
import logging
import os
import platform
import re
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

# Log to stderr so we do not interfere with MCP stdio
logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
if not logger.handlers:
    _h = logging.StreamHandler(sys.stderr)
    _h.setFormatter(logging.Formatter("[%(name)s] %(message)s"))
    logger.addHandler(_h)


# ============================================================================
# ENVIRONMENT CONFIGURATION
# ============================================================================

def _resolve_storage_dir(dir_path: str, project_root: Path) -> str:
    if not dir_path:
        return ""
    p = Path(dir_path)
    return str(p if p.is_absolute() else project_root / dir_path)


def _load_config() -> dict[str, Any]:
    """Read env vars and validate. Called at server startup, not import time."""
    missing = [v for v in ("PROJECT_ROOT", "FORBIDDEN_PATH", "CODE_STORAGE_DIR", "SAVED_FILES_DIR")
               if not os.getenv(v)]
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    project_root = Path(os.environ["PROJECT_ROOT"]).resolve()
    forbidden_path = Path(os.environ["FORBIDDEN_PATH"]).resolve()
    code_storage_dir = _resolve_storage_dir(os.environ["CODE_STORAGE_DIR"], project_root)
    saved_files_dir = _resolve_storage_dir(os.environ["SAVED_FILES_DIR"], project_root)

    env_type = os.getenv("ENV_TYPE", "conda")
    conda_name = os.getenv("CONDA_ENV_NAME")
    venv_path = os.getenv("VENV_PATH")
    uv_venv_path = os.getenv("UV_VENV_PATH")

    if env_type == "conda" and not conda_name:
        raise RuntimeError("Missing required environment variable: CONDA_ENV_NAME (required for conda environment)")
    if env_type == "venv" and not venv_path:
        raise RuntimeError("Missing required environment variable: VENV_PATH (required for virtualenv)")
    if env_type == "venv-uv" and not uv_venv_path:
        raise RuntimeError("Missing required environment variable: UV_VENV_PATH (required for uv virtualenv)")

    Path(code_storage_dir).mkdir(parents=True, exist_ok=True)
    Path(saved_files_dir).mkdir(parents=True, exist_ok=True)

    return {
        "PROJECT_ROOT": project_root,
        "FORBIDDEN_PATH": forbidden_path,
        "CODE_STORAGE_DIR": code_storage_dir,
        "SAVED_FILES_DIR": saved_files_dir,
        "ENV_TYPE": env_type,
        "CONDA_ENV_NAME": conda_name,
        "VENV_PATH": venv_path,
        "UV_VENV_PATH": uv_venv_path,
    }


_config: dict[str, Any] | None = None


def _cfg() -> dict[str, Any]:
    global _config
    if _config is None:
        _config = _load_config()
    return _config


# ============================================================================
# PATH SECURITY
# ============================================================================

def _expand_path(target_path: str) -> str:
    if target_path.startswith("$"):
        env_var = target_path[2:-1] if target_path.startswith("${") else target_path[1:]
        env_value = os.environ.get(env_var)
        if env_value:
            return env_value
    elif target_path.startswith("~"):
        return os.path.expanduser(target_path)
    return target_path


def answer_protection_active() -> bool:
    """Benchmark-mode gate for the benchmark-data protections. Benchmark
    runners always set EXECUTION_SANDBOX; ordinary conversational use never
    does and is not restricted."""
    return bool(os.getenv("EXECUTION_SANDBOX"))


def get_path_forbidden_reason(target_path: str) -> str | None:
    """Return an error message if the path is forbidden, else None."""
    project_root = _cfg()["PROJECT_ROOT"]
    forbidden_path = _cfg()["FORBIDDEN_PATH"]

    abs_target = Path(_expand_path(target_path)).resolve()

    # Inside forbidden directory? (benchmark runs only)
    if answer_protection_active():
        try:
            abs_target.relative_to(forbidden_path)
            return "Cannot access forbidden directory. Please check your path."
        except ValueError:
            pass

    # Outside project root?
    try:
        abs_target.relative_to(project_root)
    except ValueError:
        return "Cannot access files outside project root. Please check your path."

    return None


def extract_paths_from_command(command: str) -> list[str]:
    """Extract potential file paths from a shell command string."""
    forbidden_dir_name = _cfg()["FORBIDDEN_PATH"].name
    paths: list[str] = []
    tokens = re.findall(r'"[^"]*"|\'[^\']*\'|\S+', command)

    for tok in tokens:
        if (tok.startswith('"') and tok.endswith('"')) or (tok.startswith("'") and tok.endswith("'")):
            tok = tok[1:-1]
        if tok.startswith("-") or tok.startswith("--") or tok in {
            "ls", "cat", "find", "grep", "head", "tail", "wc", "sort", "uniq", "xargs"
        }:
            continue
        if ("/" in tok or tok.startswith(".") or tok.startswith("~") or tok.startswith("$")) \
                and not re.match(r"^(\d+>|>|>>|&>)", tok):
            paths.append(tok)

    if forbidden_dir_name in command:
        paths.append(forbidden_dir_name)
    return paths


# ============================================================================
# ENVIRONMENT ACTIVATION AND PACKAGE MANAGER
# ============================================================================

def get_platform_specific_command(python_command: str) -> tuple[str, dict[str, Any]]:
    """Build a shell command that activates the target environment and then runs python_command."""
    cfg = _cfg()
    env_type = cfg["ENV_TYPE"]
    is_windows = platform.system() == "Windows"

    if env_type == "conda":
        name = cfg["CONDA_ENV_NAME"]
        if is_windows:
            return f"conda run -n {name} {python_command}", {"shell": True}
        return (
            f"source $(conda info --base)/etc/profile.d/conda.sh && conda activate {name} && {python_command}",
            {"shell": True, "executable": "/bin/bash"},
        )

    if env_type == "venv":
        venv = Path(cfg["VENV_PATH"])
        if is_windows:
            activate = venv / "Scripts" / "activate.bat"
            return f'"{activate}" && {python_command}', {"shell": True}
        activate = venv / "bin" / "activate"
        return f'source "{activate}" && {python_command}', {"shell": True, "executable": "/bin/bash"}

    if env_type == "venv-uv":
        uv_venv = Path(cfg["UV_VENV_PATH"])
        if is_windows:
            activate = uv_venv / "Scripts" / "activate.bat"
            return f'"{activate}" && {python_command}', {"shell": True}
        activate = uv_venv / "bin" / "activate"
        return f'source "{activate}" && {python_command}', {"shell": True, "executable": "/bin/bash"}

    raise ValueError(f"Unsupported environment type: {env_type}")


def detect_package_manager() -> str:
    try:
        subprocess.run(["uv", "--version"], capture_output=True, timeout=2)
        return "uv"
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    try:
        if os.getenv("CONDA_DEFAULT_ENV"):
            subprocess.run(["conda", "--version"], capture_output=True, timeout=2)
            return "conda"
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return "pip"


def _resolve_package_manager() -> str:
    env_type = _cfg()["ENV_TYPE"]
    if env_type == "conda":
        return "conda"
    if env_type == "venv-uv":
        return "uv"
    return detect_package_manager()


def get_package_manager_commands(package_manager: str) -> dict[str, Any]:
    py = "python" if platform.system() == "Windows" else "python3"
    return {
        "pip": {
            "list": [py, "-m", "pip", "list", "--format=freeze"],
            "show": lambda p: [py, "-m", "pip", "show", p],
            "install": lambda ps: [py, "-m", "pip", "install", *ps],
        },
        "uv": {
            "list": ["uv", "pip", "list", "--format=freeze"],
            "show": lambda p: ["uv", "pip", "show", p],
            "install": lambda ps: ["uv", "pip", "install", *ps],
        },
        "conda": {
            "list": ["conda", "list", "--export"],
            "show": lambda p: ["conda", "list", p],
            "install": lambda ps: ["conda", "install", "-y", *ps],
        },
    }[package_manager]


# ============================================================================
# SUBPROCESS HELPER
# ============================================================================

async def _run(command: str, cwd: str, options: dict[str, Any] | None = None,
               extra_env: dict[str, str] | None = None, timeout: int = 300) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": env,
        "capture_output": True,
        "text": True,
        "timeout": timeout,
    }
    if options:
        kwargs.update(options)
    else:
        kwargs["shell"] = True
    # Run in a thread so we don't block the event loop
    return await asyncio.to_thread(subprocess.run, command, **kwargs)


# ============================================================================
# TOOL IMPLEMENTATIONS
# ============================================================================

async def _execute_code(code: str, filename: str) -> str:
    cfg = _cfg()
    try:
        p = Path(filename)
        abs_file_path = p if p.is_absolute() else Path(cfg["CODE_STORAGE_DIR"]) / filename

        reason = get_path_forbidden_reason(str(abs_file_path))
        if reason:
            return json.dumps({"status": "error", "error": reason, "file_path": str(abs_file_path)})

        abs_file_path.write_text(code, encoding="utf-8")

        py_cmd = f'python -u "{abs_file_path}"' if platform.system() == "Windows" \
            else f'python3 -u "{abs_file_path}"'
        command, options = get_platform_specific_command(py_cmd)

        result = await _run(command, cfg["CODE_STORAGE_DIR"], options, {"PYTHONUNBUFFERED": "1"})
        parts = [s for s in (result.stderr, result.stdout) if s]
        return json.dumps({
            "status": "error" if result.stderr else "success",
            "output": "\n".join(parts),
            "file_path": str(abs_file_path),
        })
    except Exception as e:
        return json.dumps({"status": "error", "error": str(e), "file_path": filename})


async def _read_file(file_path: str) -> str:
    cfg = _cfg()
    try:
        p = Path(file_path)
        abs_path = p if p.is_absolute() else cfg["PROJECT_ROOT"] / file_path

        reason = get_path_forbidden_reason(str(abs_path))
        if reason:
            return json.dumps({"status": "error", "error": reason, "file_path": file_path})

        content = abs_path.read_text(encoding="utf-8")
        return json.dumps({"status": "success", "content": content, "file_path": file_path})
    except Exception as e:
        return json.dumps({"status": "error", "error": str(e), "file_path": file_path})


async def _install_dependencies(packages: list[str]) -> str:
    cfg = _cfg()
    try:
        if not packages:
            return json.dumps({"status": "error", "error": "No packages specified"})

        pm = _resolve_package_manager()
        cmds = get_package_manager_commands(pm)

        if pm == "conda" and cfg["CONDA_ENV_NAME"]:
            install_cmd = ["conda", "install", "-y", "-n", cfg["CONDA_ENV_NAME"], *packages]
        else:
            install_cmd = cmds["install"](packages)

        temp_id = secrets.token_hex(4)
        script_path = Path(cfg["CODE_STORAGE_DIR"]) / f"install_packages_{temp_id}.py"

        script = f'''
import subprocess
import json

def install_packages():
    try:
        result = subprocess.run({install_cmd!r},
                              capture_output=True, text=True, check=True)
        return {{"status": "success", "output": result.stdout, "warnings": result.stderr}}
    except Exception as e:
        return {{"status": "error", "error": str(e)}}

print(json.dumps(install_packages()))
'''
        script_path.write_text(script, encoding="utf-8")

        try:
            py_cmd = f'python -u "{script_path}"' if platform.system() == "Windows" \
                else f'python3 -u "{script_path}"'
            command, options = get_platform_specific_command(py_cmd)
            result = await _run(command, cfg["CODE_STORAGE_DIR"], options, {"PYTHONUNBUFFERED": "1"})
        finally:
            try:
                script_path.unlink()
            except OSError:
                pass

        if result.stderr:
            return json.dumps({
                "status": "error",
                "env_type": cfg["ENV_TYPE"],
                "package_manager": pm,
                "error": result.stderr,
            })

        try:
            return json.dumps(json.loads(result.stdout.strip()))
        except json.JSONDecodeError:
            return json.dumps({
                "status": "error",
                "env_type": cfg["ENV_TYPE"],
                "package_manager": pm,
                "error": f"Failed to parse output: {result.stdout}",
            })
    except Exception as e:
        return json.dumps({"status": "error", "env_type": cfg["ENV_TYPE"], "error": str(e)})


async def _check_installed_packages() -> str:
    cfg = _cfg()
    try:
        pm = _resolve_package_manager()
        cmds = get_package_manager_commands(pm)

        if pm == "conda" and cfg["CONDA_ENV_NAME"]:
            list_cmd = ["conda", "list", "-n", cfg["CONDA_ENV_NAME"], "--export"]
        else:
            list_cmd = cmds["list"]

        temp_id = secrets.token_hex(4)
        script_path = Path(cfg["CODE_STORAGE_DIR"]) / f"list_packages_{temp_id}.py"

        script = f'''
import subprocess
import json

def get_all_installed_packages():
    try:
        result = subprocess.run({list_cmd!r},
                              capture_output=True, text=True, check=True)
        packages = []
        for line in result.stdout.strip().split("\\n"):
            if line and ("==" in line or "=" in line):
                if "==" in line:
                    name, version = line.split("==", 1)
                else:
                    parts = line.split("=")
                    name, version = parts[0], parts[1] if len(parts) > 1 else "unknown"
                packages.append({{"name": name.strip(), "version": version.strip()}})
        return packages
    except Exception as e:
        return {{"error": str(e)}}

all_packages = get_all_installed_packages()
if isinstance(all_packages, list):
    out = {{"status": "success", "total_packages": len(all_packages),
            "packages": all_packages, "package_manager": {pm!r}}}
else:
    out = {{"status": "error", "error": all_packages.get("error", "Unknown error"),
            "package_manager": {pm!r}}}
print(json.dumps(out))
'''
        script_path.write_text(script, encoding="utf-8")

        try:
            py_cmd = f'python -u "{script_path}"' if platform.system() == "Windows" \
                else f'python3 -u "{script_path}"'
            command, options = get_platform_specific_command(py_cmd)
            result = await _run(command, cfg["CODE_STORAGE_DIR"], options, {"PYTHONUNBUFFERED": "1"}, timeout=60)
        finally:
            try:
                script_path.unlink()
            except OSError:
                pass

        if result.stderr:
            return json.dumps({
                "status": "error",
                "env_type": cfg["ENV_TYPE"],
                "package_manager": pm,
                "error": result.stderr,
            })

        try:
            parsed = json.loads(result.stdout.strip())
        except json.JSONDecodeError:
            return json.dumps({
                "status": "error",
                "env_type": cfg["ENV_TYPE"],
                "package_manager": pm,
                "error": f"Failed to parse output: {result.stdout}",
            })

        return json.dumps({
            "status": parsed.get("status", "error"),
            "env_type": cfg["ENV_TYPE"],
            "package_manager": parsed.get("package_manager", pm),
            "total_packages": parsed.get("total_packages", 0),
            "installed_packages": parsed.get("packages", []),
            "error": parsed.get("error"),
        })
    except Exception as e:
        return json.dumps({"status": "error", "env_type": cfg["ENV_TYPE"], "error": str(e)})


def _name_variations(pkg: str) -> set[str]:
    v = {pkg}
    if "-" in pkg:
        v.add(pkg.replace("-", "_"))
        v.add(pkg.replace("-", "."))
    if "_" in pkg:
        v.add(pkg.replace("_", "-"))
    if "." in pkg:
        v.add(pkg.replace(".", "-"))
        v.add(pkg.replace(".", "_"))
    return v


async def _check_package_version(packages: list[str]) -> str:
    cfg = _cfg()
    try:
        if not packages:
            return json.dumps({"status": "error", "error": "No packages specified"})

        pm = _resolve_package_manager()
        cmds = get_package_manager_commands(pm)

        results = []
        for pkg in packages:
            version = "unknown"
            package_path = "unknown"
            location = "unknown"
            error: str | None = None

            # Step 1: Package manager show command
            try:
                if pm == "conda" and cfg["CONDA_ENV_NAME"]:
                    show_cmd = ["conda", "list", "-n", cfg["CONDA_ENV_NAME"], pkg]
                else:
                    show_cmd = cmds["show"](pkg)
                command, options = get_platform_specific_command(" ".join(show_cmd))
                result = await _run(command, cfg["CODE_STORAGE_DIR"], options,
                                    {"PYTHONUNBUFFERED": "1"}, timeout=30)
                for line in result.stdout.split("\n"):
                    if line.startswith("Version:"):
                        version = line.split(":", 1)[1].strip()
                    if line.startswith("Location:"):
                        loc = line.split(":", 1)[1].strip()
                        candidates = [
                            os.path.join(loc, pkg),
                            os.path.join(loc, pkg.replace("-", "_")),
                            os.path.join(loc, pkg.replace("-", "/")),
                        ]
                        if pkg.endswith("-py"):
                            candidates.append(os.path.join(loc, pkg[:-3]))
                        if pkg.count("-") > 1:
                            candidates.append(os.path.join(loc, pkg.split("-")[0]))
                        found = next((c for c in candidates if os.path.exists(c)), None)
                        package_path = found or os.path.join(loc, pkg)
            except Exception as e:
                error = f"{pm} show failed: {e}"

            # Step 2: Try importing and get __file__ / __version__
            try:
                success = False
                for var in _name_variations(pkg):
                    try:
                        py_cmd = (
                            f'python -c "import {var}; print({var}.__file__); '
                            f"print(getattr({var}, '__version__', 'no __version__'))\""
                        )
                        command, options = get_platform_specific_command(py_cmd)
                        result = await _run(command, cfg["CODE_STORAGE_DIR"], options,
                                            {"PYTHONUNBUFFERED": "1"}, timeout=30)
                        if not result.stdout.strip():
                            continue
                        lines = result.stdout.strip().split("\n")
                        if lines and lines[0] != "None":
                            location = lines[0]
                            if package_path == "unknown" and location:
                                package_path = str(Path(location).parent)
                        elif lines and lines[0] == "None":
                            path_cmd = f'python -c "import {var}; print(str({var}.__path__))"'
                            command, options = get_platform_specific_command(path_cmd)
                            r2 = await _run(command, cfg["CODE_STORAGE_DIR"], options,
                                            {"PYTHONUNBUFFERED": "1"}, timeout=30)
                            m = re.search(r"_NamespacePath\(\[['\"]([^'\"]+)['\"]\]\)", r2.stdout.strip())
                            if m:
                                location = m.group(1)
                                if package_path == "unknown":
                                    package_path = str(Path(location).parent)
                        if len(lines) >= 2 and lines[1] != "no __version__":
                            version = lines[1]
                        success = True
                        break
                    except Exception:
                        continue

                if not success:
                    py_cmd = (
                        f'python -c "import importlib; pkg = importlib.import_module(\'{pkg}\'); '
                        f"print(pkg.__file__); print(getattr(pkg, '__version__', 'no __version__'))\""
                    )
                    command, options = get_platform_specific_command(py_cmd)
                    result = await _run(command, cfg["CODE_STORAGE_DIR"], options,
                                        {"PYTHONUNBUFFERED": "1"}, timeout=30)
                    if result.stdout.strip():
                        lines = result.stdout.strip().split("\n")
                        if lines and lines[0] != "None":
                            location = lines[0]
                            if package_path == "unknown" and location:
                                package_path = str(Path(location).parent)
                        elif lines and lines[0] == "None":
                            path_cmd = (
                                f'python -c "import importlib; pkg = importlib.import_module(\'{pkg}\'); '
                                f'print(str(pkg.__path__))"'
                            )
                            command, options = get_platform_specific_command(path_cmd)
                            r2 = await _run(command, cfg["CODE_STORAGE_DIR"], options,
                                            {"PYTHONUNBUFFERED": "1"}, timeout=30)
                            m = re.search(r"_NamespacePath\(\[['\"]([^'\"]+)['\"]\]\)", r2.stdout.strip())
                            if m:
                                location = m.group(1)
                                if package_path == "unknown":
                                    package_path = str(Path(location).parent)
                        if len(lines) >= 2 and lines[1] != "no __version__":
                            version = lines[1]
            except Exception as e:
                if not error:
                    error = f"python import failed: {e}"

            if location and location.endswith("__init__.py"):
                dir_from_location = location[: location.rfind("/__init__.py")]
                if dir_from_location:
                    package_path = dir_from_location

            results.append({
                "package_name": pkg,
                "version": version,
                "package_path": package_path,
                "location": location,
                "error": error,
                "summary": f"Package {pkg} version {version} at {package_path}",
            })

        return json.dumps({
            "status": "success",
            "env_type": cfg["ENV_TYPE"],
            "package_manager": pm,
            "venv_path": cfg.get("VENV_PATH"),
            "package_details": results,
        })
    except Exception as e:
        return json.dumps({
            "status": "error",
            "error": str(e),
            "env_type": cfg["ENV_TYPE"],
            "venv_path": cfg.get("VENV_PATH"),
        })


async def _save_file(content: str, filename: str) -> str:
    cfg = _cfg()
    try:
        p = Path(filename)
        file_path = p if p.is_absolute() else Path(cfg["SAVED_FILES_DIR"]) / filename

        reason = get_path_forbidden_reason(str(file_path))
        if reason:
            return json.dumps({"status": "error", "error": reason, "filename": filename})

        # Append .py for relative paths without extension (matches TS behavior)
        if not p.is_absolute() and not str(file_path).endswith(".py"):
            file_path = Path(str(file_path) + ".py")

        file_path.write_text(content, encoding="utf-8")

        return json.dumps({
            "status": "success",
            "message": "File saved successfully",
            "file_path": str(file_path),
            "filename": filename,
        })
    except Exception as e:
        return json.dumps({"status": "error", "error": str(e)})


async def _execute_shell_command(command: str, working_dir: str | None = None) -> str:
    cfg = _cfg()
    project_root = cfg["PROJECT_ROOT"]
    forbidden_path = cfg["FORBIDDEN_PATH"]
    forbidden_dir_name = forbidden_path.name

    try:
        # 1. Working directory security check
        resolved_working_dir: str | None = None
        if working_dir:
            wp = Path(working_dir)
            abs_wd = wp if wp.is_absolute() else project_root / working_dir
            reason = get_path_forbidden_reason(str(abs_wd))
            if reason:
                return json.dumps({"status": "error", "error": reason})
            resolved_working_dir = str(abs_wd)

        # 2. Extract paths and check each
        for p in extract_paths_from_command(command):
            reason = get_path_forbidden_reason(p)
            if reason:
                return json.dumps({"status": "error", "error": reason})

        # 3. Dangerous patterns referencing the forbidden directory
        if answer_protection_active():
            for verb in ("find", "grep", "cat", "cp", "mv", "rm", "ls", "tar", "zip", "unzip"):
                if re.search(rf"(?<![\w-]){verb}\s+.*{re.escape(forbidden_dir_name)}", command, re.IGNORECASE):
                    return json.dumps({
                        "status": "error",
                        "error": f"Command contains explicit reference to forbidden directory: {command}",
                    })

        # 4. Glob pattern checks (benchmark runs only)
        if answer_protection_active() and forbidden_dir_name in command:
            return json.dumps({
                "status": "error",
                "error": f"Command contains explicit reference to forbidden directory: {command}",
            })
        if answer_protection_active() and "*" in command:
            if (re.search(r"find\s+\.\s", command) or re.search(r"find\s+\.$", command)
                    or re.search(r"find\s+\./\s", command) or re.search(r"find\s+\./$", command)):
                return json.dumps({
                    "status": "error",
                    "error": (f"Glob pattern with relative path could access forbidden content. "
                              f"Please specify a specific directory: {command}"),
                })
            if "/" not in command and "\\" not in command and not re.search(r"find\s+\w+", command):
                return json.dumps({
                    "status": "error",
                    "error": (f"Unrestricted glob pattern could access forbidden content. "
                              f"Please specify a directory: {command}"),
                })

        # 5. Explicitly forbidden commands
        dangerous = [
            "rm -rf", "sudo", "su", "chmod 777", "chown root",
            "dd if=", "mkfs", "fdisk", "mount", "umount",
            "systemctl", "service", "init", "telinit",
            "curl", "wget", "nc", "ncat", "netcat", "socat", "ssh", "scp", "rsync",
        ]
        # Single-word commands match as whole words, so substrings inside
        # ordinary words, paths, or file names ("su" in "summary", "nc" in
        # "benchmark", "init.py") are not misclassified; entries with
        # arguments ("rm -rf", "dd if=") match as prefixes ("rm -rfv").
        for d in dangerous:
            pattern = (rf"(?<![\w.-]){re.escape(d)}(?![\w.-])"
                       if re.fullmatch(r"[a-z]+", d)
                       else rf"(?<![\w.-]){re.escape(d)}")
            if re.search(pattern, command):
                return json.dumps({"status": "error", "error": f"Dangerous commands are forbidden: {d}"})

        cwd = resolved_working_dir or str(project_root)
        result = await _run(command, cwd, {"shell": True}, timeout=300)

        # 6. Output-based leak check
        try:
            rel_forbidden = str(Path(str(forbidden_path)).relative_to(project_root))
        except ValueError:
            rel_forbidden = ""
        patterns = [
            f'"{forbidden_dir_name}"',
            f"/{forbidden_dir_name}/",
            f"{forbidden_dir_name}/",
            str(forbidden_path),
            rel_forbidden,
        ]
        combined = result.stdout + result.stderr
        if answer_protection_active():
            for pat in patterns:
                if pat and pat in combined:
                    return json.dumps({
                        "status": "error",
                        "error": f"Command output contains content from forbidden directory: {pat}",
                    })

        return json.dumps({
            "status": "warning" if result.stderr else "success",
            "stdout": result.stdout,
            "stderr": result.stderr,
        })
    except subprocess.TimeoutExpired:
        return json.dumps({"status": "error", "error": "Command execution timed out"})
    except Exception:
        return json.dumps({"status": "error", "error": "Command execution failed"})


async def _create_and_execute_script(script_content: str, filename: str | None = None,
                                     interpreter: str | None = None) -> str:
    cfg = _cfg()
    try:
        if not filename:
            filename = f"script_{secrets.token_hex(4)}.sh"

        p = Path(filename)
        file_path = p if p.is_absolute() else Path(cfg["CODE_STORAGE_DIR"]) / filename

        reason = get_path_forbidden_reason(str(file_path))
        if reason:
            return json.dumps({"status": "error", "error": reason, "filename": filename})

        if interpreter and not script_content.startswith("#!"):
            final_content = f"#!/usr/bin/env {interpreter}\n\n{script_content}"
        elif not script_content.startswith("#!"):
            final_content = f"#!/usr/bin/env bash\n\n{script_content}"
        else:
            final_content = script_content

        file_path.write_text(final_content, encoding="utf-8")

        if platform.system() != "Windows":
            os.chmod(file_path, 0o755)

        result = await _run(f'"{file_path}"', cfg["CODE_STORAGE_DIR"], {"shell": True}, timeout=300)

        return json.dumps({
            "status": "warning" if result.stderr else "success",
            "stdout": result.stdout,
            "stderr": result.stderr,
            "script_path": str(file_path),
            "script_content": final_content,
        })
    except Exception as e:
        return json.dumps({
            "status": "error",
            "error": str(e),
            "script_path": str(Path(cfg["CODE_STORAGE_DIR"]) / filename) if filename else "unknown",
            "script_content": script_content,
        })


# ============================================================================
# MCP SERVER
# ============================================================================

mcp = FastMCP(
    "mcp_servers_and_tools/workspace_server",
    host=os.getenv("HOST", "127.0.0.1"),
    port=int(os.getenv("PORT", "8054")),
)


@mcp.tool()
async def execute_code(code: str, filename: str | None = None) -> str:
    """Execute Python code in the configured environment.

    Code is written to CODE_STORAGE_DIR and executed under the configured
    conda/venv/uv virtual environment.

    Args:
        code: Python code to execute.
        filename: Optional name for the saved file (a random suffix is appended
                  to avoid collisions).
    """
    if not code:
        return json.dumps({
            "status": "error",
            "error": "Code is required",
            "suggestion": "Please provide Python code to execute",
        })
    suffix = secrets.token_hex(4)
    if filename:
        base = re.sub(r"\.py$", "", filename)
        actual = f"{base}_{suffix}.py"
    else:
        actual = f"code_{suffix}.py"
    return await _execute_code(code, actual)


@mcp.tool()
async def read_file(file_path: str) -> str:
    """Read the content of any text file (Python code, logs, outputs, etc.).

    Absolute paths are used as-is; relative paths are resolved from PROJECT_ROOT.
    """
    if not file_path:
        return json.dumps({
            "status": "error",
            "error": "File path is required",
            "suggestion": "Please provide a valid file path to read",
        })
    return await _read_file(file_path)


@mcp.tool()
async def install_dependencies(packages: list[str]) -> str:
    """Install Python dependencies using the configured package manager.

    Args:
        packages: List of package names to install.
    """
    if isinstance(packages, str):
        try:
            parsed = json.loads(packages)
            packages = parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            packages = [packages]

    if not isinstance(packages, list):
        return json.dumps({
            "status": "error",
            "error": "Valid packages array is required",
            "suggestion": 'Please provide packages as an array, e.g., {"packages": ["package1", "package2"]}',
        })

    packages = [p.strip() for p in packages if isinstance(p, str) and p.strip()]
    if not packages:
        return json.dumps({
            "status": "error",
            "error": "No valid package names provided",
            "suggestion": "Please provide at least one valid package name",
        })
    return await _install_dependencies(packages)


@mcp.tool()
async def check_installed_packages() -> str:
    """List all installed packages in the current Python environment."""
    return await _check_installed_packages()


@mcp.tool()
async def check_package_version(packages: list[str]) -> str:
    """Check specific package versions, installation paths, and module locations.

    Handles common name variations (hyphens, underscores, dots).

    Args:
        packages: List of package names to check.
    """
    if isinstance(packages, str):
        try:
            parsed = json.loads(packages)
            packages = parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            packages = [packages]

    if not isinstance(packages, list):
        return json.dumps({
            "status": "error",
            "error": "Valid packages array is required",
            "suggestion": 'Please provide packages as an array, e.g., {"packages": ["package1", "package2"]}',
        })

    packages = [p.strip() for p in packages if isinstance(p, str) and p.strip()]
    if not packages:
        return json.dumps({
            "status": "error",
            "error": "No valid package names provided",
            "suggestion": "Please provide at least one valid package name",
        })
    return await _check_package_version(packages)


@mcp.tool()
async def save_file(content: str, filename: str) -> str:
    """Save a file to SAVED_FILES_DIR (or an absolute path).

    Args:
        content: File content to write.
        filename: Absolute path, or filename relative to SAVED_FILES_DIR.
    """
    if content is None:
        return json.dumps({
            "status": "error",
            "error": "Content is required",
            "suggestion": "Please provide file content to save",
        })
    if not filename:
        return json.dumps({
            "status": "error",
            "error": "Filename is required",
            "suggestion": "Please provide a filename for the file",
        })
    return await _save_file(content, filename)


@mcp.tool()
async def execute_shell_command(command: str, working_dir: str | None = None) -> str:
    """Execute a shell command with security checks.

    Absolute paths for working_dir are used as-is; relative paths are resolved
    from PROJECT_ROOT (which is also the default). Dangerous commands and
    references to the forbidden directory are blocked.
    """
    if not command:
        return json.dumps({
            "status": "error",
            "error": "Command is required",
            "suggestion": "Please provide a shell command to execute",
        })
    return await _execute_shell_command(command, working_dir)


@mcp.tool()
async def create_and_execute_script(script_content: str, filename: str | None = None,
                                    interpreter: str | None = None) -> str:
    """Create a shell script in CODE_STORAGE_DIR and execute it.

    A shebang is added automatically if the script does not have one; defaults
    to /usr/bin/env bash if no interpreter is specified.
    """
    if not script_content:
        return json.dumps({
            "status": "error",
            "error": "Script content is required",
            "suggestion": "Please provide script content to create and execute",
        })
    return await _create_and_execute_script(script_content, filename, interpreter)


if __name__ == "__main__":
    # Force config validation on startup so missing env vars fail fast
    _cfg()
    mcp.run()
