/**
 * DevSquad AI — Execution Plan & Progress helpers
 * Loaded after app.js
 */

// ── Execution Plan display ─────────────────────────────────
async function loadExecutionPlan() {
  if (!window.state || !window.state.currentProject) return;
  const pid = window.state.currentProject.id;
  const r = await fetch(`/api/projects/${pid}/plan`);
  if (!r.ok) return;
  const data = await r.json();
  renderExecutionPlan(data.plan);
}

function renderExecutionPlan(plan) {
  const container = document.getElementById("executionPlanContainer");
  if (!container || !plan) return;

  const complexityColor = {
    simple: "var(--success)",
    moderate: "var(--warning)",
    complex: "var(--danger)",
  };
  const col = complexityColor[plan.estimated_complexity] || "var(--accent)";

  container.innerHTML = `
    <div style="margin-bottom:14px">
      <div style="font-size:12px;color:var(--text-muted);text-transform:uppercase;margin-bottom:4px">Project Assessment</div>
      <div style="font-size:13px;color:var(--text-primary)">${escHtml(plan.project_assessment || "")}</div>
      <div style="margin-top:6px">
        <span class="status-badge" style="background:rgba(88,166,255,0.1);color:${col}">
          Complexity: ${plan.estimated_complexity || "unknown"}
        </span>
      </div>
    </div>

    <div style="margin-bottom:14px">
      <div style="font-size:12px;color:var(--text-muted);text-transform:uppercase;margin-bottom:8px">Execution Phases</div>
      ${(plan.execution_phases || []).map((p, i) => `
        <div style="display:flex;align-items:flex-start;gap:10px;padding:8px;background:var(--bg-tertiary);border-radius:4px;margin-bottom:6px">
          <div style="background:var(--accent);color:#0d1117;border-radius:50%;width:22px;height:22px;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:700;flex-shrink:0">${i + 1}</div>
          <div>
            <div style="font-size:13px;font-weight:600;text-transform:capitalize">${p.phase}</div>
            <div style="font-size:12px;color:var(--text-secondary)">${escHtml(p.objective || "")}</div>
            <div style="font-size:11px;color:var(--text-muted);margin-top:2px">⏱ ${p.estimated_duration || ""}</div>
          </div>
        </div>
      `).join("")}
    </div>

    ${plan.risk_factors && plan.risk_factors.length ? `
      <div>
        <div style="font-size:12px;color:var(--text-muted);text-transform:uppercase;margin-bottom:6px">Risk Factors</div>
        ${plan.risk_factors.map(r => `<div style="font-size:12px;color:var(--warning);margin-bottom:3px">⚠ ${escHtml(r)}</div>`).join("")}
      </div>
    ` : ""}
  `;
}

// ── Project summary panel ──────────────────────────────────
async function refreshProjectSummary() {
  if (!window.state || !window.state.currentProject) return;
  const pid = window.state.currentProject.id;
  const r = await fetch(`/api/projects/${pid}/summary`);
  if (!r.ok) return;
  const summary = await r.json();
  renderProjectSummary(summary);
}

function renderProjectSummary(summary) {
  const container = document.getElementById("projectSummaryPanel");
  if (!container) return;

  const agents = summary.agents_completed || [];
  const failed = summary.agents_failed || [];
  const test = summary.test_summary;

  container.innerHTML = `
    <div class="summary-row">
      <span class="summary-label">Status</span>
      <span class="status-badge status-${summary.status}">${summary.status || "-"}</span>
    </div>
    <div class="summary-row">
      <span class="summary-label">Phase</span>
      <span style="color:var(--accent);font-size:12px">${(summary.workflow_state || "").replace(/_/g, " ")}</span>
    </div>
    <div class="summary-row">
      <span class="summary-label">Debug Cycles</span>
      <span style="color:var(--warning)">${summary.debug_cycles || 0} / ${window._maxDebugCycles || 3}</span>
    </div>
    ${test ? `
    <div class="summary-row">
      <span class="summary-label">Tests</span>
      <span>
        <span style="color:var(--success)">${test.passed}✓</span>
        <span style="color:var(--danger);margin-left:6px">${test.failed}✗</span>
        <span style="color:var(--text-muted);margin-left:6px">/ ${test.total}</span>
      </span>
    </div>` : ""}
    <div class="summary-row">
      <span class="summary-label">Agents Done</span>
      <span style="font-size:12px;color:var(--text-secondary)">${agents.length || 0}</span>
    </div>
    ${failed.length ? `
    <div class="summary-row">
      <span class="summary-label">Failed</span>
      <span style="font-size:12px;color:var(--danger)">${failed.join(", ")}</span>
    </div>` : ""}
  `;
}

// ── Poll summary while workflow is active ──────────────────
let _summaryPollTimer = null;

function startSummaryPolling(projectId) {
  stopSummaryPolling();
  _summaryPollTimer = setInterval(async () => {
    await refreshProjectSummary();
    // Stop polling once terminal state reached
    const proj = window.state && window.state.currentProject;
    if (proj && ["completed", "failed", "escalated", "cancelled"].includes(proj.status)) {
      stopSummaryPolling();
    }
  }, 5000);
}

function stopSummaryPolling() {
  if (_summaryPollTimer) {
    clearInterval(_summaryPollTimer);
    _summaryPollTimer = null;
  }
}

// Expose globally
window.loadExecutionPlan = loadExecutionPlan;
window.refreshProjectSummary = refreshProjectSummary;
window.startSummaryPolling = startSummaryPolling;
window.stopSummaryPolling = stopSummaryPolling;
