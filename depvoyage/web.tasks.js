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
// Per tab and workspace. Never persist a project classification with a public sample.
const projectProfiles = new Map();
const projectLinks = {
  Monolith:["symbols","Explore functions"],
  Microservices:["services","Inspect service ownership"],
  "Shared library":["packages","Review package consumers"],
  Frontend:["api","Check API contracts"],
  "Data pipeline":["links","Inspect data dependencies"],
  "Event-driven":["api","Review publishers and consumers"],
  "Enterprise integration":["runtime","Compare observed dependencies"],
};
function projectGuidance(profile) {
  if (!Object.hasOwn(projectAdvice,profile)) return "Choose the guidance that fits this change.";
  return esc(projectAdvice[profile])+" "+jump(...projectLinks[profile]);
}
function attention() {
  const a = info.attention, s = info.status.native, r = info.readiness;
  const profile = projectProfiles.get(key) || (info.counts.publishes ? "Event-driven" : info.counts.reads_table ? "Data pipeline" :
    r.groups.length === 1 ? "Monolith" : "Microservices");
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
      <p id="project-advice">${projectGuidance(profile)}</p>` + historyPanel(false),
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
  return ["vscode","cursor"].map(scheme=>
    `<a class="link" href="${scheme}://file${esc(file)}:${Number(line)||1}">Open in ${scheme==="cursor"?"Cursor":"VS Code"}</a>`).join(" ");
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
    ${(report.route_moves||[]).map(m=>`<p>${badge("Moved route")} ${esc(m.route)} · ${esc(m.before)} → ${esc(m.after)}:${m.line}</p>`).join("")}
    ${report.changes.map(c=>`<p>${badge(pretty(c.category))} ${esc(c.target)} · ${esc(c.path)}:${c.line}</p>`).join("")}` : "") +
    (report.warning_actions||[]).map(w=>`<p>${badge(pretty(w.code))} ${esc(w.action)}</p>`).join("") +
    (report.related_policies||[]).map(p=>`<p>${badge(pretty(p.applicability||"unverified"))} ${esc(p.capability)} · ${esc(p.relation)} · ${esc(p.endpoint)}
      ${p.missing_conditions?.length ? " · Confirm "+esc(p.missing_conditions.join(", ")) : ""}${p.expires ? " · Expires "+esc(p.expires) : ""} · ${p.side==="base" ? "Base revision · "+esc(p.path)+":"+p.line : citation(p)}</p>`).join("") +
    (report.mapping_suggestions||[]).map(m=>`<details><summary>Check capability mapping · ${esc(m.target)}</summary>
      <p>Verify the contract at ${esc(m.path)}:${m.line}. Replace the placeholder with a confirmed capability before adding this line to a .depvoyage.jsonl file.</p>
      <pre>${esc(JSON.stringify({source:"capability:REPLACE_ME",relation:"implements",target:m.target}))}</pre></details>`).join("") +
    (report.mapping_suggestions_truncated ? note("Showing the first 20 unmapped contracts. Narrow the selection.") : "") +
    (report.test_commands||[]).map(c=>`<p>Inspect ${esc(c.path)} before running <code>${esc(c.command)}</code> in ${esc(c.directory)}.</p>`).join("") +
    `<details><summary>Snapshot and coverage</summary>${raw(report.snapshot_info)}</details>`;
}

