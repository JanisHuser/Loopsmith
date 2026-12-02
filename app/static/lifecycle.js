// Project lifecycle stepper, the approval card (human in the loop) and the decision log.
// Uses helpers from app.js ($, $$, esc, api, guard, toast, state, md).

const LIFECYCLE_STAGES = [["idea", "Idea"], ["discovery", "Discovery"], ["requirements", "Requirements"], ["planning", "Planning"],
  ["implementation", "Implementation"], ["qa", "QA"], ["completed", "Completed"]];

function renderLifecycle() {
  const p = state.project; if (!p) return;
  const cur = LIFECYCLE_STAGES.findIndex(([k]) => k === (p.stage || "idea"));
  $("#lifecycle").innerHTML = LIFECYCLE_STAGES.map(([k, label], i) =>
    `<span class="lc ${i < cur ? "past" : i === cur ? "on" : ""}">${label}</span>`).join("");
  renderDecisions(p);
}

// Shown instead of the usual next step while an approval is pending; returns true when it rendered.
function renderApproval(p) {
  const a = p.approval;
  if (!a) return false;
  $("#next-step").innerHTML = `<div class="ns-label">Your approval is needed</div><h4>${esc(a.title)}</h4>
    <details open class="approval-sum"><summary class="small muted">What you approve</summary><pre class="code">${esc(a.summary)}</pre></details>
    <label class="small">Feedback <span class="muted">(required to reject; optional when approving)</span>
      <textarea id="approval-feedback" rows="2" placeholder="What should change?"></textarea></label>
    <div class="row gap wrap"><button class="primary" id="approve">Approve</button><button class="danger" id="reject">Reject</button></div>`;
  const decide = (approve) => guard(async () => {
    const feedback = $("#approval-feedback").value.trim();
    if (!approve && !feedback) { $("#approval-feedback").focus(); return toast("Say what should change", true); }
    state.project = await api(`/api/projects/${state.pid}/approval`, { method: "POST", body: { approve, feedback } });
    toast(approve ? "Approved" : "Rejected: sent back"); window.refreshProject?.(true);
  });
  $("#approve").onclick = decide(true);
  $("#reject").onclick = decide(false);
  return true;
}

function renderDecisions(p) {
  const rows = [...(p.decisions || [])].reverse();
  $("#decisions-sum").textContent = rows.length ? `${rows.length}` : "";
  if (!$("#decisions-box").open) return;
  $("#decisions").innerHTML = rows.length ? `<table class="small"><tr><th>When</th><th>Stage</th><th>Kind</th><th>By</th><th>Decision</th></tr>` +
    rows.map((d) => `<tr class="dk-${esc(d.kind)}"><td class="muted">${new Date(d.t * 1000).toLocaleString()}</td><td>${esc(d.stage)}</td>
      <td><span class="badge ${d.kind === "approval" ? "pass" : d.kind === "rejection" ? "fail" : ""}">${esc(d.kind)}</span></td>
      <td class="mono">${esc(d.by)}</td><td>${esc(d.text)}</td></tr>`).join("") + "</table>"
    : `<p class="muted small">No decisions yet.</p>`;
}

$("#decisions-box").addEventListener("toggle", () => state.project && renderDecisions(state.project));
Object.assign(window, { renderLifecycle, renderApproval });
