// Agent identity: how an agent looks wherever the UI names one. Colour = its family (the --ag-* tokens in style.css),
// shape + icon = the agent itself, so Thinker and Realist, or Scrum and DevOps, stay apart without relying on hue.
// Colours and shapes are the .ag-<key> rules in style.css; an agent without an identity gets its initials, in grey.
// Uses esc from app.js.

const AGENT_ID = {
  builder: ["Builder", "M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z"],
  verifier: ["Verifier", "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4"],
  reviewer: ["Reviewer", "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6"],
  qa: ["QA", "M11 4a7 7 0 1 0 0 14a7 7 0 1 0 0-14M20 20l-4-4"],
  thinker: ["Thinker", "M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2z"],
  realist: ["Realist", "M4 12h16M12 4v16M7 7l10 10"],
  architect: ["Architect", "M12 3v3M6 21l6-15 6 15M8.5 15h7"],
  scrum: ["Scrum", "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"],
  devops: ["DevOps", "M21 8l-9-5-9 5v8l9 5 9-5zM3 8l9 5 9-5M12 13v8"],
  honeypot: ["Honeypot", "M7 3h10M8 3v3.5A6 6 0 0 0 5 12v4a5 5 0 0 0 5 5h4a5 5 0 0 0 5-5v-4a6 6 0 0 0-3-5.5V3M9 12h6"],
  exploiter: ["Exploiter", "M12 2v4M12 18v4M2 12h4M18 12h4M12 6a6 6 0 1 0 0 12a6 6 0 1 0 0-12M12 12h.01"],
  merge: ["Merge", "M6 3v12M18 9a3 3 0 1 0 0-6a3 3 0 1 0 0 6M6 21a3 3 0 1 0 0-6a3 3 0 1 0 0 6M18 9a9 9 0 0 1-9 9"],
};
// Other names the backend writes for these agents: roles in events, usage and ticket comments.
const AGENT_ALIAS = { worker: "builder", fixer: "builder", leaf: "builder", "scrum-master": "scrum", planning: "architect", analyst: "architect", merger: "merge",
  "chat-requirements": "thinker", "chat-realist": "realist", "chat-ask": "architect", "chat-build": "builder", "chat-honeypot": "honeypot",
  requirements: "thinker", "chat-requirement-files": "thinker", "chat-systems": "architect" };

const agentRole = (by) => String(by || "").split(":")[0].toLowerCase();  // "builder:TKT-1" -> "builder"
// The identity a role wears, or "" when it has none.
function agentKey(by) {
  const role = agentRole(by), key = AGENT_ALIAS[role] || role;
  return Object.hasOwn(AGENT_ID, key) ? key : "";
}
// The name to show: "QA", "DevOps"; an alias keeps its own name (a fixer is a "Fixer" in the Builder's look).
function agentLabel(by) {
  const role = agentRole(by);
  if (Object.hasOwn(AGENT_ID, role)) return AGENT_ID[role][0];
  if (role === "scrum-master") return AGENT_ID.scrum[0];
  return role.charAt(0).toUpperCase() + role.slice(1);
}
// The avatar, size "xs" (20px, in a ticket pill), "sm" (18px), "" (24px), "lg" (28px) or "lm" (32px, on the lane map). Decorative: the agent's name always stands next to it.
function agentAvatar(by, size = "") {
  const key = agentKey(by);
  if (!key) {
    const ini = agentRole(by).split(/[-_ ]+/).filter(Boolean).map((x) => x[0]).join("").slice(0, 2).toUpperCase() || "?";
    return `<span class="ag-av ${size}" aria-hidden="true">${esc(ini)}</span>`;
  }
  return `<span class="ag-av ${size} ag-${key}" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="${AGENT_ID[key][1]}"/></svg></span>`;
}
// The name in the agent's colour.
const agentNameHtml = (by) => `<b class="ag ag-${agentKey(by) || "none"}">${esc(agentLabel(by))}</b>`;
