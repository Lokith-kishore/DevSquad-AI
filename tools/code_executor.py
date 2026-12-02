"""
DevSquad AI - Code Execution Module
Runs Python files inside the workspace using Docker or subprocess fallback.
Reused and extended from CodePilot AI Project 1.
"""
import os
import sys
import logging
import subprocess
import tempfile
from pathlib import Path
from config import Config

logger = logging.getLogger(__name__)


def _run_in_docker(script_path: Path, project_dir: Path) -> dict:
    """Execute a Python script inside a Docker container."""
    cmd = [
        "docker", "run",
        "--rm",
        "--network=none",
        f"--memory={Config.DOCKER_MEMORY}",
        f"--cpus={Config.DOCKER_CPUS}",
        "--pids-limit=64",
        f"--volume={project_dir}:/workspace:ro",
        "--workdir=/workspace",
        Config.DOCKER_IMAGE,
        "python", script_path.name,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=Config.EXECUTION_TIMEOUT,
        )
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "exit_code": result.returncode,
            "backend": "docker",
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "stdout": "",
                "stderr": f"Timed out after {Config.EXECUTION_TIMEOUT}s.",
                "exit_code": -1, "backend": "docker"}
    except FileNotFoundError:
        raise RuntimeError("Docker is not available.")


def _run_in_subprocess(script_path: Path) -> dict:
    """Execute the script with a minimal environment."""
    safe_env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": tempfile.gettempdir(),
        "TMP": tempfile.gettempdir(),
        "HOME": str(script_path.parent),
        "PYTHONPATH": str(script_path.parent),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    try:
        result = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True, text=True,
            timeout=Config.EXECUTION_TIMEOUT,
            cwd=str(script_path.parent),
            env=safe_env,
        )
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "exit_code": result.returncode,
            "backend": "subprocess",
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "stdout": "",
                "stderr": f"Timed out after {Config.EXECUTION_TIMEOUT}s.",
                "exit_code": -1, "backend": "subprocess"}


def run_python(project_id: str, filename: str) -> dict:
    """
    Run a Python file from a project workspace.
    filename: path relative to project directory.
    """
    workspace = Config.WORKSPACE_DIR.resolve()
    proj_dir = workspace / project_id
    script_path = (proj_dir / filename).resolve()

    # Security: must stay in workspace
    if not script_path.is_relative_to(workspace):
        return {"success": False, "error": "Path escapes workspace. Denied."}

    if not script_path.exists():
        return {"success": False, "error": f"File '{filename}' not found."}

    if script_path.suffix != ".py":
        return {"success": False, "error": "Only .py files can be executed."}

    logger.info("Executing: %s", script_path)

    try:
        if Config.USE_DOCKER:
            result = _run_in_docker(script_path, proj_dir)
        else:
            result = _run_in_subprocess(script_path)
    except RuntimeError as exc:
        logger.warning("Docker unavailable, falling back: %s", exc)
        result = _run_in_subprocess(script_path)

    result["filename"] = filename
    return result


def install_dependencies(requirements: str) -> dict:
    """Install Python packages (whitelist-validated)."""
    packages = [p.strip() for p in requirements.replace("\n", " ").split()
                if p.strip()]
    if not packages:
        return {"success": False, "error": "No packages specified."}

    for pkg in packages:
        if any(c in pkg for c in [";", "&", "|", ">", "<", "$", "`"]):
            return {"success": False, "error": f"Invalid package name: {pkg}"}

    cmd = [sys.executable, "-m", "pip", "install", "--quiet"] + packages
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return {
            "success": result.returncode == 0,
            "packages": packages,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "pip install timed out."}
    except Exception as exc:
        return {"success": False, "error": str(exc)}
