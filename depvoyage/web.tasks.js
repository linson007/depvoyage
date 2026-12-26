"use strict";

// Shared navigation, evidence inspection and opt-in private review history.
const activities = [
  ["", ["home"]],
  ["Review changes", ["review","impact","compare"]],
  ["Explore", ["architecture","files","symbols","api","links","services","packages","search"]],
  ["Investigate", ["traces","runtime"]],
  ["Manage", ["health","repos","freshness","tools"]],
];
const projectAdvice = {
  Monolith:"Trace local callers, module boundaries and fixtures. Check same-project tests.",
  Microservices:"Verify cross-service contracts and ownership before deploying.",
  "Shared library":"Check exported signatures and downstream builds across supported versions.",
  Frontend:"Check component usage, client requests and response rendering.",
  "Data pipeline":"Review schema migrations, downstream readers, retries and backfills.",
  "Event-driven":"Verify publishers, subscriber payloads and delivery guarantees.",
  "Enterprise integration":"Verify partner rules, dated approvals and the release sequence.",
};
function attention() {
  const a = info.attention, s = info.status.native, r = info.readiness;
  const profile = info.counts.publishes ? "Event-driven" : info.counts.reads_table ? "Data pipeline" :
    r.groups.length === 1 ? "Monolith" : "Microservices";
  const issues = [
    s.parse_errors && counted(s.parse_errors,"parse error"),
    s.unresolved_targets && counted(s.unresolved_targets,"unresolved target"),
    r.unowned && counted(r.unowned,"code file")+" without recorded owners",
    a?.unavailable && "Some Git checkouts could not be checked.",
  ].filter(Boolean);
  const stats = a?.summary;
  return panel("Needs attention",
    (a ? `<p><b>${a.total} local changes</b> · ${a.checked} indexed paths reviewed on the first page
      ${stats ? ` · ${stats.services} other components · ${stats.related_policies} related policy declarations · ${stats.gaps.length} review flags` : ""}
      </p><p>Based on the saved graph. Compare Git edits in Team review to check removals.</p>` : "") +
    `<p>${esc(issues.join(" · ") || "Check coverage and verify changes before merging.")}</p>
      <label>Review guidance ${choices("project-type","Choose a project type",Object.keys(projectAdvice),{"project-type":profile})}</label>
      <p id="project-advice">${esc(projectAdvice[profile])}</p>` + historyPanel(false),
      jump("review",a ? "Review changes" : "Open review"));
}

function runtimeForm() {
  const demo=key==="demo";
  return panel("Static and runtime dependencies",form("runtime-check",
    prompt("node","Exact node",demo ? "python:warehouse/release.py.release" : "") +
    prompt("environment","Environment",demo ? "staging" : "") +
    '<label>Maximum age in seconds <input type="number" min="1" max="31536000" name="max_age_seconds" value="3600" required></label>',
    "Compare evidence") + "<p>Check instrumentation and sampling before interpreting a missing observation.</p>");
}
function runtimeResult(r) {
  return panel("Evidence by dependency",limited(r) + note(r.window.scope) +
    (r.pairs.map(p=>`<details open class="list"><summary>${esc(p.source)} → ${esc(p.target)}</summary>
      <p>${p.signals.map(x=>badge(x)).join(" ")} ${badge(p.observation.status,p.observation.status==="current"?"good":"warn")}</p>
      <p>${esc(p.observation.action)}</p>
      ${p.citations.map(i=>citation(r.evidence[i])).join(" ")}</details>`).join("") || empty()) + more(r));
}

