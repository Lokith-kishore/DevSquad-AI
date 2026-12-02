# DevSquad AI 🤖

> **Multi-Agent Software Development Ecosystem**  
> Automates the full Software Development Life Cycle (SDLC) using 7 specialized AI agents coordinated by a central orchestrator, complete with live dashboard monitoring, test re-run & auto-fix controls, and an interactive Project Assistant chatbot.

---

## Overview

DevSquad AI takes a natural-language project description and autonomously:

1. Plans execution phases via the Project Manager agent
2. Analyzes requirements → generates an SRS document & user stories
3. Designs architecture → produces Mermaid diagrams, DB schema & API specs
4. Generates complete application source code (Flask 3.0+ / SQLite)
5. Generates and runs automated tests (`pytest`)
6. Debugs failures in a feedback loop (up to `MAX_DEBUG_CYCLES`, escalating cleanly if unresolved)
7. Writes full project documentation (`README.md`, `API.md`, `ARCHITECTURE.md`, `INSTALLATION.md`)
8. Packages source code, tests, and docs into a downloadable ZIP (secrets excluded)

You can also **re-run tests**, **auto-fix errors**, **delete unwanted projects**, and use the built-in **Project Assistant Chatbot** to inspect errors, modify code, and run/smoke-test your project directly from the dashboard.

---

## Architecture

```
USER INPUT
    │
    ▼
PROJECT MANAGER (Orchestrator)
    │
    ├─► REQUIREMENTS AGENT ──► SRS.md + requirements.json
    │         │
    │    [User Approval]
    │
    ├─► DESIGN AGENT ──► design.json + Mermaid diagrams
    │         │
    │    [User Approval]
    │
    ├─► DEVELOPER AGENT ──► Complete source code
    │
    ├─► TESTING AGENT ──► test_cases.json + test_report.html
    │         │
    │    Tests Passed? ──NO──► DEBUGGING AGENT (max 3 cycles)
    │         │                      │
    │         │               ◄──────┘ (re-run tests; escalate if unresolved)
    │         ▼
    └─► DOCUMENTATION AGENT ──► README, API docs, final report
              │
              ▼
       COMPLETED / ESCALATED (ZIP export + Assistant Chat + Test Re-run)
```

---

## Agents

| Agent | Responsibility | Output |
|-------|---------------|--------|
| **Project Manager** | Orchestrates workflow, execution plan, approval gates | `execution_plan.json` |
| **Requirements Agent** | Extracts FRs, NFRs, user stories | `requirements.json`, `SRS.md` |
| **Design Agent** | Architecture, DB schema, APIs, Mermaid diagrams | `design.json`, `design.md` |
| **Developer Agent** | Dependency-ordered code generation | Application source code |
| **Testing Agent** | `pytest` test generation and execution | `tests/test_app.py`, `test_report.html` |
| **Debugging Agent** | Root cause analysis, automated code/test repair | `debugging_report_cycle_*.json`, fixed code |
| **Documentation Agent** | README, API docs, installation & architecture guides | Full documentation suite |
| **Project Assistant** | Interactive chat & command runner for edits, checks, tests & app runs | Chat replies, file edits, test/run outputs |

---

## Technology Stack

- **Backend:** Python 3.11+, Flask 3.0.3, Flask-CORS
- **AI:** Groq API (`groq>=1.0.0`, default `qwen/qwen3.8-27b` or `openai/gpt-oss-20b`)
- **Database:** SQLite with WAL mode (`projects`, `agent_tasks`, `agent_logs`, `artifacts`, `test_results`, `debug_history`, `workflow_checkpoints`, `chat_messages`)
- **Frontend:** HTML/CSS/JavaScript, Monaco Editor, Mermaid.js, Marked.js
- **Testing:** `pytest`
- **Code Execution:** Sandboxed subprocess (or Docker isolation if `USE_DOCKER=true`)

---

## Quick Start

### 1. Prerequisites

