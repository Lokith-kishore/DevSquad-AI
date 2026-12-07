/**
 * DevSquad AI — Dashboard
 *
 * Architecture:
 * - All button handlers are assigned here in DOMContentLoaded (not inline onclick).
 * - Polling (/api/projects/:id/poll every 2.5s) is the ONLY source of truth for state.
 * - SSE is used as a push trigger only — it calls pollOnce() when any event arrives.
 * - No global mutable state besides the DS object.
 */

"use strict";

/* ── Shared state ─────────────────────────────────────────── */
const DS = {
  pid:             null,   // active project ID
  pollTimer:       null,
  seenLogs:        new Set(),
  es:              null,   // EventSource
  editor:          null,   // Monaco editor instance
  editorReady:     false,
  lastTestId:      null,
  lastStatus:      null,
  cachedSrs:       null,
  cachedReq:       null,
  cachedDesign:    null,
  renderedMermaid: {},
};

/* ── Boot ─────────────────────────────────────────────────── */
document.addEventListener("DOMContentLoaded", function () {
  bindNav();
  bindButtons();
  checkHealth();
  refreshProjectList();
  renderAgentCards();
  initMonaco();
  initMermaid();
});

/* ── Navigation ───────────────────────────────────────────── */
function bindNav() {
  document.getElementById("menuBtn").addEventListener("click", function () {
    var sb = document.getElementById("sidebar");
    sb.style.width = (sb.style.width === "60px") ? "" : "60px";
  });

  document.querySelectorAll(".nav-item[data-sec]").forEach(function (a) {
    a.addEventListener("click", function (e) {
      e.preventDefault();
      showSection(this.dataset.sec);
    });
  });

  /* Tab bars */
  document.querySelectorAll(".tab-bar").forEach(function (bar) {
    bar.addEventListener("click", function (e) {
      var btn = e.target.closest(".tab");
      if (!btn || !btn.dataset.target) return;
      bar.querySelectorAll(".tab").forEach(function (t) { t.classList.remove("active"); });
      btn.classList.add("active");
      var card = bar.nextElementSibling;
      if (!card) return;
      card.querySelectorAll(".tab-content").forEach(function (p) { p.classList.remove("active"); });
      var panel = document.getElementById(btn.dataset.target);
      if (panel) {
        panel.classList.add("active");
        if (bar.id === "designTabs") rerenderVisibleMermaid(panel);
      }
    });
  });

  document.getElementById("closeWfBtn").addEventListener("click", function () {
    document.getElementById("wfPanel").style.display = "none";
  });
}

function showSection(sec) {
  document.querySelectorAll(".nav-item[data-sec]").forEach(function (a) {
    a.classList.toggle("active", a.dataset.sec === sec);
  });
  document.querySelectorAll(".section").forEach(function (s) {
    s.classList.remove("active");
  });
  var target = document.getElementById("sec-" + sec);
  if (target) target.classList.add("active");
  document.getElementById("pageTitle").textContent =
    sec.charAt(0).toUpperCase() + sec.slice(1);

  if (DS.pid) {
    if (sec === "requirements")  loadRequirements();
    if (sec === "design")        loadDesign();
    if (sec === "development")   loadFileTree();
    if (sec === "testing")       loadTestData();
    if (sec === "debugging")     loadDebug();
    if (sec === "documentation") loadDocs();
  }
}

/* ── Button wiring ────────────────────────────────────────── */
function bindButtons() {
  /* New project */
  document.getElementById("newBtn").addEventListener("click", showCreateForm);
  document.getElementById("cancelBtn").addEventListener("click", hideCreateForm);
  document.getElementById("createBtn").addEventListener("click", doCreate);

  /* Delete active project */
  var delActive = document.getElementById("deleteActiveBtn");
  if (delActive) {
    delActive.addEventListener("click", function () {
      if (!DS.pid) return;
      var name = document.getElementById("currentProjectName").textContent || "this project";
      deleteProject(DS.pid, name);
    });
  }

  /* Testing actions */
  var rerunBtn = document.getElementById("rerunTestsBtn");
  if (rerunBtn) rerunBtn.addEventListener("click", function () { rerunTests(false); });
  var regenBtn = document.getElementById("regenTestsBtn");
  if (regenBtn) regenBtn.addEventListener("click", function () { rerunTests(true); });
  var fixBtn = document.getElementById("autoFixBtn");
  if (fixBtn) fixBtn.addEventListener("click", function () { autoFixAndRetest(); });

  /* Project Assistant Chat */
  var chatToggle = document.getElementById("chatToggleBtn");
  if (chatToggle) chatToggle.addEventListener("click", function () { toggleChatDrawer(); });
  var closeChat = document.getElementById("closeChatBtn");
  if (closeChat) closeChat.addEventListener("click", function () { toggleChatDrawer(false); });
  var clearChat = document.getElementById("clearChatBtn");
  if (clearChat) clearChat.addEventListener("click", function () { clearChatHistory(); });
  var sendChat = document.getElementById("chatSendBtn");
  if (sendChat) sendChat.addEventListener("click", function () { sendChatMessage(); });
  var chatInput = document.getElementById("chatInput");
  if (chatInput) {
    chatInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendChatMessage();
      }
    });
  }
  var chips = document.getElementById("chatChips");
  if (chips) {
    chips.addEventListener("click", function (e) {
      var chip = e.target.closest(".chat-chip");
      if (!chip || !chip.dataset.cmd) return;
      sendChatMessage(chip.dataset.cmd);
    });
  }

  /* Approvals */
  document.getElementById("approveReqBtn").addEventListener("click", function () { doApprove(); });
  document.getElementById("rejectReqBtn").addEventListener("click",  function () { doReject();  });
  document.getElementById("approveDesignBtn").addEventListener("click", function () { doApprove(); });
  document.getElementById("rejectDesignBtn").addEventListener("click",  function () { doReject();  });

  /* Export */
  document.getElementById("exportBtn").addEventListener("click", function () {
    if (DS.pid) window.open("/api/projects/" + DS.pid + "/export", "_blank");
    else toast("No project selected.", "error");
  });

  /* Enter key on inputs */
  document.getElementById("inpName").addEventListener("keydown", function (e) {
    if (e.key === "Enter") document.getElementById("inpDesc").focus();
  });
}