function editorLink(path,line) {
  if (preview || !(key in info.repos) || path.startsWith("@") || /[:\\\x00-\x1f]/.test(path) ||
      path.split("/").some(p=>!p || p==="." || p==="..")) return "";
  const file = (info.repos[key]+"/"+path).split("/").map(encodeURIComponent).join("/");
  return `<a class="link" href="vscode://file${esc(file)}:${Number(line)||1}">Open in VS Code</a>`;
}
function sampling(counts) {
  return counts?.omitted ? `<p>Sampled ${counts.shown} of ${counts.total} citations · ${counts.omitted} omitted</p>` : "";
}
function reviewExtras(report) {
  const section = (title,r) => `<div><h3>${title}</h3>${r ? `<p>${r.totals.services} other components · ${r.totals.own_service_files} local files</p>` +
    r.groups.map(g=>`<details><summary>${esc(g.service)} · ${g.hops} hops</summary>${g.evidence.map(e=>`<p>${esc(e.source)} → ${esc(e.target)} · ${esc(e.path)}:${e.line}</p>`).join("")}${sampling(g.citations)}</details>`).join("") : "No selected files on this side"}</div>`;
  const label = {before:"Before change · HEAD",proposed:"Proposed change · working files",compare:"Compare changes"};
  return (report.analysis_mode ? `<h3>${label[report.analysis_mode]}</h3>${note(report.scope_note)}
    ${report.analysis_mode==="compare" ? `<div class="review-findings">${section("Before",report.before)}${section("After",report.impact)}</div>` : ""}
    ${report.changes.map(c=>`<p>${badge(pretty(c.category))} ${esc(c.target)} · ${esc(c.path)}:${c.line}</p>`).join("")}` : "") +
    (report.related_policies||[]).map(p=>`<p>Check applicable conditions · ${esc(p.capability)} · ${citation(p)}</p>`).join("") +
    (report.test_commands||[]).map(c=>`<p>Inspect ${esc(c.path)} before running <code>${esc(c.command)}</code> in ${esc(c.directory)}.</p>`).join("") +
    `<details><summary>Snapshot and coverage</summary>${raw(report.snapshot_info)}</details>`;
}

function historyKey() { return "depvoyage.review.v1."+key; }
function drafts() {
  if (preview || key==="shared") return [];
  try { return JSON.parse(localStorage.getItem(historyKey()) || "[]"); } catch { return []; }
}
function historyPanel(edit=true) {
  if (preview || key==="shared") return "";
  const rows=drafts();
  return `<details id="history"><summary>Review history · ${rows.length}</summary>
    <p>Saved in this browser for this workspace. Keep drafts private. The latest five saves are retained.</p>
    ${rows.map((d,i)=>`<details><summary>${esc(d.date)} · ${esc(d.mode)} · ${esc(d.paths.join(", "))}</summary>
      <p>Snapshot ${esc(d.generation)} · ${esc(d.services.join(", "))}</p><pre>${esc(d.text)}</pre>
      ${edit ? `<button type="button" data-restore-review="${i}">Reopen saved Markdown</button>` : ""}</details>`).join("")}
    ${rows.length>1 ? '<button type="button" id="diff-history">Compare latest two saves</button><div id="history-diff"></div>' : ""}
    ${rows.length ? '<button type="button" id="clear-history">Clear saved reviews</button>' : ""}</details>`;
}
function wireHistory() {
  const history=$("#history");
  if (!history) return;
  history.onclick=e=>{
    const index=e.target.dataset.restoreReview;
    if (index!==undefined && allowReplacement()) {
      const d=drafts()[index];
      if (!d) return;
      $("#results").innerHTML=panel("Saved draft",note("Historical text. Rebuild to check current evidence.","warn")+
        '<textarea id="markdown" aria-label="Saved Markdown" rows="14"></textarea><button id="saveReview">Download Markdown</button>');
      wireDraftEditor(d.text);
      saveDraft(d);
    }
    if (e.target.id==="clear-history" && confirm("Erase saved reviews for this workspace?")) {
      localStorage.removeItem(historyKey());
      history.outerHTML=historyPanel(page==="review");
      wireHistory();
    }
    if (e.target.id==="diff-history") {
      const [now,old]=drafts();
      const diff=(a,b)=>a.services.filter(s=>!b.services.includes(s)).join(", ") || "None";
      $("#history-diff").textContent="Other components appearing · "+diff(now,old)+" · no longer shown · "+diff(old,now)+
        ". Verify input paths, revisions and omitted callers.";
    }
  };
}
function saveDraft(d) {
  if (preview || key==="shared") return;
  const editor=$("#markdown");
  editor.insertAdjacentHTML("beforebegin",'<button type="button" id="keep-draft">Save in this browser</button><p role="status" id="save-state"></p>');
  $("#keep-draft").onclick=()=>{
    const record={...d,text:editor.value,date:new Date().toISOString()};
    try {
      localStorage.setItem(historyKey(),JSON.stringify([record,...drafts()].slice(0,5)));
      editor.defaultValue=editor.value;
      $("#save-state").textContent="Saved in this browser.";
      $("#history").outerHTML=historyPanel();
      wireHistory();
    } catch { $("#save-state").textContent="Cannot save in this browser. Download the draft."; }
  };
}