function reviewRecord(report) {
  const r=report.impact;
  const sides=[r,report.before].filter(Boolean);
  const groups=sides.flatMap(side=>side.groups);
  return {
    generation:r.analysis.generation, paths:report.paths,mode:report.analysis_mode || "indexed",
    services:r.groups.map(g=>g.service),
    evidence:{
      "Component paths":groups.map(g=>g.root),
      "Owners":[...r.changed_owners,...groups.flatMap(g=>g.owners)],
      "Tests":sides.flatMap(side=>(side.tests?.candidates||[]).map(t=>t.path)),
      "Moved routes":(report.route_moves||[]).map(m=>[m.route,m.before,m.after,m.line].join(" · ")),
      "Contracts":(report.changes||[]).map(c=>[c.category,c.target,c.path,c.line].join(" · ")),
      "Removed contracts":(report.removed_contracts||[]).map(c=>c.target),
      "Policies":(report.related_policies||[]).map(p=>[p.endpoint,p.relation,p.capability,p.applicability,p.digest].join(" · ")),
      "Citations":sides.flatMap((side,i)=>[...side.own_service_evidence,...side.groups.flatMap(g=>g.evidence)]
        .map(e=>[i?"Base":"Review",e.path,e.line,e.source,e.target,e.digest].join(" · "))),
      "Test commands":(report.test_commands||[]).map(c=>c.directory+" · "+c.command),
      "Coverage flags":report.gaps,
      "Revisions":Object.entries(report.snapshot_info?.revisions||{}).map(([repo,rev])=>repo+" "+rev),
      "Base revisions":Object.entries(report.base_revisions||{}).map(([repo,rev])=>repo+" "+rev),
    }
  };
}
function compareRecords(old,now) {
  if (!old || !now || old===now) return note("Choose two different saved reviews.");
  const fields={"Paths":"paths","Components":"services"};
  const rows=d=>({...Object.fromEntries(Object.entries(fields).map(([label,k])=>[label,d[k]])),...d.evidence});
  const a=rows(old), b=rows(now);
  const difference=(x,y)=>[...new Set(x)].filter(item=>!y.has(item)).sort();
  const sections=Object.keys(a).filter(k=>Array.isArray(a[k]) && Array.isArray(b[k])).map(k=>{
    const added=difference(b[k],new Set(a[k])), removed=difference(a[k],new Set(b[k]));
    return `<details><summary>${esc(k)} · ${added.length} added · ${removed.length} removed</summary>
      <pre>${esc([...added.map(v=>"+ "+v),...removed.map(v=>"− "+v)].join("\n")||"No changes")}</pre></details>`;
  });
  return note("Saved results only. Check selection, sampling and coverage before interpreting a removal.")+
    (!old.evidence || !now.evidence ? note("Older saves only include paths and components.") : "") +
    `<p>${esc(old.mode)} · ${esc(old.generation)} → ${esc(now.mode)} · ${esc(now.generation)}</p>`+
    sections.join("")+`<details><summary>Saved Markdown</summary><div class="review-findings"><pre>${esc(old.text)}</pre><pre>${esc(now.text)}</pre></div></details>`;
}
function historyKey() { return "depvoyage.review.v1."+key; }
function drafts() {
  if (preview || key==="shared") return [];
  try { return JSON.parse(localStorage.getItem(historyKey()) || "[]"); } catch { return []; }
}
function historyPanel(edit=true) {
  if (preview || key==="shared") return "";
  const rows=drafts();
  const items=rows.map((d,i)=>[String(i),d.date+" · "+d.mode]);
  return `<details id="history"><summary>Review history · ${rows.length}</summary>
    <p>Saved in this browser for this workspace. Keep drafts private. The latest five saves are retained.</p>
    ${rows.map((d,i)=>`<details><summary>${esc(d.date)} · ${esc(d.mode)} · ${esc(d.paths.join(", "))}</summary>
      <p>Snapshot ${esc(d.generation)} · ${esc(d.services.join(", "))}</p><pre>${esc(d.text)}</pre>
      ${edit ? `<button type="button" data-restore-review="${i}">Reopen saved Markdown</button>` : ""}</details>`).join("")}
    ${rows.length>1 ? `<div class="row">
      ${choices("from-review","Earlier save",items,{"from-review":"1"})}
      ${choices("to-review","Later save",items,{"to-review":"0"})}
      <button type="button" id="diff-history">Compare saved reviews</button></div><div id="history-diff" aria-live="polite"></div>` : ""}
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
      const entries=drafts();
      $("#history-diff").innerHTML=compareRecords(entries[$("[name=from-review]").value],entries[$("[name=to-review]").value]);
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
