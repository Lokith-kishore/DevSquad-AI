"""
DevSquad AI — Full verification script.
Runs all core checks without pytest (avoids PowerShell output buffering).
"""
import sys, os, traceback
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(__file__))

from config import Config, BASE_DIR
Config.DATABASE_PATH = BASE_DIR / "database" / "verify.db"

passed = 0
failed = 0

def check(name, fn):
    global passed, failed
    try:
        fn()
        print(f"  ✓ {name}")
        passed += 1
    except Exception as e:
        print(f"  ✗ {name}: {e}")
        traceback.print_exc()
        failed += 1

# ── Database tests ─────────────────────────────────────────
print("\n=== DATABASE ===")
from database.db import init_db, get_connection
from database import models
init_db()

def test_tables():
    conn = get_connection()
    tables = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    for t in ("projects","agent_tasks","agent_logs","artifacts",
              "test_results","debug_history","workflow_checkpoints"):
        assert t in tables, f"Missing table: {t}"

def test_project_lifecycle():
    pid = models.create_project("Verify Test", "desc", "python")
    p = models.get_project(pid)
    assert p["status"] == "created" and p["workflow_state"] == "init"
    models.update_project_status(pid, "running", "requirements")
    p2 = models.get_project(pid)
    assert p2["workflow_state"] == "requirements"
    models.increment_debug_cycle(pid)
    assert models.get_project(pid)["debug_cycles"] == 1
    models.delete_project(pid)
    assert models.get_project(pid) is None

def test_agent_tasks():
    pid = models.create_project("Task Test", "d", "python")
    tid = models.create_agent_task(pid, "requirements_agent", "analysis", {"k":"v"})
    models.complete_agent_task(tid, {"result":"done"})
    t = models.get_latest_agent_task(pid, "requirements_agent")
    assert t["status"] == "completed" and t["output_data"]["result"] == "done"
    models.fail_agent_task(tid, "err")
    models.delete_project(pid)

def test_artifacts():
    pid = models.create_project("Art Test", "d", "python")
    models.save_artifact(pid, "agent", "code_py", "app.py", "print(1)")
    models.save_artifact(pid, "agent", "code_py", "app.py", "print(2)")  # upsert
    art = models.get_artifact(pid, "app.py")
    assert "2" in art["content"]
    models.delete_project(pid)

def test_checkpoints():
    pid = models.create_project("CP Test", "d", "python")
    cid = models.create_checkpoint(pid, "requirements_approval")
    assert models.get_pending_checkpoint(pid) is not None
    models.approve_checkpoint(cid)
    assert models.get_pending_checkpoint(pid) is None
    models.delete_project(pid)

def test_test_results():
    pid = models.create_project("TR Test", "d", "python")
    models.save_test_result(pid, 1, 10, 7, 3, 0, "output")
    r = models.get_latest_test_result(pid)
    assert r["total"] == 10 and r["passed"] == 7 and r["failed"] == 3
    models.delete_project(pid)

def test_debug_history():
    pid = models.create_project("DH Test", "d", "python")
    models.save_debug_entry(pid, 1, "NullPtr", "Fixed", True)
    h = models.get_debug_history(pid)
    assert h[0]["cycle"] == 1 and h[0]["success"] == 1
    models.delete_project(pid)

check("Tables created", test_tables)
check("Project lifecycle", test_project_lifecycle)
check("Agent tasks", test_agent_tasks)
check("Artifacts (upsert)", test_artifacts)
check("Checkpoints", test_checkpoints)
check("Test results", test_test_results)
check("Debug history", test_debug_history)

# ── Tools tests ────────────────────────────────────────────
print("\n=== TOOLS ===")
from tools.file_manager import create_file, read_file, edit_file, list_files, export_project_zip
from tools.code_executor import run_python, install_dependencies

def test_create_read():
    r = create_file("_v/hello.py", 'print("hello")')
    assert r["success"]
    r2 = read_file("_v/hello.py")
    assert r2["success"] and "hello" in r2["content"]

def test_edit():
    create_file("_v/edit.py", "x=1")
    edit_file("_v/edit.py", "x=99")
    assert "99" in read_file("_v/edit.py")["content"]

def test_path_traversal():
    r = read_file("../../etc/passwd")
    assert not r["success"] and ("escape" in r["error"].lower() or "denied" in r["error"].lower())

def test_nonexistent():
    r = read_file("_v/ghost.py")
    assert not r["success"]

def test_zip_excludes_secrets():
    import zipfile, io
    create_file("_vziptest/app.py", "print(1)")
    create_file("_vziptest/.env", "SECRET=hidden")
    b = export_project_zip("_vziptest")
    assert b
    with zipfile.ZipFile(io.BytesIO(b)) as zf:
        names = zf.namelist()
    assert "app.py" in names
    assert ".env" not in names

def test_injection_blocked():
    r = install_dependencies("flask; rm -rf /")
    assert not r["success"] and "Invalid" in r["error"]

def test_run_py_outside_blocked():
    r = run_python("_v", "../../app.py")
    assert not r["success"]