/* ── Create form ──────────────────────────────────────────── */
function showCreateForm() {
  document.getElementById("createCard").style.display = "block";
  document.getElementById("createError").style.display = "none";
  document.getElementById("inpName").focus();
}
function hideCreateForm() {
  document.getElementById("createCard").style.display = "none";
  document.getElementById("inpName").value  = "";
  document.getElementById("inpDesc").value  = "";
  document.getElementById("createError").style.display = "none";
}
function showCreateError(msg) {
  var el = document.getElementById("createError");
  el.textContent = msg;
  el.style.display = "block";
}

/* ── Create project + start workflow ──────────────────────── */
function doCreate() {
  var name = document.getElementById("inpName").value.trim();
  var desc = document.getElementById("inpDesc").value.trim();
  var lang = document.getElementById("inpLang").value;

  if (!name) { showCreateError("Enter a project name."); return; }
  if (!desc) { showCreateError("Enter a project description."); return; }

  var btn = document.getElementById("createBtn");
  btn.disabled = true;
  btn.textContent = "⏳ Creating…";

  apiPost("/api/projects", { name: name, description: desc, language: lang })
    .then(function (d) {
      hideCreateForm();
      toast("\"" + name + "\" created — starting workflow…", "success");
      return d.project_id;
    })
    .then(function (pid) {
      return openProject(pid).then(function () {
        return apiPost("/api/projects/" + pid + "/start", {});
      });
    })
    .then(function () {
      toast("🚀 Workflow started! Agents are running…", "success");
      setWfStep("requirements", "running");
      refreshProjectList();
    })
    .catch(function (err) {
      showCreateError(err.message || "Failed.");
    })
    .finally(function () {
      btn.disabled = false;
      btn.textContent = "🤖 Start SDLC Workflow";
    });
}

/* ── Reset views when switching/deleting projects ─────────── */
function resetProjectViews() {
  DS.seenLogs        = new Set();
  DS.lastTestId      = null;
  DS.lastStatus      = null;
  DS.cachedSrs       = null;
  DS.cachedReq       = null;
  DS.cachedDesign    = null;
  DS.renderedMermaid = {};

  hideApprovalBanners();
  ["requirements", "design", "development", "testing", "documentation"].forEach(function (s) {
    setWfStep(s, "waiting");
  });

  var sp = document.getElementById("summaryPanel");
  if (sp) sp.innerHTML = '<div class="empty-state-inline">Select a project first.</div>';
  var lc = document.getElementById("logContainer");
  if (lc) lc.innerHTML = '<div class="log-empty">Start a project to see agent activity…</div>';

  var srs = document.getElementById("srsContent");
  if (srs) srs.innerHTML = '<div class="empty-state-inline">SRS will appear after requirements analysis…</div>';
  var rs = document.getElementById("reqSummary");
  if (rs) rs.innerHTML = '<div class="empty-state-inline">No data yet.</div>';

  var ad = document.getElementById("archDiagram");
  if (ad) ad.innerHTML = '<div class="empty-state-inline">Architecture diagram will appear here…</div>';
  var dd = document.getElementById("dbDiagram");
  if (dd) dd.innerHTML = '<div class="empty-state-inline">ER diagram will appear here…</div>';
  var sd = document.getElementById("seqDiagram");
  if (sd) sd.innerHTML = '<div class="empty-state-inline">Sequence diagram will appear here…</div>';
  var ae = document.getElementById("apiEndpoints");
  if (ae) ae.innerHTML = '<div class="empty-state-inline">API endpoints will appear here…</div>';

  var ft = document.getElementById("fileTree");
  if (ft) ft.innerHTML = '<div class="empty-state-inline">Files appear after code generation.</div>';
  setText("currentFileTab", "No file selected");
  if (DS.editorReady && DS.editor) {
    monaco.editor.setModelLanguage(DS.editor.getModel(), "python");
    DS.editor.setValue("// Select a file from the explorer to view its contents.");
  }

  setText("totalTests",  "-");
  setText("passedTests", "-");
  setText("failedTests", "-");
  setText("errorTests",  "-");
  setText("passRate",    "-");
  var to = document.getElementById("testOutput");
  if (to) to.textContent = "Run a project to see test output…";
  var tf = document.getElementById("testFrame");
  if (tf) tf.src = "about:blank";

  var dl = document.getElementById("debugList");
  if (dl) dl.innerHTML = '<div class="empty-state-inline">No debugging history yet.</div>';

  var re = document.getElementById("readmeEl");
  if (re) re.innerHTML = "Documentation appears after project completes…";
  ["apidocEl", "archdocEl", "installEl"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.innerHTML = "";
  });

  var cm = document.getElementById("chatMessages");
  if (cm) cm.innerHTML = '<div class="empty-state-inline">Ask for changes or run commands (e.g. <code>/errors</code>, <code>/retest</code>, <code>/fix</code>, <code>/run</code>).</div>';

  renderAgentCards();
}

/* ── Open existing project ────────────────────────────────── */
function openProject(pid) {
  resetProjectViews();
  DS.pid = pid;

  document.getElementById("projectBar").style.display = "flex";
  document.getElementById("wfPanel").style.display = "block";

  var lc = document.getElementById("logContainer");
  lc.innerHTML = '<div class="log-empty">Loading…</div>';

  subscribeSSE(pid);
  startPolling();
  loadChatHistory();
  showSection("agents");

  return apiFetch("/api/projects/" + pid).then(function (p) {
    document.getElementById("currentProjectName").textContent = p.name;
    setStatusBadge(p.status);
    DS.lastStatus = p.status;
    return p;
  });
}

