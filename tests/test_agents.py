"""
DevSquad AI - Integration Tests
Tests for agents, database, and workflow engine.
"""
import pytest
import json
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from config import Config, BASE_DIR

# Override DB for tests
Config.DATABASE_PATH = BASE_DIR / "database" / "test_devsquad.db"


def test_config_loads():
    """Config should load without errors."""
    assert Config.PORT > 0
    assert Config.MAX_DEBUG_CYCLES > 0


def test_database_init():
    """Database initializes successfully."""
    from database.db import init_db, get_connection
    init_db()
    conn = get_connection()
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()
    table_names = [t["name"] for t in tables]
    assert "projects" in table_names
    assert "agent_tasks" in table_names
    assert "artifacts" in table_names


def test_create_project():
    """Project creation and retrieval."""
    from database.db import init_db
    from database import models
    init_db()

    pid = models.create_project("Test Project", "A test", "python")
    assert pid is not None

    project = models.get_project(pid)
    assert project is not None
    assert project["name"] == "Test Project"
    assert project["status"] == "created"

    # Cleanup
    models.delete_project(pid)


def test_agent_task_lifecycle():
    """Agent task create/complete cycle."""
    from database.db import init_db
    from database import models
    init_db()

    pid = models.create_project("Task Test", "Testing tasks", "python")
    task_id = models.create_agent_task(pid, "requirements_agent",
                                       "requirements_analysis", {"test": True})
    assert task_id > 0

    models.complete_agent_task(task_id, {"result": "done"})
    tasks = models.get_agent_tasks(pid)
    assert any(t["id"] == task_id and t["status"] == "completed" for t in tasks)

    models.delete_project(pid)


def test_artifact_save_retrieve():
    """Artifact save and retrieval."""
    from database.db import init_db
    from database import models
    init_db()

    pid = models.create_project("Artifact Test", "Testing artifacts", "python")
    models.save_artifact(pid, "requirements_agent", "requirements",
                         "requirements.json", '{"test": true}')

    art = models.get_artifact(pid, "requirements.json")
    assert art is not None
    assert art["artifact_name"] == "requirements.json"
    assert '"test"' in art["content"]

    models.delete_project(pid)


def test_checkpoint_lifecycle():
    """Checkpoint create/approve flow."""
    from database.db import init_db
    from database import models
    init_db()

    pid = models.create_project("Checkpoint Test", "Testing checkpoints", "python")
    cp_id = models.create_checkpoint(pid, "requirements_approval")
    assert cp_id > 0

    pending = models.get_pending_checkpoint(pid)
    assert pending is not None
    assert pending["checkpoint_name"] == "requirements_approval"

    models.approve_checkpoint(cp_id, "Looks good")
    pending_after = models.get_pending_checkpoint(pid)
    assert pending_after is None

    models.delete_project(pid)


def test_file_manager_sandbox():
    """File operations stay inside workspace."""
    from tools.file_manager import create_file, read_file, edit_file

    # Create test file
    result = create_file("test_sandbox.py", 'print("hello")')
    assert result["success"]

    # Read it back
    r = read_file("test_sandbox.py")
    assert r["success"]
    assert "hello" in r["content"]

    # Edit it
    r2 = edit_file("test_sandbox.py", 'print("world")')
    assert r2["success"]

    # Cleanup
    import os
    from config import Config
    path = Config.WORKSPACE_DIR / "test_sandbox.py"
    if path.exists():
        path.unlink()


def test_path_escape_blocked():
    """Paths outside workspace are blocked."""
    from tools.file_manager import read_file
    result = read_file("../../etc/passwd")
    assert not result["success"]
    assert "escape" in result["error"].lower() or "denied" in result["error"].lower()


def test_flask_app_health():
    """Flask /api/health endpoint responds."""
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    from app import app
    client = app.test_client()
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.get_json()
    assert data["status"] == "ok"


def test_flask_project_api():
    """Projects CRUD API."""
    from app import app
    client = app.test_client()

    # Create
    r = client.post("/api/projects", json={
        "name": "API Test", "description": "Testing the API", "language": "python"
    })
    assert r.status_code == 201
    data = r.get_json()
    pid = data["project_id"]

    # Get
    r2 = client.get(f"/api/projects/{pid}")
    assert r2.status_code == 200
    assert r2.get_json()["name"] == "API Test"

    # Delete
    r3 = client.delete(f"/api/projects/{pid}")
    assert r3.status_code == 200


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