check("Create + read file", test_create_read)
check("Edit file", test_edit)
check("Path traversal blocked", test_path_traversal)
check("Nonexistent file", test_nonexistent)
check("ZIP excludes .env secrets", test_zip_excludes_secrets)
check("Shell injection blocked", test_injection_blocked)
check("Run outside workspace blocked", test_run_py_outside_blocked)

# ── Workflow Engine tests ──────────────────────────────────
print("\n=== WORKFLOW ENGINE ===")
from orchestrator.workflow_engine import WorkflowEngine, WorkflowState
from agents.base_agent import AgentResponse

def test_states():
    assert WorkflowState.REQUIREMENTS == "requirements"
    assert WorkflowState.DESIGN == "design"
    assert WorkflowState.DEVELOPMENT == "development"
    assert WorkflowState.TESTING == "testing"
    assert WorkflowState.DEBUGGING == "debugging"
    assert WorkflowState.DOCUMENTATION == "documentation"
    assert WorkflowState.COMPLETED == "completed"
    assert WorkflowState.FAILED == "failed"
    assert WorkflowState.ESCALATED == "escalated"

def test_engine_cancel():
    events = []
    eng = WorkflowEngine(lambda e: events.append(e))
    eng.cancel("fake-id")  # should not raise

def test_agent_response_success():
    r = AgentResponse("req_agent", 1, "completed",
                      artifacts={"k": "v"}, next_action="next")
    assert r.success is True
    d = r.to_dict()
    assert d["agent_name"] == "req_agent"
    assert d["artifacts"]["k"] == "v"

def test_agent_response_failure():
    r = AgentResponse("debug_agent", 2, "failed", error="timeout")
    assert r.success is False
    assert r.error == "timeout"

def test_agent_response_needs_approval():
    r = AgentResponse("debug_agent", 3, "needs_approval",
                      next_action="escalate_to_user")
    assert r.success is False
    assert r.next_action == "escalate_to_user"

check("WorkflowState constants", test_states)
check("Engine cancel no-raise", test_engine_cancel)
check("AgentResponse success", test_agent_response_success)
check("AgentResponse failure", test_agent_response_failure)
check("AgentResponse needs_approval", test_agent_response_needs_approval)

# ── Flask API tests ────────────────────────────────────────
print("\n=== FLASK API ===")
from app import app as flask_app
flask_app.config["TESTING"] = True
client = flask_app.test_client()

def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    d = r.get_json()
    assert d["status"] == "ok"
    assert "groq_configured" in d

def test_index():
    r = client.get("/")
    assert r.status_code == 200
    assert b"DevSquad" in r.data

def test_list_projects():
    r = client.get("/api/projects")
    assert r.status_code == 200
    assert isinstance(r.get_json(), list)

def test_missing_name():
    r = client.post("/api/projects",
        json={"name": "", "description": "d"},
        content_type="application/json")
    assert r.status_code == 400

def test_missing_desc():
    r = client.post("/api/projects",
        json={"name": "X", "description": ""},
        content_type="application/json")
    assert r.status_code == 400

def test_404_project():
    r = client.get("/api/projects/no-such-id")
    assert r.status_code == 404

def test_project_api_lifecycle():
    pid = models.create_project("Flask API Test", "d", "python")
    r = client.get(f"/api/projects/{pid}")
    assert r.status_code == 200 and r.get_json()["name"] == "Flask API Test"
    r2 = client.get(f"/api/projects/{pid}/artifacts")
    assert r2.status_code == 200
    r3 = client.get(f"/api/projects/{pid}/summary")
    assert r3.status_code == 200 and "workflow_state" in r3.get_json()
    r4 = client.post(f"/api/projects/{pid}/approve",
        json={}, content_type="application/json")
    assert r4.status_code == 404  # no checkpoint
    models.update_project_status(pid, "running", "requirements")
    r5 = client.post(f"/api/projects/{pid}/start",
        content_type="application/json")
    assert r5.status_code == 409  # already running
    r6 = client.post(f"/api/projects/{pid}/run_phase",
        json={"phase": "bogus"}, content_type="application/json")
    assert r6.status_code == 400
    client.delete(f"/api/projects/{pid}")
    assert client.get(f"/api/projects/{pid}").status_code == 404

check("Health endpoint", test_health)
check("Index page", test_index)
check("List projects", test_list_projects)
check("Missing name → 400", test_missing_name)
check("Missing description → 400", test_missing_desc)
check("Unknown project → 404", test_404_project)
check("Full project API lifecycle", test_project_api_lifecycle)

# ── Summary ────────────────────────────────────────────────
print(f"\n{'='*50}")
total = passed + failed
print(f"Results: {passed}/{total} passed", "✓" if failed == 0 else "✗")
if failed:
    print(f"FAILED: {failed} test(s)")
    sys.exit(1)
else:
    print("ALL TESTS PASSED")

# Cleanup test files
import shutil
for d in ["_v", "_vziptest"]:
    p = Config.WORKSPACE_DIR / d
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)
# Remove test DBs (best-effort — Windows may keep lock)
from database.db import close_connection
close_connection()
for name in ("verify.db",):
    db = BASE_DIR / "database" / name
    try:
        if db.exists():
            db.unlink()
    except PermissionError:
        pass  # still in use by SQLite WAL — harmless