/* ── Delete project ───────────────────────────────────────── */
function deleteProject(pid, name) {
  var label = name ? ("\"" + name + "\"") : "this project";
  if (!confirm("Delete " + label + "? This permanently removes its database records and generated files.")) {
    return;
  }
  apiDelete("/api/projects/" + pid)
    .then(function () {
      if (DS.pid === pid) {
        stopPolling();
        if (DS.es) { try { DS.es.close(); } catch (e) {} DS.es = null; }
        DS.pid = null;
        document.getElementById("projectBar").style.display = "none";
        document.getElementById("wfPanel").style.display = "none";
        toggleChatDrawer(false);
        resetProjectViews();
        showSection("projects");
      }
      toast("🗑️ Deleted " + label, "success");
      refreshProjectList();
    })
    .catch(function (e) {
      toast("Delete error: " + e.message, "error");
    });
}

/* ── Approve / Reject ─────────────────────────────────────── */
function doApprove() {
  if (!DS.pid) return;
  apiPost("/api/projects/" + DS.pid + "/approve", { notes: "Approved" })
    .then(function () {
      toast("✅ Approved — workflow continuing…", "success");
      hideApprovalBanners();
      pollOnce();
    })
    .catch(function (e) { toast("Approval error: " + e.message, "error"); });
}
function doReject() {
  if (!DS.pid) return;
  apiPost("/api/projects/" + DS.pid + "/reject", { notes: "Rejected" })
    .then(function () { toast("Rejected.", "warning"); hideApprovalBanners(); })
    .catch(function (e) { toast("Reject error: " + e.message, "error"); });
}
function hideApprovalBanners() {
  document.getElementById("reqBanner").style.display    = "none";
  document.getElementById("designBanner").style.display = "none";
}

/* ── Health check ─────────────────────────────────────────── */
function checkHealth() {
  apiFetch("/api/health")
    .then(function (d) {
      var dot   = document.getElementById("apiDot");
      var label = document.getElementById("apiLabel");
      if (d.groq_configured) {
        dot.classList.remove("offline");
        label.textContent = "Groq — " + d.model;
      } else {
        dot.classList.add("offline");
        label.textContent = "Groq — not configured";
        toast("Add GROQ_API_KEY to .env and restart server.", "warning");
      }
    })
    .catch(function () {
      document.getElementById("apiDot").classList.add("offline");
      document.getElementById("apiLabel").textContent = "Server offline";
    });
}

/* ── Project list ─────────────────────────────────────────── */
function refreshProjectList() {
  apiFetch("/api/projects")
    .then(function (projects) { renderProjects(projects); })
    .catch(function () {});
}

function renderProjects(projects) {
  var el = document.getElementById("projectsList");
  if (!projects || !projects.length) {
    el.innerHTML = '<div class="empty-state"><div class="empty-icon">🤖</div>' +
      "<h3>No projects yet</h3><p>Click <strong>+ New Project</strong> to start.</p></div>";
    return;
  }
  el.innerHTML = projects.map(function (p) {
    var btns = "<button class='btn btn-primary btn-sm' data-open='" + esc(p.id) + "'>Open</button>";
    if (p.status === "created")
      btns += "<button class='btn btn-secondary btn-sm' data-open='" + esc(p.id) + "' data-start='1'>▶ Start SDLC</button>";
    if (p.status === "awaiting_approval")
      btns += "<button class='btn btn-success btn-sm' data-open='" + esc(p.id) + "'>✅ Review</button>";
    if (p.status === "completed")
      btns += "<button class='btn btn-secondary btn-sm' data-export='" + esc(p.id) + "'>⬇ Export</button>";
    btns += "<button class='btn btn-danger btn-sm btn-delete-card' data-delete='" + esc(p.id) + "' data-name='" + esc(p.name) + "' title='Delete project'>🗑️ Delete</button>";
    return "<div class='project-card'>" +
      "<div class='project-card-name'>" + esc(p.name) + "</div>" +
      "<div class='project-card-desc'>" + esc(p.description) + "</div>" +
      "<div class='project-card-meta'>" +
        "<span>🗣️ " + esc(p.language) + "</span>" +
        "<span class='status-badge status-" + esc(p.status) + "'>" + esc(p.status) + "</span>" +
      "</div>" +
      "<div class='project-card-actions'>" + btns + "</div></div>";
  }).join("");

  /* Wire card buttons */
  el.querySelectorAll("[data-open]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var pid = this.dataset.open;
      var shouldStart = this.dataset.start;
      openProject(pid).then(function () {
        if (shouldStart) {
          apiPost("/api/projects/" + pid + "/start", {})
            .then(function () {
              toast("🚀 Workflow started!", "success");
              refreshProjectList();
            })
            .catch(function (e) { toast(e.message, "error"); });
        }
      });
    });
  });
  el.querySelectorAll("[data-export]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      window.open("/api/projects/" + this.dataset.export + "/export", "_blank");
    });
  });
  el.querySelectorAll("[data-delete]").forEach(function (btn) {
    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      deleteProject(this.dataset.delete, this.dataset.name);
    });
  });
}

/* ── SSE ──────────────────────────────────────────────────── */
function subscribeSSE(pid) {
  if (DS.es) { try { DS.es.close(); } catch(e){} DS.es = null; }
  try {
    var es = new EventSource("/api/projects/" + pid + "/events");
    es.onmessage = function () { pollOnce(); };
    es.onerror   = function () {};
    DS.es = es;
  } catch (e) {}
}