- Python 3.11+
- Groq API key (get a free key at [console.groq.com](https://console.groq.com/))
- (Optional) Docker for isolated container execution

### 2. Setup

```bash
# Enter project directory
cd "DevSquad-AI"

# Install dependencies
pip install -r requirements.txt

# Configure environment
copy .env.example .env
# Edit .env and set GROQ_API_KEY=your_groq_api_key_here
```

### 3. Run

```bash
python app.py
```

Open **http://localhost:5001** in your browser.

### 4. Run Automated Tests

```bash
# Unit & API tests (no live Groq key required)
python -m pytest tests/ -v

# Standalone verification script
python verify_tests.py

# Live end-to-end test against running server on port 5001 (requires GROQ_API_KEY)
python e2e_test.py
```

---

## Configuration (`.env`)

```env
# Required
GROQ_API_KEY=your_groq_api_key_here

# Optional
GROQ_MODEL=qwen/qwen3.8-27b       # or openai/gpt-oss-20b / openai/gpt-oss-120b
FLASK_PORT=5001
FLASK_DEBUG=false
MAX_DEBUG_CYCLES=3                  # max auto-repair loops
EXECUTION_TIMEOUT=60                # seconds
WORKSPACE_DIR=workspace
DATABASE_PATH=database/devsquad.db
USE_DOCKER=false                    # set true for Docker isolation
```

---

## Dashboard Sections & Project Assistant

| Section | Description |
|---------|-------------|
| **Projects** | Create projects, view status, start SDLC, export ZIP, or **Delete** unwanted projects |
| **Agents** | Live status of all 7 agents, workflow progress bar, and activity log |
| **Requirements** | Rendered SRS document, requirements summary, approve/reject gate |
| **Design** | Architecture / ER / Sequence Mermaid diagrams, API endpoints, approve/reject gate |
| **Development** | File explorer + Monaco code editor for generated source files |
| **Testing** | Pass/fail metrics, raw output, HTML report, **Re-run Tests**, **Regenerate & Run**, and **Auto-Fix & Retest** |
| **Debugging** | Per-cycle root cause analysis and applied fix history |
| **Documentation** | README, API docs, architecture summary, installation guide, ZIP export |
| **💬 Assistant** | Slide-over chatbot drawer for commands and natural-language project changes |

### Project Assistant Commands

| Command | Action |
|---------|--------|
| `/errors` | Scan Python files for syntax errors and summarize latest test & log errors |
| `/retest` | Re-run the existing `pytest` suite immediately (no LLM tokens used) |
| `/regenerate-tests` | Regenerate `tests/test_app.py` from current source files and run `pytest` |
| `/fix` | Run the Debugging Agent to fix current failures and re-run tests |
| `/run` or `/run <file.py>` | Run the script or perform a non-blocking Flask `test_client()` smoke check |
| `/files` | List all files in the project workspace |
| `/read <path>` | View a workspace file in chat |
| `/help` | Show available commands |
| *Natural language* | Ask for code changes (e.g. *"Add a `/stats` endpoint and re-test"*) — edits files and re-runs tests automatically |

---

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/health` | Server & Groq configuration check |
| `GET` | `/api/projects` | List all projects |
| `POST` | `/api/projects` | Create project |
| `GET` | `/api/projects/:id` | Get project details |
| `DELETE` | `/api/projects/:id` | Delete project (DB records + workspace files) |
| `POST` | `/api/projects/:id/start` | Start SDLC workflow |
| `POST` | `/api/projects/:id/approve` | Approve pending checkpoint |
| `POST` | `/api/projects/:id/reject` | Reject pending checkpoint |
| `POST` | `/api/projects/:id/cancel` | Cancel running workflow |
| `GET` | `/api/projects/:id/poll` | Combined live state snapshot |
| `GET` | `/api/projects/:id/events` | SSE live event stream |
| `GET` | `/api/projects/:id/artifacts` | List all artifacts |
| `GET` | `/api/projects/:id/artifacts/:name` | Get specific artifact |
| `GET` | `/api/projects/:id/logs` | Agent activity logs |
| `GET` | `/api/projects/:id/tasks` | Agent task history |
| `GET` | `/api/projects/:id/tests` | All test run results |
| `GET` | `/api/projects/:id/tests/latest` | Latest test result |
| `GET` | `/api/projects/:id/tests/report` | HTML test report |
| `POST` | `/api/projects/:id/tests/rerun` | Re-run (or regenerate & run) tests |
| `POST` | `/api/projects/:id/tests/autofix` | Run Debugging Agent and re-run tests |
| `GET` | `/api/projects/:id/errors` | Syntax check + latest test & log errors |
| `POST` | `/api/projects/:id/run` | Run script or Flask smoke test |
| `GET` | `/api/projects/:id/chat` | Get project assistant chat history |
| `POST` | `/api/projects/:id/chat` | Send command or natural-language request |
| `DELETE` | `/api/projects/:id/chat` | Clear project chat history |
| `GET` | `/api/projects/:id/debug` | Debugging history |
| `GET` | `/api/projects/:id/checkpoints` | Approval checkpoint history |
| `GET` | `/api/projects/:id/files` | List project workspace files |
| `GET` | `/api/projects/:id/files/read` | Read a project file (`?path=...`) |
| `POST` | `/api/projects/:id/files/save` | Save edits to a project file |
| `GET` | `/api/projects/:id/export` | Download project ZIP (excludes secrets) |
| `GET` | `/api/projects/:id/summary` | Execution progress summary |
| `GET` | `/api/projects/:id/plan` | Execution plan JSON |

---

## Security

- Generated code runs in an isolated subprocess without host API keys (`GROQ_API_KEY` etc. stripped)
- Optional Docker execution (`USE_DOCKER=true`) with `--network=none`, memory/CPU caps, and read-only mount
- All file operations sandboxed strictly inside `workspace/<project_id>/` using `Path.is_relative_to()`
- Path traversal (`../`) blocked across file read/write, execution, and deletion
- `.env` and secret files excluded from ZIP exports and `.gitignore`
- User approval required at Requirements and Design checkpoints

---

## Project Structure

```
DevSquad-AI/
├── app.py                      # Flask application entry point & REST/SSE API
├── config.py                   # Configuration management
├── requirements.txt            # Python dependencies
├── .env.example                # Environment template
├── Dockerfile                  # Container build definition
├── docker-compose.yml          # Docker Compose configuration
├── verify_tests.py             # Standalone verification script
├── e2e_test.py                 # Live end-to-end server test
│
├── agents/                     # Specialized AI agents & assistant
│   ├── base_agent.py           # Abstract base class & AgentResponse
│   ├── llm_client.py           # Groq API client (GeminiClient alias)
│   ├── project_manager.py      # Orchestrator & execution planning
│   ├── requirements_agent.py   # Requirements analysis & SRS
│   ├── design_agent.py         # Architecture, schema & Mermaid diagrams
│   ├── developer_agent.py      # Dependency-ordered code generation
│   ├── testing_agent.py        # Test generation & pytest execution
│   ├── debugging_agent.py      # Root-cause analysis & automated repair
│   ├── documentation_agent.py  # Docs generation
│   └── chat_assistant.py       # Interactive chatbot, test re-run & smoke runner
│
├── orchestrator/               # Workflow engine
│   └── workflow_engine.py      # State-managed SDLC orchestration
│
├── database/                   # Shared memory (SQLite)
│   ├── db.py                   # Thread-safe connection + schema
│   └── models.py               # CRUD helpers
│
├── tools/                      # Sandboxed workspace & execution tools
│   ├── file_manager.py         # Sandboxed file CRUD, ZIP export & delete
│   ├── code_executor.py        # Subprocess / Docker script runner
│   └── docker_runner.py        # Isolated Docker runner + pytest fallback
│
├── templates/
│   └── index.html              # Dashboard SPA + Project Assistant drawer
│
├── static/
│   ├── css/dashboard.css       # Dark developer theme
│   ├── js/app.js               # Dashboard frontend application
│   └── js/plan.js              # Legacy plan/summary helpers
│
├── workspace/                  # Generated project files (git-ignored)
└── tests/                      # Automated test suite
    ├── test_agents.py
    ├── test_api.py
    ├── test_database.py
    ├── test_tools.py
    └── test_workflow.py
```

---

## Example Projects to Test

**Test 1 — Student Management System:**
> Build a student management system with login, registration, and student records.

**Test 2 — E-Commerce:**
> Build an e-commerce application with product listing and shopping cart.

**Test 3 — Task Manager:**
> Build a task management application with CRUD operations.

**Test 4 — Debug Demo:**
> Build a Flask application with an intentional syntax error. Verify debug agent fixes it.

---

## License

MIT © DevSquad AI
