"""
DevSquad AI - File Management Tools
All paths are sandboxed to the workspace directory.
Adapted from CodePilot AI Project 1.
"""
import os
import shutil
import logging
import zipfile
import io
from pathlib import Path
from config import Config

logger = logging.getLogger(__name__)


def _safe_path(relative_path: str) -> Path:
    """Resolve path and ensure it stays inside workspace."""
    workspace = Config.WORKSPACE_DIR.resolve()
    target = (workspace / relative_path).resolve()
    if not target.is_relative_to(workspace):
        raise PermissionError(
            f"Path '{relative_path}' escapes the workspace. Access denied."
        )
    return target


def create_file(path: str, content: str) -> dict:
    """Create (or overwrite) a file with the given content."""
    try:
        target = _safe_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        logger.info("Created file: %s", target)
        return {
            "success": True,
            "path": path,
            "bytes_written": len(content.encode("utf-8")),
            "message": f"File '{path}' created successfully.",
        }
    except PermissionError as exc:
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error("create_file error: %s", exc)
        return {"success": False, "error": str(exc)}


def read_file(path: str) -> dict:
    """Read a file and return its content."""
    try:
        target = _safe_path(path)
        if not target.exists():
            return {"success": False, "error": f"File '{path}' does not exist."}
        content = target.read_text(encoding="utf-8")
        return {
            "success": True,
            "path": path,
            "content": content,
            "lines": content.count("\n") + 1,
        }
    except PermissionError as exc:
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error("read_file error: %s", exc)
        return {"success": False, "error": str(exc)}


def edit_file(path: str, content: str) -> dict:
    """Overwrite an existing file (also works as upsert)."""
    try:
        target = _safe_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        old_size = target.stat().st_size if target.exists() else 0
        target.write_text(content, encoding="utf-8")
        logger.info("Edited file: %s", target)
        return {
            "success": True,
            "path": path,
            "bytes_written": len(content.encode("utf-8")),
            "previous_bytes": old_size,
            "message": f"File '{path}' updated successfully.",
        }
    except PermissionError as exc:
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error("edit_file error: %s", exc)
        return {"success": False, "error": str(exc)}


def list_files(directory: str = ".") -> dict:
    """List files and directories inside a workspace subdirectory."""
    try:
        target = _safe_path(directory)
        if not target.exists():
            return {"success": False, "error": f"Directory '{directory}' does not exist."}
        entries = []
        for item in sorted(target.iterdir()):
            entries.append({
                "name": item.name,
                "type": "directory" if item.is_dir() else "file",
                "size": item.stat().st_size if item.is_file() else None,
                "relative_path": str(item.relative_to(Config.WORKSPACE_DIR)).replace("\\", "/"),
            })
        return {"success": True, "directory": directory, "entries": entries}
    except PermissionError as exc:
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error("list_files error: %s", exc)
        return {"success": False, "error": str(exc)}


def list_project_files(project_id: str) -> list[dict]:
    """List all files in a project directory recursively."""
    workspace = Config.WORKSPACE_DIR.resolve()
    proj_dir = workspace / project_id

    if not proj_dir.exists():
        return []

    files = []
    for fpath in sorted(proj_dir.rglob("*")):
        if fpath.is_file():
            rel = str(fpath.relative_to(proj_dir)).replace("\\", "/")
            files.append({
                "path": rel,
                "size": fpath.stat().st_size,
                "extension": fpath.suffix,
            })
    return files


def export_project_zip(project_id: str) -> bytes | None:
    """
    Create a ZIP archive of the entire project workspace.
    Excludes .env files and other secret-containing files.
    Returns bytes or None on error.
    """
    workspace = Config.WORKSPACE_DIR.resolve()
    proj_dir = workspace / project_id

    if not proj_dir.exists():
        return None

    EXCLUDED_PATTERNS = {".env", ".env.local", ".env.production",
                         "*.pyc", "__pycache__", "*.db", "*.db-shm", "*.db-wal"}

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for fpath in sorted(proj_dir.rglob("*")):
            if not fpath.is_file():
                continue
            # Exclude secrets
            if fpath.name in {".env", ".env.local"} or fpath.suffix == ".pyc":
                continue
            if "__pycache__" in str(fpath):
                continue
            # Archive path relative to project root
            arcname = str(fpath.relative_to(proj_dir)).replace("\\", "/")
            zf.write(fpath, arcname)
    return buffer.getvalue()


def delete_project_files(project_id: str) -> bool:
    """Safely remove a project's directory inside the workspace."""
    if not project_id or "/" in project_id or "\\" in project_id or project_id in (".", ".."):
        return False
    workspace = Config.WORKSPACE_DIR.resolve()
    proj_dir = (workspace / project_id).resolve()
    if proj_dir == workspace or not proj_dir.is_relative_to(workspace):
        return False
    if proj_dir.exists() and proj_dir.is_dir():
        shutil.rmtree(proj_dir, ignore_errors=True)
        logger.info("Deleted project workspace: %s", proj_dir)
        return True
    return False