/* ── Polling ──────────────────────────────────────────────── */
function startPolling() {
  stopPolling();
  pollOnce();
  DS.pollTimer = setInterval(pollOnce, 2500);
}
function stopPolling() {
  if (DS.pollTimer) { clearInterval(DS.pollTimer); DS.pollTimer = null; }
}
function pollOnce() {
  if (!DS.pid) return;
  apiFetch("/api/projects/" + DS.pid + "/poll")
    .then(applyPoll)
    .catch(function () {});
}

function applyPoll(data) {
  var proj  = data.project;
  var logs  = data.logs  || [];
  var tasks = data.tasks || [];
  var tr    = data.test_result;
  var cp    = data.pending_checkpoint;

  /* topbar */
  document.getElementById("currentProjectName").textContent = proj.name;
  setStatusBadge(proj.status);

  var wfLabel = document.getElementById("wfStatusLabel");
  var LABELS = {
    "init":"Starting…","planning":"Planning…",
    "requirements":"Analyzing Requirements",
    "awaiting_requirements_approval":"⏸ Needs Approval",
    "design":"Designing","awaiting_design_approval":"⏸ Needs Approval",
    "development":"Generating Code","testing":"Running Tests",
    "debugging":"Debugging","documentation":"Writing Docs",
    "completed":"✅ Complete","failed":"❌ Failed",
    "escalated":"⚠️ Escalated","cancelled":"Cancelled"
  };
  if (wfLabel) wfLabel.textContent = LABELS[proj.workflow_state] || proj.workflow_state;

  /* workflow steps */
  updateWfFromState(proj.workflow_state);

  /* summary panel */
  var sp = document.getElementById("summaryPanel");
  if (sp) {
    var testInfo = tr
      ? "<div class='summary-row'><span class='summary-label'>Tests</span><span>" +
          "<span style='color:var(--success)'>" + tr.passed + "✓</span> " +
          "<span style='color:var(--danger)'>"  + tr.failed + "✗</span> / " + tr.total + "</span></div>"
      : "";
    sp.innerHTML =
      "<div class='summary-row'><span class='summary-label'>Status</span>" +
        "<span class='status-badge status-" + esc(proj.status) + "'>" + esc(proj.status) + "</span></div>" +
      "<div class='summary-row'><span class='summary-label'>Phase</span>" +
        "<span style='color:var(--accent);font-size:12px'>" + esc((proj.workflow_state || "").replace(/_/g," ")) + "</span></div>" +
      "<div class='summary-row'><span class='summary-label'>Debug cycles</span>" +
        "<span style='color:var(--warning)'>" + (proj.debug_cycles || 0) + "</span></div>" +
      testInfo;
  }

  /* agent cards */
  tasks.forEach(function (t) {
    var st = t.status === "running"   ? "running"
           : t.status === "completed" ? "completed"
           : t.status === "failed"    ? "failed" : null;
    if (st) updateAgentCard(t.agent_name, st,
      t.status === "running" ? t.task_type.replace(/_/g," ") : st);
  });

  /* logs */
  logs.forEach(function (l) {
    if (!DS.seenLogs.has(l.id)) {
      DS.seenLogs.add(l.id);
      appendLog(l.agent_name, l.message, l.level, l.created_at);
    }
  });

  /* approval banners */
  if (cp) {
    showApprovalBanner(cp.checkpoint_name);
  } else {
    hideApprovalBanners();
  }

  /* test metrics */
  if (tr) {
    setText("totalTests",  tr.total  || 0);
    setText("passedTests", tr.passed || 0);
    setText("failedTests", tr.failed || 0);
    setText("errorTests",  tr.errors || 0);
    setText("passRate", tr.total > 0
      ? Math.round(tr.passed / tr.total * 100) + "%" : "N/A");
    var out = document.getElementById("testOutput");
    if (out && tr.output) out.textContent = tr.output;
    var fr = document.getElementById("testFrame");
    if (fr && DS.lastTestId !== tr.id) {
      DS.lastTestId = tr.id;
      fr.src = "/api/projects/" + DS.pid + "/tests/report?t=" + encodeURIComponent(tr.id || Date.now());
    }
  }

  /* auto-load artifacts based on phase */
  var ws = proj.workflow_state || "";
  if (ws.indexOf("requirements") !== -1) loadRequirementsQuiet();
  if (ws.indexOf("design")       !== -1) loadDesignQuiet();
  if (ws === "documentation" || ws === "completed") {
    loadFileTree(); loadDocs();
  }
  if (ws === "testing" || ws === "debugging") loadFileTree();

  /* terminal states */
  var prevStatus = DS.lastStatus;
  DS.lastStatus = proj.status;

  if (["completed", "failed", "escalated", "cancelled", "rejected"].indexOf(proj.status) !== -1) {
    stopPolling();
    if (prevStatus && prevStatus !== proj.status) {
      if (proj.status === "completed") toast("🎉 Project completed! See Documentation tab.", "success");
      else if (proj.status === "failed") toast("❌ Workflow failed. See agent log for details.", "error");
      else if (proj.status === "escalated") toast("⚠️ Escalated to user. Manual fix required.", "warning");
      refreshProjectList();
    }
  }
}

function showApprovalBanner(cpName) {
  if (cpName === "requirements_approval") {
    document.getElementById("reqBanner").style.display = "flex";
    /* switch to requirements tab if still on agents */
    var curr = document.querySelector(".section.active");
    if (curr && curr.id === "sec-agents") showSection("requirements");
    loadRequirementsQuiet();
  }
  if (cpName === "design_approval") {
    document.getElementById("designBanner").style.display = "flex";
    var curr = document.querySelector(".section.active");
    if (curr && curr.id === "sec-agents") showSection("design");
    loadDesignQuiet();
  }
}

