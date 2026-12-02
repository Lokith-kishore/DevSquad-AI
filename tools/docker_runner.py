"""
DevSquad AI - Docker-based Isolated Code Execution
Applies CPU, memory, time, and network limits.
Falls back to subprocess if Docker is unavailable.
"""
import sys
import os
import logging
import subprocess
import tempfile
from pathlib import Path
from config import Config

logger = logging.getLogger(__name__)


class DockerRunner:
    """
    Runs Python scripts inside a Docker container with hard resource limits.
    - No network access (--network=none)
    - 256 MB RAM cap
    - 0.5 CPU cap
    - 64 process limit
    - Workspace mounted read-only
    - No host env vars exposed
    """

    def run(self, project_id: str, script_rel: str) -> dict:
        workspace = Config.WORKSPACE_DIR.resolve()
        proj_dir = workspace / project_id
        script_path = (proj_dir / script_rel).resolve()

        # Sandbox check
        if not script_path.is_relative_to(workspace):
            return {"success": False, "error": "Path escapes workspace."}
        if not script_path.exists():
            return {"success": False, "error": f"Script not found: {script_rel}"}

        cmd = [
            "docker", "run",
            "--rm",
            "--network=none",
            f"--memory={Config.DOCKER_MEMORY}",
            "--memory-swap=0",
            f"--cpus={Config.DOCKER_CPUS}",
            "--pids-limit=64",
            "--read-only",
            "--tmpfs=/tmp:size=32m",
            "--security-opt=no-new-privileges",
            f"--volume={proj_dir}:/workspace:ro",
            "--workdir=/workspace",
            "--user=nobody",
            Config.DOCKER_IMAGE,
            "python", script_rel,
        ]

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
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
            return {
                "success": False,
                "stdout": "",
                "stderr": f"Execution timed out after {Config.EXECUTION_TIMEOUT}s.",
                "exit_code": -1,
                "backend": "docker",
            }
        except FileNotFoundError:
            logger.warning("Docker not found, falling back to subprocess")
            return self._subprocess_fallback(script_path, proj_dir)
        except Exception as exc:
            logger.error("Docker run failed: %s", exc)
            return {"success": False, "error": str(exc), "backend": "docker"}

    def _subprocess_fallback(self, script_path: Path, proj_dir: Path) -> dict:
        """Sandboxed subprocess execution when Docker is unavailable."""
        safe_env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(proj_dir),
            "HOME": str(proj_dir),
            "TEMP": tempfile.gettempdir(),
            "TMP": tempfile.gettempdir(),
        }
        # Explicitly exclude any secret env vars
        for secret_key in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY",
                           "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
            safe_env.pop(secret_key, None)

        try:
            result = subprocess.run(
                [sys.executable, str(script_path)],
                capture_output=True,
                text=True,
                timeout=Config.EXECUTION_TIMEOUT,
                cwd=str(proj_dir),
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
            return {
                "success": False,
                "stdout": "",
                "stderr": f"Timed out after {Config.EXECUTION_TIMEOUT}s.",
                "exit_code": -1,
                "backend": "subprocess",
            }

    def docker_available(self) -> bool:
        """Check whether Docker daemon is reachable."""
        try:
            r = subprocess.run(
                ["docker", "info"],
                capture_output=True,
                timeout=5,
            )
            return r.returncode == 0
        except Exception:
            return False


def run_tests_in_docker(project_id: str, test_dir: str = "tests") -> dict:
    """
    Run pytest inside Docker for complete isolation.
    Falls back to subprocess when Docker is unavailable.
    """
    workspace = Config.WORKSPACE_DIR.resolve()
    proj_dir = workspace / project_id
    abs_test_dir = (proj_dir / test_dir).resolve()

    if not abs_test_dir.is_relative_to(workspace) or not abs_test_dir.exists():
        return {"success": False, "total": 0, "passed": 0, "failed": 0,
                "errors": 1, "output": f"Test dir '{test_dir}' not found.",
                "error": f"Test dir '{test_dir}' not found."}

    runner = DockerRunner()
    if not runner.docker_available():
        # Subprocess fallback
        return _run_pytest_subprocess(proj_dir, abs_test_dir)

    cmd = [
        "docker", "run",
        "--rm",
        "--network=none",
        f"--memory={Config.DOCKER_MEMORY}",
        f"--cpus={Config.DOCKER_CPUS}",
        "--pids-limit=128",
        f"--volume={proj_dir}:/workspace:ro",
        "--workdir=/workspace",
        Config.DOCKER_IMAGE,
        "sh", "-c",
        f"pip install pytest -q 2>/dev/null && python -m pytest {test_dir} -v --tb=short --no-header"
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=Config.EXECUTION_TIMEOUT * 3,
        )
        output = result.stdout + result.stderr
        return _parse_pytest_output(output, result.returncode)
    except subprocess.TimeoutExpired:
        return {"success": False, "total": 0, "passed": 0, "failed": 0,
                "errors": 1, "output": "Docker test run timed out.",
                "error": "Docker test run timed out."}
    except FileNotFoundError:
        return _run_pytest_subprocess(proj_dir, abs_test_dir)


def _run_pytest_subprocess(proj_dir: Path, test_dir: Path) -> dict:
    cmd = [sys.executable, "-m", "pytest", str(test_dir),
           "-v", "--tb=short", "--no-header"]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=Config.EXECUTION_TIMEOUT * 2,
            cwd=str(proj_dir),
        )
        output = result.stdout + result.stderr
        return _parse_pytest_output(output, result.returncode)
    except subprocess.TimeoutExpired:
        return {"success": False, "total": 0, "passed": 0,
                "failed": 0, "errors": 1, "output": "Timed out."}
    except Exception as exc:
        return {"success": False, "total": 0, "passed": 0,
                "failed": 0, "errors": 1, "output": str(exc), "error": str(exc)}


def _parse_pytest_output(output: str, returncode: int) -> dict:
    import re
    passed = failed = errors = 0
    for line in output.splitlines():
        m = re.search(r"(\d+) passed", line)
        if m:
            passed = int(m.group(1))
        m = re.search(r"(\d+) failed", line)
        if m:
            failed = int(m.group(1))
        m = re.search(r"(\d+) error", line)
        if m:
            errors = int(m.group(1))

    total = passed + failed + errors
    return {
        "success": returncode == 0,
        "total": max(total, 1) if passed > 0 else total,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "output": output,
        "exit_code": returncode,
    }
