"""
DevSquad AI — Database layer tests.
"""
import pytest
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from config import Config, BASE_DIR
Config.DATABASE_PATH = BASE_DIR / "database" / "test_db.db"

from database.db import init_db, get_connection
from database import models


@pytest.fixture(autouse=True)
def setup_db():
    init_db()
    yield
    # Cleanup test projects
    conn = get_connection()
    conn.execute("DELETE FROM projects WHERE name LIKE 'DBTest%'")
    conn.commit()


def test_project_crud():
    pid = models.create_project("DBTest CRUD", "desc", "python")
    p = models.get_project(pid)
    assert p["name"] == "DBTest CRUD"
    assert p["status"] == "created"
    assert p["workflow_state"] == "init"

    models.update_project_status(pid, "running", "requirements")
    p2 = models.get_project(pid)
    assert p2["status"] == "running"
    assert p2["workflow_state"] == "requirements"

    models.delete_project(pid)
    assert models.get_project(pid) is None


def test_project_list():
    pid1 = models.create_project("DBTest List1", "d", "python")
    pid2 = models.create_project("DBTest List2", "d", "python")
    projects = models.list_projects()
    ids = [p["id"] for p in projects]
    assert pid1 in ids
    assert pid2 in ids
    models.delete_project(pid1)
    models.delete_project(pid2)


def test_debug_cycle_increment():
    pid = models.create_project("DBTest Debug", "d", "python")
    p = models.get_project(pid)
    assert p["debug_cycles"] == 0
    models.increment_debug_cycle(pid)
    models.increment_debug_cycle(pid)
    p2 = models.get_project(pid)
    assert p2["debug_cycles"] == 2
    models.delete_project(pid)


def test_agent_task_full_lifecycle():
    pid = models.create_project("DBTest Task", "d", "python")
    tid = models.create_agent_task(pid, "requirements_agent",
                                   "requirements_analysis",
                                   {"key": "value"})
    tasks = models.get_agent_tasks(pid)
    assert any(t["id"] == tid for t in tasks)

    task = next(t for t in tasks if t["id"] == tid)
    assert task["status"] == "running"
    assert task["input_data"] == {"key": "value"}

    models.complete_agent_task(tid, {"result": "ok"})
    latest = models.get_latest_agent_task(pid, "requirements_agent")
    assert latest["status"] == "completed"
    assert latest["output_data"]["result"] == "ok"

    models.delete_project(pid)


def test_agent_task_failure():
    pid = models.create_project("DBTest Fail", "d", "python")
    tid = models.create_agent_task(pid, "design_agent", "software_design")
    models.fail_agent_task(tid, "Gemini timeout")
    tasks = models.get_agent_tasks(pid)
    task = next(t for t in tasks if t["id"] == tid)
    assert task["status"] == "failed"
    assert "Gemini" in task["error_message"]
    models.delete_project(pid)


def test_artifact_upsert():
    pid = models.create_project("DBTest Artifact", "d", "python")
    models.save_artifact(pid, "requirements_agent", "requirements",
                         "requirements.json", '{"v":1}')
    models.save_artifact(pid, "requirements_agent", "requirements",
                         "requirements.json", '{"v":2}')  # upsert
    art = models.get_artifact(pid, "requirements.json")
    assert '"v": 2' in art["content"] or '"v":2' in art["content"]
    models.delete_project(pid)


def test_artifacts_by_type():
    pid = models.create_project("DBTest ArtType", "d", "python")
    models.save_artifact(pid, "developer_agent", "code_py", "app.py", "print(1)")
    models.save_artifact(pid, "developer_agent", "code_py", "models.py", "class X: pass")
    arts = models.get_artifacts_by_type(pid, "code_py")
    assert len(arts) == 2
    models.delete_project(pid)


def test_test_results():
    pid = models.create_project("DBTest TestResult", "d", "python")
    rid = models.save_test_result(pid, 1, 10, 8, 2, 0, "output text")
    result = models.get_latest_test_result(pid)
    assert result["total"] == 10
    assert result["passed"] == 8
    assert result["failed"] == 2
    models.delete_project(pid)


def test_debug_history():
    pid = models.create_project("DBTest DebugHist", "d", "python")
    models.save_debug_entry(pid, 1, "NullPointerException", "Fixed null check", True)
    history = models.get_debug_history(pid)
    assert len(history) == 1
    assert history[0]["cycle"] == 1
    assert history[0]["success"] == 1
    models.delete_project(pid)


def test_checkpoint_flow():
    pid = models.create_project("DBTest Checkpoint", "d", "python")

    cp_id = models.create_checkpoint(pid, "requirements_approval")
    pending = models.get_pending_checkpoint(pid)
    assert pending is not None
    assert pending["checkpoint_name"] == "requirements_approval"
    assert pending["status"] == "pending"

    models.approve_checkpoint(cp_id, "Looks great")
    pending2 = models.get_pending_checkpoint(pid)
    assert pending2 is None  # no more pending

    cps = models.get_checkpoints(pid)
    assert any(c["status"] == "approved" for c in cps)

    models.delete_project(pid)


def test_agent_logs():
    pid = models.create_project("DBTest Logs", "d", "python")
    models.add_agent_log(pid, "requirements_agent", "Starting analysis", "info")
    models.add_agent_log(pid, "design_agent", "Design complete", "info")
    models.add_agent_log(pid, "testing_agent", "Test failed", "error")

    all_logs = models.get_agent_logs(pid)
    assert len(all_logs) == 3

    req_logs = models.get_agent_logs(pid, "requirements_agent")
    assert len(req_logs) == 1
    assert req_logs[0]["message"] == "Starting analysis"

    models.delete_project(pid)