/* ── Agent cards ──────────────────────────────────────────── */
var AGENT_DEFS = [
  { id:"project_manager",     name:"Project Manager",  role:"Orchestrator",          icon:"🤖" },
  { id:"requirements_agent",  name:"Requirements",     role:"Analysis Agent",        icon:"📋" },
  { id:"design_agent",        name:"Design",           role:"Architecture Agent",    icon:"🏗️" },
  { id:"developer_agent",     name:"Developer",        role:"Code Generation Agent", icon:"💻" },
  { id:"testing_agent",       name:"Testing",          role:"QA Agent",              icon:"🧪" },
  { id:"debugging_agent",     name:"Debugging",        role:"Bug Fix Agent",         icon:"🔍" },
  { id:"documentation_agent", name:"Documentation",    role:"Docs Agent",            icon:"📚" },
];

function renderAgentCards() {
  var g = document.getElementById("agentsGrid");
  if (!g) return;
  g.innerHTML = AGENT_DEFS.map(function (a) {
    return "<div class='agent-card' id='ac-" + a.id + "'>" +
      "<div class='agent-card-header'>" +
        "<div class='agent-icon'>" + a.icon + "</div>" +
        "<div><div class='agent-name'>" + a.name + " Agent</div>" +
             "<div class='agent-role'>" + a.role + "</div></div>" +
      "</div>" +
      "<div class='agent-status-row'>" +
        "<div class='agent-current-task' id='atask-" + a.id + "'>Idle</div>" +
        "<span class='status-badge status-created' id='abadge-" + a.id + "'>idle</span>" +
      "</div></div>";
  }).join("");
}

function updateAgentCard(id, status, msg) {
  var card  = document.getElementById("ac-" + id);
  var task  = document.getElementById("atask-" + id);
  var badge = document.getElementById("abadge-" + id);
  if (!card) return;
  card.classList.toggle("active", status === "running");
  if (task)  task.textContent  = msg || status;
  if (badge) { badge.className = "status-badge status-" + status; badge.textContent = status; }
}

/* ── Workflow step indicators ─────────────────────────────── */
function setWfStep(step, status) {
  var sEl  = document.getElementById("wss-" + step);
  var bEl  = document.getElementById("wfs-" + step);
  if (sEl) { sEl.className = "ws-status " + status; sEl.textContent = status; }
  if (bEl) bEl.className = "wf-step wf-" + status;
}

var WF_ORDER = ["requirements", "design", "development", "testing", "documentation"];
var WF_MAP = {
  "requirements":                   [0, "running"],
  "awaiting_requirements_approval": [0, "completed"],
  "design":                         [1, "running"],
  "awaiting_design_approval":       [1, "completed"],
  "development":                    [2, "running"],
  "testing":                        [3, "running"],
  "debugging":                      [3, "running"],
  "documentation":                  [4, "running"],
  "completed":                      [4, "completed"],
  "escalated":                      [3, "failed"],
  "failed":                         [3, "failed"],
};

function updateWfFromState(ws) {
  var e = WF_MAP[ws];
  if (!e) return;
  var idx = e[0];
  var st  = e[1];
  WF_ORDER.forEach(function (step, i) {
    if (i < idx) setWfStep(step, "completed");
    else if (i === idx) setWfStep(step, st);
    else setWfStep(step, "waiting");
  });
}

/* ── Log ──────────────────────────────────────────────────── */
function appendLog(agent, msg, level, ts) {
  var c = document.getElementById("logContainer");
  if (!c) return;
  var empty = c.querySelector(".log-empty");
  if (empty) empty.remove();
  var t = ts ? ts.replace("T", " ").slice(11, 19) : new Date().toLocaleTimeString();
  var d = document.createElement("div");
  d.className = "log-entry";
  d.innerHTML =
    "<span class='log-time'>" + t + "</span>" +
    "<span class='log-agent'>[" + esc(agent) + "]</span>" +
    "<span class='log-msg " + (level || "info") + "'>" + esc(msg) + "</span>";
  c.appendChild(d);
  c.scrollTop = c.scrollHeight;
}

/* ── Requirements ─────────────────────────────────────────── */
function loadRequirements()      { if (DS.pid) loadRequirementsQuiet(); }
function loadRequirementsQuiet() {
  if (!DS.pid) return;
  apiFetch("/api/projects/" + DS.pid + "/artifacts/SRS.md")
    .then(function (a) {
      if (DS.cachedSrs === a.content) return;
      DS.cachedSrs = a.content;
      var el = document.getElementById("srsContent");
      if (el) el.innerHTML = renderMd(a.content);
    }).catch(function(){});

  apiFetch("/api/projects/" + DS.pid + "/artifacts/requirements.json")
    .then(function (a) {
      if (DS.cachedReq === a.content) return;
      DS.cachedReq = a.content;
      var req;
      try { req = JSON.parse(a.content); } catch(e) { return; }
      var frs = req.functional_requirements || [];
      var us  = req.user_stories || [];
      var html = "";
      if (frs.length) {
        html += "<div style='font-size:11px;color:var(--text-muted);text-transform:uppercase;margin-bottom:8px'>Functional Requirements (" + frs.length + ")</div>";
        frs.forEach(function (fr) {
          html += "<div class='req-item'>" +
            "<span class='req-item-id'>" + esc(fr.id||"") + "</span>" +
            "<span class='req-priority priority-" + (fr.priority||"medium") + "'>" + (fr.priority||"medium") + "</span>" +
            "<div class='req-item-title'>" + esc(fr.title||"") + "</div>" +
            "<div class='req-item-desc'>"  + esc(fr.description||"") + "</div></div>";
        });
      }
      if (us.length) {
        html += "<div style='font-size:11px;color:var(--text-muted);text-transform:uppercase;margin:12px 0 8px'>User Stories (" + us.length + ")</div>";
        us.slice(0,5).forEach(function (u) {
          html += "<div class='req-item'>" +
            "<span class='req-item-id'>" + esc(u.id||"") + "</span>" +
            "<div class='req-item-desc'>As a <strong>" + esc(u.as_a||"") + "</strong>, I want " + esc(u.i_want||"") + "</div></div>";
        });
      }
      var el = document.getElementById("reqSummary");
      if (el && html) el.innerHTML = html;
    }).catch(function(){});
}

