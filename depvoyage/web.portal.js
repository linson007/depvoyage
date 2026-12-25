"use strict";
const $ = selector => document.querySelector(selector);
const node = (tag, text = "", css = "") => {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = css;
  return el;
};
const button = (label, fn) => {
  const b = node("button", label);
  b.type = "button";
  b.onclick = fn;
  return b;
};
const input = (name, value = "") => {
  const field = node("input");
  field.placeholder = name;
  field.setAttribute("aria-label", name);
  field.value = value;
  return field;
};
const sample = window.commercePortal;
let bearer = "", registry, generation = 0;
function clear() {
  generation++;
  $("#message").textContent = "";
  $("#screen").replaceChildren();
  $("dialog").close();
  $("dialog pre").textContent = "";
}
function logout() {
  clear();
  bearer = "";
  registry = null;
  $("#token").value = $("#scope").textContent = "";
  $("#login").hidden = false;
  $("#workspace").hidden = $("#logout").hidden = true;
}
if (!sample) $("#logout").onclick = logout;
$("#close").onclick = () => $("dialog").close();
if (!sample) window.addEventListener("pagehide", logout);
async function call(method, params = {}) {
  const ticket = ++generation;
  $("#message").textContent = "";
  if (sample) {
    try { return sample(method, params); }
    catch (error) { $("#message").textContent = error.message; return; }
  }
  try {
    const response = await fetch("/review/api", {
      method:"POST", credentials:"omit", redirect:"error",
      headers:{"Content-Type":"application/json", Authorization:"Bearer " + bearer},
      body:JSON.stringify({jsonrpc:"2.0",method,params})
    });
    const data = await response.json();
    if (ticket !== generation) return;
    if (response.status === 403) {
      logout();
      $("#message").textContent = "Access denied. Check your token and permissions.";
      return;
    }
    if (!response.ok) throw Error();
    return data;
  } catch {
    if (ticket === generation) $("#message").textContent =
      "Request failed. Reload the registry and check the revision, evidence or search terms.";
  }
}
function citation(hit) {
  const label = hit.path + ":" + hit.line;
  if (!registry.source || !hit.digest) return node("code",label);
  return button(label, async () => {
    const r = await call("file_at",{path:hit.path,line:hit.line,revision_id:hit.digest});
    if (!r) return;
    $("dialog pre").textContent = label + "\n\n" + r.untrusted_lines.join("\n");
    $("dialog").showModal();
  });
}
function eventView(repo) {
  const latest = repo.history[0];
  const card = node("section","","panel");
  const header = node("div","","row");
  header.append(node("h2",repo.name),node("span",repo.status.replaceAll("_"," "),"badge "+(repo.status==="indexed"?"good":"warn")));
  card.append(header,node("p",repo.domain + " · " + repo.owner),node("p","Expected · " + repo.revision),
    node("p","Indexed · " + (repo.actual || "Unavailable")));
  const history = node("details");
  history.append(node("summary","Migration history · " + (latest?.stage || "pending") + (latest && !latest.current ? " · recheck publication" : "")));
  for (const event of repo.history) {
    const item = node("div","","list");
    item.append(node("b",event.stage),node("p",event.evidence),node("small",event.at+" · Reviewer "+event.actor.slice(0,12)));
    history.append(item);
  }
  card.append(history);
  if (!sample && repo.write) {
    const fields = node("form","","row");
    const stage = node("select");
    stage.setAttribute("aria-label","Migration status");
    for (const name of ["pending","in progress","blocked","verified"]) stage.add(new Option(name,name));
    stage.value = latest?.stage || "pending";
    const evidence = input("Evidence visible to repository readers");
    evidence.maxLength = 1000;
    const submit = node("button","Record update","primary");
    fields.append(stage,evidence,submit);
    fields.onsubmit = async e => {
      e.preventDefault();
      if (stage.value==="verified" && !evidence.value.trim()) {
        $("#message").textContent="Record a compatibility test reference before verifying.";
        evidence.focus();
        return;
      }
      submit.disabled = true;
      const result = await call("record",{repo:repo.name,version:registry.version,bundle:repo.bundle,serial:latest?.serial || 0,
        stage:stage.value,evidence:evidence.value});
      submit.disabled = false;
      if (result) await show("registry");
    };
    card.append(fields);
  }
  return card;
}
function list(rows, build, placeholder, timeline = false) {
  const filter = input(placeholder);
  const results = node("div");
  const at = input("Incident time in UTC");
  at.type = "datetime-local";
  at.step = "1";
  const render = (offset = 0) => {
    const when = at.value ? Date.parse(at.value+"Z") : null;
    const selected = rows.filter(r =>
      (when === null || (Date.parse(r.start) <= when && when < Date.parse(r.end))) &&
      [r.name,r.owner,r.domain,r.status,r.artifact,r.reference,r.history[0]?.stage].join(" ")
        .toLowerCase().includes(filter.value.trim().toLowerCase()));
    const limit = 25;
    results.replaceChildren(...selected.slice(offset,offset+limit).map(build));
    if (!selected.length) results.append(node("p","No visible matches."));
    if (selected.length > limit) {
      const pages = node("div","","row");
      if (offset) pages.append(button("Previous",()=>render(offset-limit)));
      pages.append(node("span",(offset+1)+"–"+Math.min(selected.length,offset+limit)+" of "+selected.length));
      if (offset+limit < selected.length) pages.append(button("Next",()=>render(offset+limit)));
      results.prepend(pages);
    }
  };
  filter.oninput = at.oninput = () => render();
  $("#screen").append(filter);
  if (timeline) {
    const label = node("label","Incident time in UTC · optional");
    label.append(at);
    $("#screen").append(label);
  }
  $("#screen").append(results);
  render();
}
function query(search) {
  const form = node("form","","panel row");
  const field = search ? input("Search indexed code") : node("textarea");
  if (!search) {
    field.rows = 3;
    field.placeholder = "Indexed paths, one per line";
    field.setAttribute("aria-label",field.placeholder);
    field.value = registry.paths.join("\n");
  }
  field.required = true;
  const results = node("section");
  const submit = node("button",search?"Search":"Trace change","primary");
  form.append(field,submit);
  $("#screen").append(form,results);
  field.oninput = () => { generation++; results.replaceChildren(); };
  form.onsubmit = async e => {
    e.preventDefault();
    results.replaceChildren();
    const args = {paths:[...new Set(field.value.split(/\r?\n/).filter(v => v.trim()))]};
    const r = search ? await call("search_code",{query:field.value}) : await call("impact_summary",args);
    if (!r) return;
    if (search) {
      const card = node("div","","panel row");
      card.append(...r.matches.map(citation));
      if (!r.matches.length) card.append(node("p","No visible matches."));
      results.append(card);
      return;
    }
    const report = r.impact;
    const card = node("div","","panel");
    card.append(node("h2","Visible candidates"),node("p","Review flags · "+(r.gaps.join(", ") || "None detected in scope")));
    card.append(node("p","Changed services · "+(report.changed_services.join(", ")||"Unknown")),
      node("p","Owners · "+(report.changed_owners.join(", ")||"No owner recorded")));
    for (const fact of report.own_service_evidence) card.append(citation(fact));
    for (const group of report.groups) {
      card.append(node("h3",group.service),node("p",group.owners.join(", ") || "Owner unknown"));
      card.append(...group.evidence.map(citation));
    }
    if (report.tests?.candidates.length) {
      card.append(node("h3","Suggested tests · not run"));
      for (const test of report.tests.candidates) card.append(citation({...test,line:test.line || 1}));
    }
    if (!sample) card.append(button("Export scoped draft",async () => {
      const fresh = await call("export",args);
      if (!fresh) return;
      const a = node("a");
      a.href = URL.createObjectURL(new Blob([fresh.markdown],{type:"text/markdown"}));
      a.download="scoped-review.md";
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    }));
    results.append(card);
  };
}
async function show(tab) {
  clear();
  const data = await call("registry");
  if (!data) return;
  registry = data;
  if (!sample) {
    $("#login").hidden = true;
    $("#logout").hidden = false;
  }
  $("#workspace").hidden = false;
  $("#search").hidden = !registry.search;
  $("#scope").textContent = "Policy "+registry.version+" · "+(registry.environment || "Default environment")+
    " · "+registry.sync_status+(sample ? " · Synthetic Commerce data. Filter the registry by blocked to find the Warehouse decision." :
      " · Advisory view limited to your repository grants. No release approval.");
  for (const btn of document.querySelectorAll(".tabs button")) {
    btn.setAttribute("aria-pressed",String(tab===btn.id));
    if (sample && tab === btn.id) sample.setView(tab, btn.textContent);
  }
  if (tab==="registry") {
    list(registry.repositories,eventView,"Filter by repository, owner, domain or status");
    if (!sample) $("#screen").prepend(button("Download scoped baseline",async () => {
      const data = await call("baseline");
      if (!data) return;
      const a = node("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
      a.download="baseline.json";
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    }));
  }
  else if (tab==="timeline") {
    $("#screen").append(node("p","Operator-reported observations in this environment. Verify live exposure against the referenced telemetry."));
    if (sample) $("#screen").append(node("p","Sample incident · 21 September 2026 at 14:13 UTC"));
    const rows = registry.repositories.flatMap(r => r.observations.map(o => ({...r,...o})))
      .sort((a,b) => Date.parse(b.start)-Date.parse(a.start));
    list(rows,r => {
      const card = node("div","","panel");
      card.append(node("h2",r.name+" · "+r.artifact),node("p",r.start+" — "+r.end),
        node("p","Evidence · "+r.reference),node("p","Release pin · "+r.revision));
      return card;
    },"Filter by artifact, repository or reference",true);
  } else query(tab==="search");
}
if (!sample) $("#login").onsubmit = async e => {
  e.preventDefault();
  bearer = $("#token").value;
  $("#token").value = "";
  await show("registry");
};
for (const btn of document.querySelectorAll(".tabs button")) btn.onclick = () => show(btn.id);
if (sample) {
  const tabs = [...document.querySelectorAll(".tabs button")].map(btn => btn.id);
  show(tabs.includes(sample.initialView) ? sample.initialView : "registry");
}
