"""DevSquad AI — Live E2E test against running server on port 5001."""
import sys, json, time
import urllib.request, urllib.error
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "http://localhost:5001"

def GET(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read())

def POST(path, body=None):
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

def DELETE(path):
    req = urllib.request.Request(BASE + path, method="DELETE")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

ok = 0; fail = 0
def chk(label, fn):
    global ok, fail
    try:
        v = fn()
        print(f"  OK   {label}  ({v})" if v else f"  OK   {label}")
        ok += 1; return v
    except Exception as e:
        print(f"  FAIL {label}: {e}")
        fail += 1; return None

print("=" * 60)

# 1. Health
print("[ 1. Health ]")
chk("GET /api/health",    lambda: GET("/api/health")["status"])
chk("groq_configured",    lambda: GET("/api/health")["groq_configured"])
chk("model",              lambda: GET("/api/health")["model"])

# 2. Project CRUD
print("\n[ 2. Project CRUD ]")
chk("GET /api/projects",  lambda: type(GET("/api/projects")).__name__)
pid = None
def mk():
    global pid
    d = POST("/api/projects", {
        "name": "E2E Task Manager",
        "description": "Task management app: Flask+SQLite, CRUD tasks (title,description,priority,status), REST API, HTML frontend.",
        "language": "python"})
    pid = d["project_id"]
    return pid[:8]
chk("POST /api/projects",         mk)
chk("GET  /api/projects/:id",     lambda: GET(f"/api/projects/{pid}")["workflow_state"])
chk("GET  /api/projects/:id/poll",lambda: GET(f"/api/projects/{pid}/poll")["project"]["status"])

# 3. Start workflow
print("\n[ 3. Start workflow ]")
chk("POST /api/projects/:id/start",
    lambda: POST(f"/api/projects/{pid}/start", {})["success"])

# 4. Poll immediately after start
chk("poll after start - state",
    lambda: GET(f"/api/projects/{pid}/poll")["project"]["workflow_state"])

# 5. Wait for requirements (up to 25s)
print("\n[ 4. Requirements Agent (waiting up to 25s) ]")
state = "init"; cp = None; nlogs = 0
deadline = time.time() + 25
while time.time() < deadline:
    time.sleep(2)
    try:
        d = GET(f"/api/projects/{pid}/poll")
        state = d["project"]["workflow_state"]; cp = d.get("pending_checkpoint")
        nlogs = len(d.get("logs", []))
        sys.stdout.write(f"\r  state={state:<45} logs={nlogs}  ")
        sys.stdout.flush()
        if cp or state in ("failed","escalated"): break
    except Exception as e:
        sys.stdout.write(f"\r  poll error: {e}")
print()
chk("state=awaiting_requirements_approval",
    lambda: "ok" if state == "awaiting_requirements_approval"
            else (_ for _ in ()).throw(Exception(f"got: {state}")))
chk("checkpoint exists",
    lambda: cp["checkpoint_name"] if cp else (_ for _ in ()).throw(Exception("missing")))
chk(f"logs count >= 4 (got {nlogs})",
    lambda: "ok" if nlogs >= 4 else (_ for _ in ()).throw(Exception(f"only {nlogs}")))

# 6. Artifacts from requirements
print("\n[ 5. Requirements Artifacts ]")
chk("SRS.md saved",              lambda: GET(f"/api/projects/{pid}/artifacts/SRS.md")["artifact_name"])
chk("requirements.json saved",   lambda: GET(f"/api/projects/{pid}/artifacts/requirements.json")["artifact_name"])

# 7. Approve requirements
print("\n[ 6. Approve Requirements ]")
chk("POST /api/projects/:id/approve",
    lambda: POST(f"/api/projects/{pid}/approve", {"notes": "auto"})["ok"])

# 8. Wait for design (up to 20s)
print("\n[ 7. Design Agent (waiting up to 20s) ]")
state2 = state; cp2 = None
deadline2 = time.time() + 20
while time.time() < deadline2:
    time.sleep(2)
    try:
        d2 = GET(f"/api/projects/{pid}/poll")
        state2 = d2["project"]["workflow_state"]; cp2 = d2.get("pending_checkpoint")
        sys.stdout.write(f"\r  state={state2:<45}  ")
        sys.stdout.flush()
        if cp2 or state2 in ("development","failed"): break
    except: pass
print()
chk("design checkpoint or development reached",
    lambda: "ok" if (cp2 and "design" in cp2.get("checkpoint_name","")) or "design" in state2
            else (_ for _ in ()).throw(Exception(f"got state={state2}")))
chk("design.json saved",        lambda: GET(f"/api/projects/{pid}/artifacts/design.json")["artifact_name"])

# 9. Other endpoints
print("\n[ 8. Other Endpoints ]")
chk("GET /api/projects/:id/logs",       lambda: type(GET(f"/api/projects/{pid}/logs")).__name__)
chk("GET /api/projects/:id/tasks",      lambda: type(GET(f"/api/projects/{pid}/tasks")).__name__)
chk("GET /api/projects/:id/checkpoints",lambda: type(GET(f"/api/projects/{pid}/checkpoints")).__name__)
chk("GET /api/projects/:id/debug",      lambda: type(GET(f"/api/projects/{pid}/debug")).__name__)
chk("GET /api/projects/:id/files",      lambda: type(GET(f"/api/projects/{pid}/files")).__name__)
chk("GET /api/projects/:id/summary",    lambda: GET(f"/api/projects/{pid}/summary")["status"])

# 10. Reject + verify
print("\n[ 9. Reject design & verify state ]")
if cp2 and "design" in cp2.get("checkpoint_name",""):
    chk("POST /api/projects/:id/reject",
        lambda: POST(f"/api/projects/{pid}/reject", {"notes":"test"})["ok"])

# Cleanup
print("\n[ 10. Cleanup ]")
chk("DELETE /api/projects/:id", lambda: DELETE(f"/api/projects/{pid}")["ok"])
try:
    GET(f"/api/projects/{pid}")
    chk("project gone", lambda: (_ for _ in ()).throw(Exception("still exists")))
except urllib.error.HTTPError as e:
    chk("project 404 after delete", lambda: "ok" if e.code == 404 else (_ for _ in ()).throw(Exception(f"got {e.code}")))

# Summary
print(f"\n{'='*60}")
total = ok + fail
print(f"Results: {ok}/{total} passed {'✓' if fail == 0 else '✗'}")
if fail == 0:
    print("\n✅ ALL TESTS PASSED")
    print("   Open http://localhost:5001 and start building!")
else:
    print(f"\n❌ {fail} test(s) failed")
    sys.exit(1)