/* ── Design ───────────────────────────────────────────────── */
function loadDesign()      { if (DS.pid) loadDesignQuiet(); }
function loadDesignQuiet() {
  if (!DS.pid) return;
  apiFetch("/api/projects/" + DS.pid + "/artifacts/design.json")
    .then(function (a) {
      if (DS.cachedDesign === a.content) return;
      DS.cachedDesign = a.content;
      var design;
      try { design = JSON.parse(a.content); } catch(e){ return; }
      renderMermaidIn("archDiagram", design.architecture_diagram_mermaid);
      renderMermaidIn("dbDiagram",   design.database_diagram_mermaid);
      renderMermaidIn("seqDiagram",  design.sequence_diagram_mermaid);
      var eps = design.api_endpoints || [];
      var el = document.getElementById("apiEndpoints");
      if (!el) return;
      if (!eps.length) { el.innerHTML = "<div class='empty-state-inline'>No endpoints defined.</div>"; return; }
      el.innerHTML = eps.map(function (ep) {
        return "<div class='api-endpoint'>" +
          "<span class='api-method method-" + (ep.method||"get").toLowerCase() + "'>" + esc(ep.method||"") + "</span>" +
          "<div><div class='api-path'>" + esc(ep.path||"") + "</div>" +
          "<div class='api-desc'>" + esc(ep.description||"") + "</div></div></div>";
      }).join("");
    }).catch(function(){});
}

/* ── File tree ────────────────────────────────────────────── */
function loadFileTree() {
  if (!DS.pid) return;
  apiFetch("/api/projects/" + DS.pid + "/files")
    .then(function (files) {
      var el = document.getElementById("fileTree");
      if (!el) return;
      if (!files || !files.length) {
        el.innerHTML = "<div class='empty-state-inline'>No files yet.</div>"; return;
      }
      var icons = {py:"🐍",js:"📜",html:"🌐",css:"🎨",json:"📋",md:"📄",txt:"📝",sql:"🗄️"};
      el.innerHTML = files.map(function (f) {
        var ext = f.path.split(".").pop();
        return "<div class='file-item' data-path='" + esc(f.path) + "'>" +
          "<span class='file-icon'>" + (icons[ext]||"📄") + "</span>" +
          "<span>" + esc(f.path) + "</span></div>";
      }).join("");
      el.querySelectorAll(".file-item").forEach(function (item) {
        item.addEventListener("click", function () { openFile(this.dataset.path); });
      });
    }).catch(function(){});
}

function openFile(path) {
  if (!DS.pid) return;
  apiFetch("/api/projects/" + DS.pid + "/files/read?path=" + encodeURIComponent(path))
    .then(function (d) {
      if (d.success) setEditorContent(path, d.content);
    }).catch(function(){});
}

/* ── Testing ──────────────────────────────────────────────── */
function loadTestData() { pollOnce(); }

function setTestingButtonsBusy(busy, label) {
  ["rerunTestsBtn", "regenTestsBtn", "autoFixBtn"].forEach(function (id) {
    var b = document.getElementById(id);
    if (b) b.disabled = busy;
  });
  if (label) toast(label, "info");
}

function rerunTests(regenerate) {
  if (!DS.pid) { toast("Select a project first.", "error"); return; }
  setTestingButtonsBusy(true, regenerate ? "Regenerating & running tests…" : "Re-running tests…");
  apiPost("/api/projects/" + DS.pid + "/tests/rerun", { regenerate: !!regenerate })
    .then(function (d) {
      var tr = d.test_result || {};
      var msg = (d.all_passed ? "✅ All tests passed: " : "⚠️ Tests finished: ") +
        (tr.passed || 0) + "/" + (tr.total || 0) + " passed";
      toast(msg, d.all_passed ? "success" : "warning");
      pollOnce();
      loadFileTree();
      refreshProjectList();
    })
    .catch(function (e) { toast("Test re-run failed: " + e.message, "error"); })
    .finally(function () { setTestingButtonsBusy(false); });
}

function autoFixAndRetest() {
  if (!DS.pid) { toast("Select a project first.", "error"); return; }
  setTestingButtonsBusy(true, "🛠️ Debugging errors & re-running tests…");
  apiPost("/api/projects/" + DS.pid + "/tests/autofix", {})
    .then(function (d) {
      if (d.already_passing) {
        toast("✅ All tests are already passing!", "success");
      } else {
        var tr = d.test_result || {};
        var fixes = (d.fixes_applied || []).length;
        toast(
          (d.all_passed ? "✅ Fixed & passing (" : "⚠️ Applied " + fixes + " fix(es) (") +
          (tr.passed || 0) + "/" + (tr.total || 0) + " passed)",
          d.all_passed ? "success" : "warning"
        );
      }
      pollOnce();
      loadFileTree();
      loadDebug();
      refreshProjectList();
    })
    .catch(function (e) { toast("Auto-fix failed: " + e.message, "error"); })
    .finally(function () { setTestingButtonsBusy(false); });
}

/* ── Project Assistant Chatbot ────────────────────────────── */
function toggleChatDrawer(forceState) {
  var dr = document.getElementById("chatDrawer");
  if (!dr) return;
  var open = (typeof forceState === "boolean") ? forceState : !dr.classList.contains("open");
  dr.classList.toggle("open", open);
  if (open && DS.pid) {
    loadChatHistory();
    var inp = document.getElementById("chatInput");
    if (inp) inp.focus();
  }
}

function loadChatHistory() {
  if (!DS.pid) return;
  apiFetch("/api/projects/" + DS.pid + "/chat")
    .then(function (msgs) { renderChatMessages(msgs); })
    .catch(function () {});
}

function clearChatHistory() {
  if (!DS.pid) return;
  apiDelete("/api/projects/" + DS.pid + "/chat")
    .then(function () {
      renderChatMessages([]);
      toast("Chat cleared.", "info");
    })
    .catch(function (e) { toast("Clear chat failed: " + e.message, "error"); });
}

function renderChatMessages(msgs) {
  var box = document.getElementById("chatMessages");
  if (!box) return;
  if (!msgs || !msgs.length) {
    box.innerHTML = '<div class="empty-state-inline">Ask for changes or run commands (e.g. <code>/errors</code>, <code>/retest</code>, <code>/fix</code>, <code>/run</code>).</div>';
    return;
  }
  box.innerHTML = "";
  msgs.forEach(function (m) {
    appendChatBubble(m.role, m.message);
  });
}

function appendChatBubble(role, text) {
  var box = document.getElementById("chatMessages");
  if (!box) return;
  var empty = box.querySelector(".empty-state-inline");
  if (empty) empty.remove();
  var div = document.createElement("div");
  div.className = "chat-msg " + (role === "user" ? "user" : "assistant");
  if (role === "user") {
    div.textContent = text;
  } else {
    div.innerHTML = renderMd(text);
  }
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

function sendChatMessage(overrideText) {
  if (!DS.pid) { toast("Select a project first.", "error"); return; }
  var inp = document.getElementById("chatInput");
  var btn = document.getElementById("chatSendBtn");
  var text = (typeof overrideText === "string") ? overrideText.trim() : (inp ? inp.value.trim() : "");
  if (!text) return;

  if (typeof overrideText !== "string" && inp) inp.value = "";
  appendChatBubble("user", text);
  var pending = appendChatBubble("assistant", "⏳ Working…");

  if (btn) btn.disabled = true;
  if (inp) inp.disabled = true;

  apiPost("/api/projects/" + DS.pid + "/chat", { message: text })
    .then(function (d) {
      if (pending) pending.innerHTML = renderMd(d.reply || "Done.");
      var box = document.getElementById("chatMessages");
      if (box) box.scrollTop = box.scrollHeight;

      var meta = d.metadata || {};
      if (meta.test_result || (meta.edited_files && meta.edited_files.length) || meta.fixes_applied) {
        pollOnce();
        loadFileTree();
        loadDebug();
        refreshProjectList();
        var currTab = document.getElementById("currentFileTab");
        if (currTab && currTab.textContent && currTab.textContent !== "No file selected") {
          openFile(currTab.textContent);
        }
      }
    })
    .catch(function (e) {
      if (pending) pending.innerHTML = renderMd("❌ Error: " + esc(e.message));
    })
    .finally(function () {
      if (btn) btn.disabled = false;
      if (inp) { inp.disabled = false; inp.focus(); }
    });
}

/* ── Debug ────────────────────────────────────────────────── */
function loadDebug() {
  if (!DS.pid) return;
  apiFetch("/api/projects/" + DS.pid + "/debug")
    .then(function (hist) {
      var el = document.getElementById("debugList");
      if (!el) return;
      if (!hist || !hist.length) {
        el.innerHTML = "<div class='empty-state-inline'>No debugging history.</div>"; return;
      }
      el.innerHTML = hist.map(function (d) {
        var fixes = [];
        try { fixes = JSON.parse(d.fixes_applied||"[]"); } catch(e){}
        return "<div class='debug-cycle'>" +
          "<div class='debug-cycle-header'>" +
            "<span class='debug-badge'>Cycle " + d.cycle + "</span>" +
            "<span class='status-badge " + (d.success?"status-completed":"status-failed") + "'>" +
              (d.success?"✅ Fixed":"❌ Not fixed") + "</span></div>" +
          "<div style='margin-bottom:8px'><strong>Root Cause:</strong>" +
            "<div style='color:var(--text-secondary);font-size:13px;margin-top:4px'>" + esc(d.error_analysis||"N/A") + "</div></div>" +
          "<strong>Fixes (" + fixes.length + "):</strong>" +
          fixes.map(function (f) {
            return "<div class='debug-fix'><div class='debug-fix-file'>" + esc(f.file||"") + "</div>" +
              "<div class='debug-fix-desc'>" + esc(f.description||"") + "</div></div>";
          }).join("") + "</div>";
      }).join("");
    }).catch(function(){});
}

/* ── Documentation ────────────────────────────────────────── */
function loadDocs() {
  if (!DS.pid) return;
  var map = {
    "README.md":       "readmeEl",
    "API.md":          "apidocEl",
    "ARCHITECTURE.md": "archdocEl",
    "INSTALLATION.md": "installEl",
  };
  Object.keys(map).forEach(function (name) {
    var elId = map[name];
    apiFetch("/api/projects/" + DS.pid + "/artifacts/" + name)
      .then(function (a) {
        var el = document.getElementById(elId);
        if (el) el.innerHTML = renderMd(a.content);
      }).catch(function(){});
  });
}

/* ── Monaco ───────────────────────────────────────────────── */
function initMonaco() {
  if (typeof require === "undefined") {
    setTimeout(initMonaco, 500); return;
  }
  require.config({
    paths: { vs: "https://cdnjs.cloudflare.com/ajax/libs/monaco-editor/0.44.0/min/vs" }
  });
  require(["vs/editor/editor.main"], function () {
    DS.editor = monaco.editor.create(document.getElementById("monacoEditor"), {
      value:                "// Select a file from the explorer to view its contents.",
      language:             "python",
      theme:                "vs-dark",
      fontSize:             13,
      fontFamily:           "'JetBrains Mono', monospace",
      minimap:              { enabled: false },
      lineNumbers:          "on",
      scrollBeyondLastLine: false,
      automaticLayout:      true,
    });
    DS.editorReady = true;
  });
}

function setEditorContent(path, content) {
  var tab = document.getElementById("currentFileTab");
  if (tab) tab.textContent = path;
  document.querySelectorAll(".file-item").forEach(function (i) { i.classList.remove("active"); });
  var active = document.querySelector(".file-item[data-path='" + path.replace(/'/g,"\\'") + "']");
  if (active) active.classList.add("active");
  if (!DS.editorReady || !DS.editor) return;
  var ext   = path.split(".").pop();
  var langs = { py:"python",js:"javascript",html:"html",css:"css",json:"json",md:"markdown",txt:"plaintext" };
  monaco.editor.setModelLanguage(DS.editor.getModel(), langs[ext] || "plaintext");
  DS.editor.setValue(content);
}

/* ── Mermaid ──────────────────────────────────────────────── */
function initMermaid() {
  if (typeof mermaid === "undefined") { setTimeout(initMermaid, 300); return; }
  mermaid.initialize({ startOnLoad: false, theme: "dark",
    themeVariables: { background:"#0d1117", primaryColor:"#21262d",
      primaryTextColor:"#e6edf3", lineColor:"#58a6ff" } });
}

function renderMermaidIn(containerId, definition, force) {
  if (!definition) return;
  definition = String(definition)
    .replace(/\\r\\n/g, "\n")
    .replace(/\\n/g, "\n");
  var el = document.getElementById(containerId);
  if (!el) return;
  if (!force && DS.renderedMermaid[containerId] === definition) return;
  DS.renderedMermaid[containerId] = definition;
  el.innerHTML = "<div class='mermaid'>" + esc(definition) + "</div>";
  if (typeof mermaid === "undefined") {
    showMermaidError(el, definition, "Diagram renderer unavailable. Check your connection and reload.");
    return;
  }
  try {
    var res = mermaid.run({ nodes: el.querySelectorAll(".mermaid") });
    if (res && typeof res.catch === "function") {
      res.catch(function (error) {
        console.error("Mermaid diagram rendering failed:", error);
        showMermaidError(el, definition, "Diagram could not be rendered. Check its Mermaid syntax.");
      });
    }
  } catch (error) {
    console.error("Mermaid diagram rendering failed:", error);
    showMermaidError(el, definition, "Diagram could not be rendered. Check its Mermaid syntax.");
  }
}

function showMermaidError(container, definition, message) {
  container.innerHTML =
    "<div class='empty-state-inline'>" + esc(message) +
    "<details><summary>View diagram source</summary>" +
    "<pre style='color:#8b949e;font-size:12px;white-space:pre-wrap'>" +
    esc(definition) + "</pre></details></div>";
}

function rerenderVisibleMermaid(panel) {
  var box = panel.querySelector(".mermaid-container");
  if (!box || !box.id) return;
  var def = DS.renderedMermaid[box.id];
  if (def) renderMermaidIn(box.id, def, true);
}

/* ── Markdown ─────────────────────────────────────────────── */
function renderMd(md) {
  if (!md) return "";
  if (typeof marked !== "undefined") return marked.parse(md);
  /* minimal fallback */
  var h = esc(md);
  h = h.replace(/^### (.+)$/gm,"<h3>$1</h3>")
       .replace(/^## (.+)$/gm,"<h2>$1</h2>")
       .replace(/^# (.+)$/gm,"<h1>$1</h1>")
       .replace(/\*\*(.+?)\*\*/g,"<strong>$1</strong>")
       .replace(/`(.+?)`/g,"<code>$1</code>")
       .replace(/^- (.+)$/gm,"<li>$1</li>")
       .replace(/\n\n/g,"<br><br>");
  return "<div class='markdown-content'>" + h + "</div>";
}

/* ── Status badge ─────────────────────────────────────────── */
function setStatusBadge(status) {
  var el = document.getElementById("projectStatusBadge");
  if (!el) return;
  el.className = "status-badge status-" + status;
  el.textContent = status;
}

/* ── Toast ────────────────────────────────────────────────── */
function toast(msg, type) {
  var c = document.getElementById("toastBox");
  if (!c) return;
  var icons = { success:"✅", error:"❌", info:"ℹ️", warning:"⚠️" };
  var t = document.createElement("div");
  t.className = "toast " + (type || "info");
  t.innerHTML = "<span>" + (icons[type] || "ℹ️") + "</span><span>" + esc(msg) + "</span>";
  c.appendChild(t);
  setTimeout(function () { t.style.opacity = "0"; setTimeout(function () { t.remove(); }, 400); }, 4500);
}

/* ── Helpers ──────────────────────────────────────────────── */
function esc(s) {
  if (s === null || s === undefined) return "";
  return String(s)
    .replace(/&/g,"&amp;").replace(/</g,"&lt;")
    .replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
function setText(id, v) {
  var el = document.getElementById(id);
  if (el) el.textContent = v;
}

/* ── API wrappers (promise-based, throw on HTTP error) ────── */
function apiFetch(url) {
  return fetch(url).then(function (r) {
    if (!r.ok) return r.json().then(function (d) { throw new Error(d.error || ("HTTP " + r.status)); });
    return r.json();
  });
}
function apiPost(url, body) {
  return fetch(url, {
    method:  "POST",
    headers: { "Content-Type": "application/json" },
    body:    JSON.stringify(body)
  }).then(function (r) {
    if (!r.ok) return r.json().then(function (d) { throw new Error(d.error || ("HTTP " + r.status)); });
    return r.json();
  });
}
function apiDelete(url) {
  return fetch(url, { method: "DELETE" }).then(function (r) {
    if (!r.ok) return r.json().then(function (d) { throw new Error(d.error || ("HTTP " + r.status)); });
    return r.json();
  });
}
