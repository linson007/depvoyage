"use strict";
const $ = (s) => document.querySelector(s),
  view = $("#view"),
  project = $("#project"),
  dialog = $("dialog");
const preview = window.commercePreview;
if (!preview && location.hash) {
  const [token, initial] = location.hash.slice(1).split(":");
  sessionStorage.token = token;
  if (initial) localStorage.project = initial;
  history.replaceState(null, "", "/");
}
let key = preview ? "demo" : localStorage.project || "demo",
  page = "home",
  info,
  serial = 0;
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const pages = {
  home: ["Overview", "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"],
  health: ["Repository health", "M3 12h5l3-8 4 16 3-8h4"],
  symbols: ["Symbols", "M8 5l-6 7 6 7m8-14 6 7-6 7M14 3l-4 18"],
  architecture: ["Architecture", "M3 4h6v6H3zM15 4h6v6h-6zM9 15h6v6H9zM6 10v2h12v-2M12 12v3"],
  files: ["Files", "M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h6"],
  services: ["Services", "M3 3h7v7H3zM14 14h7v7h-7zM6 10v7h8M14 6h6v4"],
  packages: ["Packages", "M3 6l9-4 9 4v12l-9 4-9-4zM3 6l9 5 9-5M12 11v11"],
  links: [
    "Dependency graph",
    "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4H6v4m6-4h6v4",
  ],
  review: ["Team review", "M5 3h14v18H5zM8 8h8M8 12h8M8 16h4"],
  compare: ["Compare branches", "M6 3v18m12-18v9q0 5-12 5M2 7l4-4 4 4m4 0 4-4 4 4"],
  impact: ["Impact analysis", "M13 2 4 14h7l-1 8 10-13h-8z"],
  api: ["API & events", "m8 6-6 6 6 6m8-12 6 6-6 6M14 3l-4 18"],
  traces: ["Incidents", "M2 12h5l3-9 4 18 3-9h5"],
  search: ["Code search", "M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0m-2 6 6 6"],
  repos: ["Workspaces", "M2 5h8l2 3h10v12H2zM2 11h20"],
  freshness: ["Hub & freshness", "M3 12h4l3-8 4 16 3-8h4"],
  tools: ["Integrations", "M9 4v4m6-4v4M6 8h12v3a6 6 0 0 1-12 0zM12 17v5"],
};
const icon = (id) =>
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' +
  pages[id][1] +
  '"/></svg>';
$("nav").innerHTML = Object.entries(pages)
  .filter(([id]) => !preview || preview.pages.includes(id))
  .map(
    ([id, [title]]) =>
      (id === "home"
        ? "<small>EXPLORE</small>"
        : id === "review" ? "<small>REVIEW</small>" : id === "repos"
          ? "<small>MANAGE</small>"
          : "") +
      '<button data-page="' +
      id +
      '">' +
      icon(id) +
      title +
      "</button>",
  )
  .join("");
const raw = (data) => "<pre>" + esc(JSON.stringify(data, null, 2)) + "</pre>";
const badge = (v, t = "") =>
  '<span class="badge ' + t + '">' + esc(v) + "</span>";
const panel = (title, body, action = "") =>
  '<section class="panel"><div class="row"><h2>' +
  esc(title) +
  "</h2>" +
  action +
  "</div>" +
  body +
  "</section>";
const jump = (id, label) =>
  '<button class="link" data-page="' + id + '">' + esc(label) + " →</button>";
const note = (s, w = "") =>
  '<div class="notice ' + w + '">' + esc(s) + "</div>";
const more = (r) =>
  "<details><summary>Full analysis · JSON</summary>" + raw(r) + "</details>";
const empty = () =>
  note(
    "No matches in this index. Try a shorter query or check the file coverage. " +
      info.coverage,
    "warn",
  );
const limited = (r) =>
  r.truncated
    ? note(
        "Partial results. Narrow the query and check the analysis limits.",
        "warn",
      )
    : "";
const prompt = (name, placeholder, value = "", required = true) =>
  '<input aria-label="' +
  esc(placeholder) +
  '" name="' +
  name +
  '" placeholder="' +
  esc(placeholder) +
  '" value="' +
  esc(value) +
  '" ' +
  (required ? "required" : "") +
  ">";
const form = (id, fields, title) =>
  '<form class="row" id="' +
  id +
  '">' +
  fields +
  '<button class="primary">' +
  title +
  "</button></form>";
function label(k) {
  if (k==="demo" || k==="shared") return k==="demo" ? "Commerce demo" : "Shared graph";
  const name=info.repos[k]?.split("/").pop();
  return Object.values(info.repos).filter(p=>p.split("/").pop()===name).length>1 ? info.repos[k] : name;
}
async function api(action, args = {}, value = "", repo = key) {
  if (preview) return preview.run(action, args, value);
  const res = await fetch("/api", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + sessionStorage.token,
    },
    body: JSON.stringify({ action, key: repo, args, value }),
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.error);
  return data;
}
const pretty = text => text.replaceAll("_"," ");
const nodeLabel = id => id.replace(/^([^:]+):/, (_,kind) => pretty(kind)+" · ");
const relation = name => ({py_calls:"Python call",py_receiver:"Python receiver",ts_calls:"TypeScript call",
  go_calls:"Go call",java_calls:"Java call",provided_by:"provided by"})[name] || pretty(name);
const owners = f => esc(f.owners.map(o=>o.replace(/^team:/,"")).join(", ") || (f.code === false ? "Metadata" : "No owner recorded")) +
  (f.owner_source ? " · "+esc(f.owner_source.replace("codeowners","CODEOWNERS")) : "");
const choices = (key, title, values, filters) =>
  `<select name="${key}" aria-label="${esc(title)}"><option value="">${esc(title)}</option>` +
  values.map(pair => {
    const [v,label] = Array.isArray(pair) ? pair : [pair,pair];
    return `<option value="${esc(v)}" ${filters[key]===v?"selected":""}>${esc(label)}</option>`;
  }).join("") + "</select>";
function facets(r,f,role=true) {
  return (role ? choices("role","All roles",r.roles,f) : "") +
    choices("language","All languages",r.languages,f) + choices("service","All services",r.services,f) +
    choices("owner","All owners",r.owners.map(o=>[o,o.replace(/^team:/,"")]),f);
}
const range = (r,offset) => badge(r.items.length ? `Showing ${offset+1}–${offset+r.items.length} of ${r.total}` : `Showing 0 of ${r.total}`);
const baskets = new Map(), positions = new Map();
function basket() {
  if (!baskets.has(key)) baskets.set(key,new Set());
  return baskets.get(key);
}
function addPath(path) {
  if (preview || !path || path.startsWith("@") || /[\r\n]/.test(path)) return "";
  const chosen = basket().has(path);
  return `<button data-pick="${esc(path)}" aria-pressed="${chosen}">${chosen?"Remove from review":"Add to review"}</button>`;
}
const fileActions = f => `<div class="actions"><button data-impact-file="${esc(f.path)}" data-digest="${esc(f.digest)}">File impact & tests</button> ${addPath(f.path)}</div>`;
function coverageBar() {
  const s = info.status.native, c = info.readiness;
  const compilers = [["typescript","TypeScript"],["java","Java"],["go","Go"]].filter(([,name])=>c.languages[name]);

  const time = s.last_completed_refresh, age = Math.floor((Date.now()-Date.parse(time))/60000);
  const stamp = preview ? "Commerce snapshot" : !time ? "Index age unknown" :
    age>=1440 ? Math.floor(age/1440)+"d ago" : age>=60 ? Math.floor(age/60)+"h ago" : Math.max(0,age)+"m ago";
  const problems = [
    s.parse_errors+" parse errors", s.unresolved_targets+" unresolved targets",
    (s.stale_repositories.length ? s.stale_repositories.length+(s.stale_repositories.length===25?"+":"")+" flagged stale" : info.repos[key] ? "Local snapshot · edits unchecked" : !Object.keys(s.revisions).length ? "Revision unavailable" : "No stale revisions flagged"),
    Object.keys(c.conflicts).length+" ambiguous names", s.truncated && "Status samples limited",
    s.skipped?.unsupported_files && s.skipped.unsupported_files+" unsupported",
    !s.source_search && "Source search off",
    ...Object.keys(c.missing).map(name=>name+" parser missing"),
    ...compilers.map(([k,name])=>name+(s[k+"_unresolved_calls"] ? " · "+s[k+"_unresolved_calls"].count+" compiler gaps" : " compiler off"))
  ].filter(Boolean);
  return `<div class="coverage row"><div><strong>${esc(stamp)}</strong> · ${s.files} indexed · ${esc(problems.join(" · "))}</div>
    <div class="actions"><button data-find>Find anything</button>
    ${!preview && key in info.repos ? '<button data-refresh="'+esc(key)+'">Reindex</button>' : key==="shared" ? jump("freshness","Check sync") : ""}
    ${preview ? "" : '<button data-basket hidden></button><button data-clear-basket hidden>Clear selection</button>'}</div></div>`;
}
function syncBasket() {
  if ($("[data-clear-basket]")) $("[data-clear-basket]").hidden = !basket().size;
  for (const b of document.querySelectorAll("[data-basket]")) {
    b.hidden = !basket().size;
    b.textContent = "Review selected ("+basket().size+")";
  }
  for (const b of document.querySelectorAll("[data-pick]")) {
    const selected = basket().has(b.dataset.pick);
    b.textContent = selected ? "Remove from review" : "Add to review";
    b.setAttribute("aria-pressed",String(selected));
  }
}
function edges(items) {
  return items.map(e => `<details><summary>${esc(nodeLabel(e.source))} → ${badge(relation(e.relation))} → ${esc(nodeLabel(e.target))}</summary>
    <p>${citation(e)} · ${esc(e.service || e.provider || "Indexed source")}</p>
    ${e.body ? "<pre>" + esc(e.body) + "</pre>" : "<p>No retained excerpt. Verify in the original source.</p>"}
    ${e.digest ? fileActions(e) : ""}${more(e)}</details>`).join("") || empty();
}
function graph(items, large = false, total = items.length) {
  const core = items.filter(e=>/^(handles|consumes|publishes|calls_)/.test(e.relation));
  const selected = (!large && core.length ? core : items).slice(0,large ? 20 : 10);
  if (!selected.length) return note("No connections in this selection. Check Files for parse errors or clear the filters.");
  const nodes = new Map(),
    lines = [];
  function add(id) {
    if (!nodes.has(id)) nodes.set(id, { id, rank: 0 });
    return nodes.get(id);
  }
  for (const e of selected) {
    let a = add(e.source),
      b = add(e.target);
    lines.push([a, b, e.relation]);
  }
  for (let i = 0; i < 5; i++)
    for (const [src,dst,rel] of lines) {
      // Place handlers after routes without reversing the indexed arrows.
      const [a,b] = ["handles","consumes","mentions"].includes(rel) ? [dst,src] : [src,dst];
      if (a !== b) b.rank = Math.min(5, Math.max(b.rank, a.rank + 1));
    }
  const columns = [
    ...new Set(Array.from(nodes.values(), (n) => n.rank)),
  ].sort();
  const groups = columns.map((col) =>
    [...nodes.values()].filter((n) => n.rank === col),
  );
  const vertical = matchMedia("(max-width: 600px)").matches;
  const w = vertical ? Math.max(...groups.map(g => g.length)) * 170 : columns.length * 186,
    h = vertical ? columns.length * 88 : Math.max(290, ...groups.map((g) => g.length * 96));
  groups.forEach((g, i) =>
    g.forEach((n, j) => {
      n.x = vertical ? ((j + 0.5) * w) / g.length : 93 + i * 186;
      n.y = vertical ? 44 + i * 88 : ((j + 0.5) * h) / g.length;
    }),
  );
  const links = lines
    .map(([a, b, rel]) => {
      const x = (a.x + b.x) / 2;
      const y = (a.y + b.y) / 2;
      const sign = vertical ? 0 : Math.sign(b.x - a.x);
      const dx = sign ? sign * 75 : 0,
        dy = sign ? 0 : Math.sign(b.y - a.y) * 30;
      const bend = vertical ? `${a.x} ${y} ${b.x} ${y}` : `${x} ${a.y + dy} ${x} ${b.y - dy}`;
      return `<path d="M${a.x + dx} ${a.y + dy} C${bend} ${b.x - dx} ${b.y - dy}" marker-end="url(#arrow)" stroke="#93a5c6" stroke-width="2" fill="none"><title>${esc(relation(rel))}</title></path>`;
    })
    .join("");
  const boxes = [...nodes.values()]
    .map(({ id, x, y }) => {
      const type = id.split(":")[0],
        color =
          {
            unresolved: "#b23426", topic: "#c88420",
            url: "#099c89",
            route: "#3886e6",
            http: "#3886e6",
          }[type] || "#7156dc";
      let name = id.slice(type.length + 1).replace(/^https?:\/\//, "");
      if (/^(python|typescript|java|go|javascript)$/.test(type))
        name = name.split(".").pop();
      return `<g transform="translate(${x - 75},${y - 30})" role="button" tabindex="0" data-node="${esc(id)}"><title>${esc(id)}</title><rect width="150" height="60" rx="10" stroke="${color}" fill="white"/><circle cx="15" cy="17" r="4" fill="${color}"/><text x="25" y="21" font-size="12" fill="${color}" font-weight="600">${esc(type.toUpperCase())}</text><text x="10" y="43" font-size="13" fill="#19233b" font-weight="550">${esc(name.length > 18 ? name.slice(0, 17) + "…" : name)}</text></g>`;
    })
    .join("");
  return `<div class="canvas ${large ? "large" : ""}"><svg viewBox="0 0 ${w} ${h}" aria-label="Dependency map"><defs><marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#8294b6"/></marker></defs>${links + boxes}</svg><div class="controls"><button data-zoom="1.3" aria-label="Zoom out">−</button> <button data-zoom="0">Fit</button> <button data-zoom="0.75" aria-label="Zoom in">+</button></div></div><div class="legend"><span><i class="blue"></i>Routes</span><span><i class="violet"></i>Code & other</span><span><i class="gold"></i>Topics</span><span><i></i>URLs</span> · Showing ${selected.length} of ${total} links · arrows follow the listed relation</div>`;
}
function wireGraph(container=document) {
  const svg = container.querySelector(".canvas svg");
  if (!svg) return;
  const initial = svg.getAttribute("viewBox"),
    v = svg.viewBox.baseVal;
  let start;
  svg.onpointerdown = (e) => {
    if (e.target.closest("[data-node]")) return;
    svg.setPointerCapture(e.pointerId);
    start = [e.clientX, e.clientY, v.x, v.y];
  };
  svg.onpointermove = (e) => {
    if (start) {
      const scale = svg.getScreenCTM().a;
      v.x = start[2] + (start[0] - e.clientX) / scale;
      v.y = start[3] + (start[1] - e.clientY) / scale;
    }
  };
  svg.onlostpointercapture = () => (start = null);
  container.querySelectorAll("[data-zoom]").forEach(
    (btn) =>
      (btn.onclick = () => {
        const f = Number(btn.dataset.zoom);
        if (!f) return svg.setAttribute("viewBox", initial);
        if (v.width * f < 80 || v.width * f > 20000) return;
        v.x += (v.width * (1 - f)) / 2;
        v.y += (v.height * (1 - f)) / 2;
        v.width *= f;
        v.height *= f;
      }),
  );
}
function setupGuide() {
  if (key === "shared") return panel("Shared graph", jump("review", pages.review[0]) + jump("freshness", "Check synchronization") + jump("services", "Explore services"));
  const hidden = localStorage["guide:" + key] === "done";
  const steps = hidden
    ? ""
    : '<ol><li>' +
      (key === "demo"
        ? jump("repos", "Add a local workspace") + " or run <code>depvoyage init</code> in your project."
        : jump("repos", "Refresh after edits") + " or keep <code>depvoyage refresh --watch</code> running in your project.") +
      "</li>" +
      "<li>" + jump("health","Review repository health") + " or " + jump("architecture","Explore the architecture") + "</li>" +
      "<li>" + jump("tools", "Copy your MCP configuration") +
      (key === "demo" ? " for this sample." : " or run <code>depvoyage connect</code> with claude, codex or cursor.") +
      " Reload the agent and ask it to run <code>index_status</code>.</li></ol>";
  return panel(
    hidden ? "Suggested questions" : "Get started",
    steps + (info.suggestions.length ? "" : empty()) + info.suggestions.map(([question, filter]) =>
      '<button class="link" data-filter="' + esc(filter) + '">' +
      esc(question) + " →</button>").join(" "),
    '<button class="link" id="guide">' + (hidden ? "Show setup" : "Dismiss setup") + "</button>",
  );
}
function skippedInputs({
  folders,
  unsupported_files: total,
  unsupported_files_by_extension: formats,
}) {
  const rows = (counts) =>
    Object.entries(counts)
      .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
      .map(
        ([name, count]) =>
          `<div class="list row"><span>${esc(name)}</span><b>${count.toLocaleString()}</b></div>`,
      )
      .join("");
  return (
    `<details open><summary>Skipped inputs · ${total.toLocaleString()} unsupported ${total === 1 ? "file" : "files"}</summary>` +
    (total
      ? formats
        ? `<p>Unsupported files by extension · no analysis for these formats. Include supported contracts such as OpenAPI, GraphQL or SQL and refresh.</p><div class="skip-counts">${rows(formats)}</div>`
        : "<p>Run a full workspace refresh to see counts by extension.</p>"
      : "") +
    (Object.keys(folders).length
      ? `<p>Skipped folders (contents excluded from file counts)</p>${rows(folders)}`
      : "") +
    "</details>"
  );
}

function overview(result, service) {
  const s = info.status.native,
    c = info.counts;
  const r = info.readiness;
  const metrics = [
    ["files", "Code incl. tests", r.code],
    ["services", "Code with owners", r.code ? Math.round(100*(r.code-r.unowned)/r.code)+"%" : "Unknown"],
    ["health", "Candidate tests", r.tests],
    ["files", "Unresolved targets", s.unresolved_targets],
  ];
  const kinds = [["HTTP",["handles","defines_operation"]],["gRPC",["declares_rpc","grpc_calls"]],
    ["Messaging",["publishes","consumes"]],["GraphQL",["resolves_field","uses_operation"]],
    ["Tables",["defines_table","reads_table","writes_table"]],["Packages",["depends_on"]],
    ["Schemas",["declares_field","declares_avro"]]];
  const contracts = kinds.map(([label,rels])=>[label,rels.reduce((sum,k)=>sum+(c[k]||0),0)])
    .filter(([,n])=>n).map(([k,n])=>badge(k+" · "+n)).join(" ");
  const cards = metrics
    .map(
      ([id, title, n]) =>
        `<button class="tile" data-page="${id}">${title}<strong>${n.toLocaleString()}</strong><span>${icon(id)}</span></button>`,
    )
    .join("");
  const health = [
    ["Parse errors", s.parse_errors, "errors"],
    ["Unresolved targets", r.edge_count ? s.unresolved_targets+" / "+r.edge_count+" edges · "+(100*s.unresolved_targets/r.edge_count).toFixed(1)+"%" : "No stored edges", "unresolved"],
    ...["typescript","java","go"].filter(k=>s[k+"_unresolved_calls"]).map(k=>[k+" compiler gaps",s[k+"_unresolved_calls"].count,"unresolved"]),
    ["Source search", s.source_search ? "Enabled" : "Disabled"],
  ]
    .map(
      ([l, n, status]) => status
        ? `<button class="list row" data-status="${status}">${l} ${badge(n, (typeof n==="string" ? s.unresolved_targets : n) ? "bad" : "")}</button>`
        : `<div class="list row">${l} ${badge(n)}</div>`,
    )
    .join("");
  return (
    (key === "demo"
      ? '<div class="notice row">Explore a sample order cancellation across three services.' +
        jump("impact", "Try impact analysis") +
        "</div>"
      : "") +
    (!preview ? `<div class="actions start-review"><button class="primary" data-page="review">${key in info.repos ? "Review my local changes" : "Pick a change"}</button>
      ${jump("files","Find a file")}${jump("symbols","Find a symbol")}${jump("services","Explore a service")}</div>` + setupGuide() : "") +
    '<div class="metrics">' +
    cards + '</div><p>Contract evidence · ' + (contracts || "None found. Check code references and file coverage.") +
    '</p><div class="grid">' +
    panel("Dependency map", graph(result.items,false,result.total) +
      "<p>Preview prioritizes HTTP and messaging links from the first 200 matches.</p>",
      '<div class="actions"><label class="map-choice">'+choices("service","All services",result.services,{service})+
      '</label><button class="link" data-map="'+esc(service)+'">Explore graph →</button></div>') +
    panel(
      "Index health",
      health +
        '<button class="list row" data-status="tests">Test files <span class="link">Browse tests →</span></button>' +
        "<p>Last indexed</p><b>" +
        esc(s.last_completed_refresh ? new Date(s.last_completed_refresh).toLocaleString() : "Unavailable") +
        "</b><p>" +
        esc(info.coverage) +
        "</p>" +
        "<p>"+esc(Object.entries(r.languages).map(([k,n])=>k+" · "+n).join(", ") || "No supported inputs detected. Check workspace selection.")+"</p>" +
        (s.parse_errors || ["TypeScript","Java","Go","Kotlin","JavaScript"].some(l=>r.languages[l]) ?
          "<details><summary>Check parser and compiler setup</summary><p>Check errors in Files. Install optional grammars with <code>uv tool install --force --python 3.13 'depvoyage[languages]'</code>, restart and refresh. For cross-file calls, build a separate index with <code>depvoyage --db analysis.sqlite index .</code> and applicable flags <code>--typescript</code>, <code>--java</code> or <code>--go</code>. Open with <code>depvoyage web --graph analysis.sqlite</code>.</p></details>" : "") +
        (s.skipped ? skippedInputs(s.skipped) : ""),jump("health","Review files"),
    ) +
    "</div>" +
    panel(
      "Indexed folders",
      info.folders
        .map(
          (f) =>
            `<button class="list row" data-folder="${esc(f.folder)}"><b>${esc(f.folder)}</b><span>${f.files} files　${badge(f.errors ? f.errors + " errors" : "No recorded errors", f.errors ? "bad" : "")}　→</span></button>`,
        )
        .join("") || empty(),
      counted(info.folders.length,"folder"),
    )
  );
}
const watching = new Map();

function jobControls(id, job) {
  if (id === key && $("#compare button")) {
    $("#compare button").disabled = !!job;
    $("#compare button").textContent = job ? "Waiting for refresh…" : "Compare revisions";
  }
  for (const button of document.querySelectorAll("[data-refresh],[data-remove]")) {
    if ((button.dataset.refresh || button.dataset.remove) !== id) continue;
    button.disabled = !!job;
    if (button.dataset.repo === undefined) continue;
    const repo = button.dataset.repo;
    const counts = job?.counts?.[repo];
    let text = "Reindex";
    if (job && (!job.targets?.length || job.targets.includes(repo))) {
      if (!counts || (!counts[0] && counts[1])) text = "Queued";
      else if (counts[0] < counts[1]) text = counts.join(" / ");
      else text = "Staged";
    }
    button.textContent = text;
  }
}

async function watchJob(id, openAfter = null, startArgs = null) {
  if (watching.has(id)) return;
  const box = document.createElement("div");
  box.className = "job";
  $("#jobs").append(box);
  const pending = { targets: startArgs?.repos || [] };
  watching.set(id, pending);
  jobControls(id, pending);
  try {
    if (startArgs) await api("start", startArgs, "", id);
    while (true) {
      const job = await api("job", {}, "", id);
      if (job.state !== "running") {
        if (job.state !== "completed") throw Error(job.phase || "Refresh status unavailable.");
        if (openAfter === serial) await select(id);
        else if (page === "repos") await render(page);
        else if (key===id && ["home","files","health","links","symbols","architecture","packages","services"].includes(page))
          await render(page,currentFilter,currentOffset,currentDetail);
        else if (key===id) $(".coverage")?.insertAdjacentHTML("afterend",note("Refresh finished. Reopen this view to load the new snapshot."));
        return true;
      }
      watching.set(id, job);
      jobControls(id, job);
      const counts = job.total && ["Applying changes", "Parsing"].includes(job.phase)
        ? ` · ${job.done} / ${job.total}` : "";
      const name = job.root.split("/").pop();
      const target = job.targets.length ? " / " + job.targets.join(", ") : "";
      box.innerHTML = `<div class="row"><div><b>${esc(name + target)}</b> · ${esc(job.phase + counts)}</div>
        <button data-cancel="${id}" data-job="${job.id}" ${job.cancelling || job.phase === "Committing" ? "disabled" : ""}>${job.cancelling ? "Cancelling…" : "Cancel"}</button></div>
        <progress aria-label="Indexing progress" ${counts ? `value="${job.done}" max="${job.total}"` : ""}></progress>`;
      await new Promise((resolve) => setTimeout(resolve, 750));
    }
  } catch (err) {
    fail(err);
  } finally {
    box.remove();
    watching.delete(id);
    jobControls(id, null);
  }
}

function followJobs() {
  for (const [id, job] of watching) jobControls(id, job);
  if (info.job?.state === "running") watchJob(key);
  for (const [id, details] of Object.entries(info.workspaces || {})) {
    if (details.job?.state === "running") watchJob(id);
  }
}

function worktreeRows(id, name, group) {
  if (!group) return "";
  const entries = Object.entries(group.members);
  return `<div class="worktrees">${entries.map(([path, item]) => {
    const current = path === group.active;
    const branch = item.branch || (item.commit ? "Detached HEAD" : "Branch unavailable");
    const revision = item.commit ? ` · <code title="${esc(item.commit)}">${esc(item.commit.slice(0, 10))}</code>` : "";
    const pathLabel = entries.length > 1 || path !== name ? `<strong>${esc(path)}</strong> · ` : "";
    const action = current
      ? (entries.length > 1 ? badge("Active", "good") : "")
      : `${badge("Excluded")} <button data-refresh="${id}" data-group="${esc(name)}" data-tree="${esc(path)}">Use this worktree</button>`;
    return `<div class="row"><span>${pathLabel}${esc(branch)}${revision}</span><span>${action}</span></div>`;
  }).join("")}</div>`;
}

function checkoutList(id) {
  const { unavailable, repositories, indexed, times, worktrees } = info.workspaces[id];
  if (unavailable) return note("Index unavailable. Try reindexing this workspace.", "warn");
  if (!repositories) return "<p>Reindex this workspace to see its Git repositories.</p>";
  const entries = Object.entries(repositories);
  const groups = new Map(Object.entries(worktrees || {}).map(([name, group]) => [group.active, [name, group]]));
  const stamp = indexed ? "<p>Last full refresh " + esc(new Date(indexed).toLocaleString()) + "</p>" : "";
  if (!entries.length) return stamp + "<p>No Git checkouts in the indexed selection. See Overview for indexed folders.</p>";
  const guide = !groups.size
    ? "<p>Reindex all to group linked worktrees.</p>"
    : [...groups.values()].some(([, group]) => Object.keys(group.members).length > 1)
      ? "<p>Only the active worktree contributes to the graph. Switching refreshes the whole workspace and leaves Git files unchanged.</p>" : "";
  return stamp + guide + `<details open><summary>${entries.length} Git ${entries.length === 1 ? "repository" : "repositories"}</summary>
    <div class="checkouts">${entries.map(([path, { files, errors }]) => {
      const [name, group] = groups.get(path) || [path];
      const status = errors
        ? badge(errors + (errors === 1 ? " error" : " errors"), "bad")
        : files ? badge("Indexed", "good") : badge("No supported files");
      return `<div class="row list"><div><b>${esc(name === "." ? label(id) + " (root)" : name)}</b>
        ${times?.[path] ? `<p>Last indexed ${esc(new Date(times[path]).toLocaleString())}</p>` : ""}</div>
        <span>${esc(files)} ${files === 1 ? "file" : "files"}　${status}
          <button data-refresh="${id}" data-repo="${esc(path)}" aria-label="Reindex ${esc(path)}">Reindex</button></span>${worktreeRows(id, name, group)}</div>`;
    }).join("")}</div></details>`;
}
function workspaces() {
  return (
    panel(
      "Add a local workspace",
      "<p>Enter a project folder or the parent of several checkouts for cross-repository analysis. Indexing stores searchable source and excerpts privately on this computer. Only add trusted folders.</p>" +
        "<p>Git only includes the checkout itself or the immediate Git checkouts under a parent. Full refreshes discover new checkouts. For a fixed selection use <code>depvoyage init --only</code>.</p>" +
        form("add", prompt("path", "~/projects/my-service") +
          '<select name="scope" aria-label="Index scope"><option value="saved">Saved scope or all supported files</option><option value="git">Git checkouts only</option></select>', "Add & index"),
    ) +
    panel(
      "Your workspaces",
      Object.entries(info.repos)
        .map(
          ([id, path]) =>
            `<div class="list"><div class="row"><div><b>${esc(label(id))}</b> ${id === key ? badge("Current workspace", "good") : ""}<p>${esc(path)}</p>
            ${info.workspaces[id].index ? `<small>Private index · ${esc(info.workspaces[id].index)} · ${(info.workspaces[id].bytes/1048576).toFixed(1)} MiB excluding journal</small>` : ""}
            </div><div><button data-open="${id}">Open</button>
              ${["files","compare","review","tools"].map(view=>`<button class="link" data-workspace="${id}" data-view="${view}">${esc(pages[view][0])}</button>`).join("")} <button data-refresh="${id}">Reindex all</button> <button data-remove="${id}">Remove</button></div></div>${checkoutList(id)}</div>`,
        )
        .join("") ||
        "<p>Start with the commerce demo or add your first local folder above.</p>",
    ) +
    panel(
      "Setup guide",
      "<p>For pipx, run <code>pipx inject depvoyage 'depvoyage[languages]'</code>. In a virtual environment use <code>python -m pip install 'depvoyage[languages]'</code>. Restart the dashboard and refresh.</p><p>1. Add a folder, then check Index health for parser errors.</p><p>2. Select a node on the graph to see the source of a connection.</p><p>3. Reindex after edits. The dashboard reads the latest saved index for each query.</p><p>For Java, Kotlin, JavaScript, TypeScript, Go and YAML, install the language extra. Stop the old dashboard first and run these commands in your project.</p><pre>uv tool install --force --python 3.13 'depvoyage[languages]'\ndepvoyage refresh\ndepvoyage web</pre>",
    )
  );
}
function tools() {
  return (
    panel("Offline exports","<p>Import trusted Graphify or Repowise JSON up to 128 MiB. Exports can contain private source and paths. Readers with access to both files may see the link. Revision matching is automatic when available. Attest only after independently checking identical inputs when revisions are missing.</p><p>Stale links are excluded. Regenerate from the current snapshot. Keep the original JSON to restore an export by importing it again.</p>") +
    ["Graphify", "Repowise"]
      .map((name) => {
        const provider = name.toLowerCase(),
          status = info.status.exports[provider];
        return panel(
          name,
          (status
            ? "<p>" +
              badge(status.active + " active", "good") +
              " " +
              badge(status.stale + " stale", status.stale ? "bad" : "") +
              " " +
              badge(status.attested + " attested") +
              "</p>"
            : "<p>No active export in this index.</p>") +
            (info.artifacts || []).filter(a=>a.provider===provider).map(a=>`<div class="list">
              <p>${esc(a.imported)} · ${a.links} links · ${esc(a.revision || "No revision")} → ${esc(a.peer_revision || "No peer revision")}</p>
              <small>Artifact SHA-256 · ${esc(a.artifact)}</small>
              <button data-remove-export="${provider}" data-artifact="${esc(a.artifact)}">Remove entire ${name} export</button></div>`).join("") +
            (key === "demo" || key === "shared"
              ? jump("repos", "Add a local workspace to import exports")
              : form(
                  provider,
                  '<label><input type="checkbox" name="attest"> I verified this export matches these indexed files.</label>' +
                    prompt(
                      "path",
                      provider === "graphify"
                        ? "Path to graph.json"
                        : "Path to contracts.json",
                    ),
                  "Preview import",
                )),
        );
      })
      .join("") +
    panel(
      "MCP server",
      "<p>Copy this configuration into your coding agent. The stdio server starts when the agent connects. This grants read access to the whole selected index. Keep private paths out of shared settings. Check the executable and database paths on the client machine, then run index_status after connecting.</p>" +
        raw({ mcpServers: { depvoyage: info.mcp } }) +
        '<button id="copy">Copy configuration</button>' +
        `<p>Compact mode offers 10 common tools with the same index access. Use a gateway for folder grants.</p>
        <details><summary>Compact tools</summary><p>${esc(info.compact.join(", "))}</p></details>
        <button data-copy="${esc(JSON.stringify({mcpServers:{depvoyage:{...info.mcp,args:[...info.mcp.args,"--compact"]}}}, null, 2))}">Copy compact configuration</button>`,
    )
  );
}
function pager(offset, next, size) {
  const button = (pos, title) => `<button data-offset="${pos}">${title}</button>`;
  return '<div class="row">' +
    (offset ? button(Math.max(0, offset - size), "← Previous") : "") +
    (next != null ? button(next, "Next →") : "") + "</div>";
}

function fileButton(file, title, line = 1) {
  return `<button class="link" data-file="${esc(file.path)}" data-digest="${esc(file.digest)}" data-line="${line}">${esc(title)}</button>`;
}

function citation(item) {
  const label = item.path + ":" + item.line;
  return item.digest && item.line > 0 && !item.path.startsWith("@")
    ? fileButton(item, label, item.line) : esc(label);
}

function numberedLines(lines, start, target) {
  return "<pre>" + lines.map((text, i) => {
    const n = start + i;
    const row = String(n).padStart(4) + "  " + esc(text);
    return n === target ? "<mark>" + row + "</mark>" : row;
  }).join("\n") + "</pre>";
}

function testBadge(file) {
  return file.test ? badge("Test file", "test-file") : file.test_support ? badge("Test support") : "";
}

function testDetails(file) {
  if (!file.test_reason) return "";
  const methods = file.test_methods || [];
  const rows = methods.map(m =>
    `<div class="list">${badge("@" + m.annotation)} ${file.source_available ? fileButton(file, m.name + "() · line " + m.line, m.line) : esc(m.name) + "() · line " + m.line}</div>`
  ).join("");
  return `<section class="test-details">${testBadge(file)} ${esc(file.test_reason)}
    ${rows}${file.more_test_methods ? "<p>First 20 methods shown.</p>" : ""}
    ${file.test ? "<p>Identified from the index. No tests were run.</p>" : ""}</section>`;
}

function filesPage(data, filters, offset) {
  const options = [["tests","Test files"], ["test_support","Java test support"],["unowned","Unowned code"],
    ["errors","Parse errors"],["unresolved","Unresolved calls"],["history","Git history"],["source","Retained source"],["metadata","No source"]];
  if (key in info.repos) options.push(["changed","Local Git changes"]);
  const controls = form("files",prompt("query","Filter paths",filters.query,false) +
    choices("status","All statuses",options,filters) + choices("folder","All folders", [...new Set([...info.folders.map(f=>f.folder),...data.folders,filters.folder].filter(Boolean))],filters) +
    facets(data,filters) + choices("sort","Code first",[["path","Path"],["service","Service"],["owner","Owner"],["risk","Gaps first"],["recent","Last commit"]],filters),"Filter");
  const rows = data.items.map(f => `<div class="pick-row">
    <button class="list row file-row" data-file="${esc(f.path)}" data-digest="${esc(f.digest)}">
      <span>${testBadge(f)} <b>${esc(f.path)}</b><small>${esc(f.role+" · "+f.language+" · "+f.service)} · ${owners(f)}</small></span>
      <span>${f.error ? badge("Parse error","bad") : ""} ${f.unresolved>f.compiler_gaps ? badge((f.unresolved-f.compiler_gaps)+" unresolved targets","warn") : ""}
      ${f.compiler_gaps ? badge(f.compiler_gaps+" compiler gaps","warn") : ""}
      ${/\.(ts|java|go)$/.test(f.path) && !info.status.native.enabled_compilers.includes(f.path.slice(f.path.lastIndexOf("."))) ? badge("Compiler off") : ""}
      ${badge(f.source_available ? "Source" : "Metadata only")} →</span></button>${addPath(f.path)}</div>`).join("");
  const hint = filters.status==="changed" ? "<p>Indexed paths in Git status. Refresh for new content. Team review also lists unindexed changes.</p>" :
    filters.status==="test_support" ? "<p>Java test folders without a recognized test method or test filename. Check fixtures and missed tests.</p>" : "";
  return panel("Indexed files", controls + hint + (data.warning ? note(data.warning,"warn") : "") +
    (rows || note("No matching indexed files. Reset filters or refresh with the required folder selected.")) +
    pager(offset,data.next_offset,25),range(data,offset)+jump("files","Reset"));
}

const counted = (n, label) => n + " " + label + (n === 1 ? "" : "s");

function traceTime(at) {
  const time = new Date(at / 1e6).toISOString();
  return `<time datetime="${time}">${time.replace("T", " ").replace("Z", " UTC")}</time>`;
}

function incidentList() {
  const traces = info.traces.slice(0, 100);
  if (!traces.length) {
    const setup = key === "shared"
      ? "Import request telemetry on the system that builds this graph, then refresh its index."
      : "To investigate your own requests, add normalized .incident.jsonl telemetry to an indexed folder and reindex.";
    return panel("No request traces in this workspace", `<p>${setup}</p>` +
      '<p>Choose Commerce demo from the workspace menu to investigate a sample timeout. Each line of a normalized telemetry file contains one record.</p><pre>{"kind":"span","service":"shop","environment":"dev","trace":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","span":"1111111111111111","at":1790000000100000000,"error":true}</pre>');
  }
  return panel("Recent request traces",
    (key === "demo" ? "<p>Try the Commerce sample. An order cancellation hit a warehouse timeout in staging.</p>" : "") +
    (info.traces.length > 100 ? "<p>Showing the 100 most recent of "+traces[0].total+" traces.</p>" : "") +
    '<label>Filter recent traces <input id="trace-filter" type="search" placeholder="ID, environment, service, HTTP code or error"></label>' +
    traces.map((t, i) => `<button class="list row trace-choice" data-trace="${i}" aria-pressed="false">
      <span>${badge(t.environment)} <code>${esc(t.trace)}</code>
        <small>${esc(t.services)} · ${counted(t.errors,"error")} ${esc(t.http || "")}</small><small>Last record ${traceTime(t.latest)} · ${counted(t.records, "trace record")}</small></span>
      <span>Inspect trace →</span></button>`).join(""));
}

function incidentResult(trace, environment, r) {
  const { status, findings, gaps } = r.analysis;
  const outcomes = {
    likely: "Likely failure",
    inconclusive: "Diagnosis inconclusive",
    conflicting_evidence: "Conflicting evidence",
    multiple_candidates: "Multiple possible failures",
    no_observed_failure: "No failure recorded",
  };
  const gapLabels = {
    truncated_evidence: "The analysis reached its evidence limit.",
    missing_parents: "Some parent operations are missing from the trace.",
    disconnected_roots: "The trace contains multiple disconnected starting operations.",
    unmarked_error_details: "Some operations report error details without an error status.",
    unmarked_ancestor: "An upstream operation has no explicit error status.",
    later_success: "A later attempt reported success.",
    ambiguous_resends: "The outcome of a retry is unclear.",
  };
  const kinds = { span: "Operation (span)", log: "Log", metric: "Metric", kubernetes: "Kubernetes warning", alert: "Alert" };
  const source = f=>`${citation(f)} ${addPath(f.path)}`;
  const event = i=>`<a href="#event-${i}">#${i+1} ${esc(r.evidence[i].service)}</a>`;
  const spans = r.evidence.map((fact,i)=>({fact,i})).filter(e=>e.fact.kind==="span").sort((a,b)=>a.fact.at-b.fact.at);
  const tree = spans.map(({fact,i})=>{
    const parent=spans.find(e=>e.fact.span===fact.parent);
    return `<li>${event(i)} ${fact.error?badge("Error","bad"):""} ${parent ? "child of "+event(parent.i) : fact.parent?"Parent missing":"Root"}
      ${fact.end ? " · "+((fact.end-fact.at)/1e6).toFixed(2)+" ms" : ""}${fact.resend ? " · resend "+fact.resend : ""}</li>`;
  }).join("");
  const retries = r.analysis.http_resends.map(g=>`<p>HTTP attempts · ${g.attempts.map(event).join(" → ")} · ${esc(g.outcome.replaceAll("_"," "))}</p>`).join("");
  const forks = r.analysis.failure_branches.map(g=>`<p>Failure branches from ${event(g.parent)} · ${g.children.map(event).join(", ")}</p>`).join("");
  const timeline = r.evidence.map((fact, i) => ({ fact, i })).sort((a, b) => a.fact.at - b.fact.at)
    .map(({ fact, i }) => {
      const signals = [fact.error && "Error recorded", fact.http_status && `HTTP ${fact.http_status}`,
        fact.failure?.replaceAll("_", " "), fact.signal].filter(Boolean);
      return `<li id="event-${i}" class="list"><div class="row"><strong>#${i+1} ${esc(fact.service)} · ${esc(kinds[fact.kind])}</strong>
        ${traceTime(fact.at)}</div>
        ${fact.span ? `<small>Span ${esc(fact.span)}${fact.parent ? " · parent "+esc(fact.parent) : ""}${fact.end ? " · "+((fact.end-fact.at)/1e6).toFixed(2)+" ms" : ""}</small>` : ""}
        ${fact.revision ? `<small>Deployed ${esc(fact.revision)}</small>` : ""}
        ${fact.path && fact.line ? citation(fact) : ""}
        ${!fact.trace ? badge("Nearby context") : ""}
        ${r.candidates.includes(i) ? badge("Possible failure origin", "bad") : ""}
        ${signals.length ? `<p>${esc(signals.join(" · "))}</p>` : ""}
        ${fact.url ? `<p><code>${esc(fact.url)}</code></p>` : ""}</li>`;
    }).join("");
  const callerLinks = r.reconciliation.filter(link => link.callers.length);
  return panel("Trace investigation",
    `<p>${badge(environment)} Trace <code>${esc(trace)}</code></p>
    <h3>${esc(outcomes[status] || "Diagnosis")}</h3>` +
    (gaps.length ? `<ul class="trace-gaps">${gaps.map(gap => `<li>${esc(gapLabels[gap] || gap)}</li>`).join("")}</ul>` : "") +
    (findings.length ? findings.map(f => `<div class="trace-finding"><strong>${esc(f.service)} · ${esc(f.cause?.replaceAll("_", " ") || "Cause uncertain")}</strong>
      <p>${esc(f.explanation)}</p><p><strong>What to check next</strong><br>
      ${esc(f.next_check)}</p>
      <p>Failure path · ${f.ancestry.map(event).join(" ← ")}</p>
      ${f.sources.map(s=>`<div class="list">${badge(s.kind.replaceAll("_"," "))} ${badge("Deployment "+s.deployment,s.deployment==="mismatch"?"bad":"")}
        ${s.key ? `<p>${esc(s.key)} = ${esc(s.value)}</p>` : ""} ${source(s)}
        ${s.indexed_revision ? `<small>Indexed ${esc(s.indexed_revision)}${s.changed_from ? " · changed from "+esc(s.changed_from) : ""}</small>` : ""}</div>`).join("")}
      ${f.prior_failures.map(p=>`<p>Prior failure · ${traceTime(p.at)} · ${esc(p.trace)} ${citation(p)}</p>`).join("")}</div>`).join("") :
      "<p>The indexed operations for this request have no explicit error status.</p>") +
    retries + forks + `<details><summary>Span relationships · ${spans.length}</summary><ul>${tree}</ul></details><h3>Recorded evidence</h3><p>Events are ordered by time. Nearby context comes from the same service and environment within 60 seconds of the service’s trace interval.</p>
    <ol class="trace-events">${timeline}</ol><h3>Possible callers in source</h3>` +
    (callerLinks.length ? "<p>These indexed call sites match URLs in the evidence. Verify the deployed revision and caller before attributing the failure.</p>" +
      callerLinks.map(link => `<div class="list"><code>${esc(link.url)}</code>
        <ul>${link.callers.map(f => `<li>${source(f)} · ${esc(f.context?.function || f.source)}
          ${(f.context?.definitions || []).map(([name,line])=>fileButton(f,"Definition · "+name+":"+line,line)).join(" ")}
          ${(f.context?.controls || []).map(([line,branch])=>fileButton(f,"Branch · "+branch+":"+line,line)).join(" ")}</li>`).join("")}</ul></div>`).join("") :
      "<p>No indexed call sites matched the URLs in the evidence.</p>") + (preview ? "" : exportPanel(r)+(key in info.repos ? jump("compare","Compare deployed revisions") : "")) + more(r));
}

function testList(tests, live = true) {
  if (!tests) return "";
  return `<h3>Suggested tests · ${tests.candidates.length}${tests.truncated ? "+" : ""}</h3>
    ${tests.candidates.map(t => `<div class="list">${live ? fileButton(t, t.path, t.line) : esc(t.path)}
    ${badge(t.reason.replaceAll("_"," "))} ${t.error ? badge("Parse error", "bad") : ""}</div>`).join("") || "<p>No matching tests found. Check the service test suite.</p>"}
    <p>Suggestions only. No tests were run.</p>${live ? '<button class="link" data-status="tests">Browse all test files →</button>' : ""}`;
}

function symbolRows(r) {
  return r.items.map(s => `<div class="list"><div class="row"><div>${badge(s.kind)} <b>${esc(s.name)}</b> ${testBadge(s)}
    ${s.header ? "<br><code>"+esc(s.header)+"</code>" : ""}<br>${fileButton(s,s.path+":"+s.line,s.line)}
    ${s.language ? "<small>"+esc(s.language+" · "+s.service)+" · "+owners(s)+"</small>" : ""}</div>
    <div>${s.incoming!=null && s.candidates.length ? badge(s.incoming+" incoming · "+s.outgoing+" outgoing call sites") : ""}
    ${s.candidates.length===6 ? badge("First 6 candidates") : ""}${s.candidates.map((n,i)=>`<button data-node="${esc(n)}">${s.candidates.length>1 ? esc("Candidate "+(i+1)+" · "+n.slice(n.indexOf(":")+1).split(".").slice(-2).join(".")) : "Inspect calls"} →</button> <button data-node-impact="${esc(n)}">Symbol impact${s.candidates.length>1?" "+(i+1):""}</button>`).join("") || badge("Source only")}</div></div>
    ${s.language ? fileActions(s)+`<button class="link" data-copy="${esc(s.path+":"+s.line)}">Copy reference</button>` : ""}</div>`).join("");
}

function reportTabs(options, selected) {
  return '<div class="row tabs">' + Object.entries(options).map(([id, label]) =>
    `<button data-section="${id}" aria-pressed="${id === selected}">${label}</button>`).join("") + "</div>";
}

function healthPage(r,section,f,offset) {
  const c = info.readiness;
  const metrics = [["Code incl. tests",c.code],["Parse errors",info.status.native.parse_errors],
    ["Unowned code",c.unowned],["Test files",c.tests]];
  const titles = {health:"Review queue",debt:"Technical debt",changes:"Git activity"};
  const statuses = section==="changes" ? ["errors","unresolved","unowned","test_support"] :
    ["errors","unresolved","unowned","maintenance","drift","hotspot","test_gap","test_support"];
  const ignored = changedPaths(f.ignored || "");
  const controls = prompt("query","Filter paths",f.query,false) + facets(r,f) +
    choices("status","All signals",statuses.map(k=>[k,pretty(k)+" · "+(r.counts[k]||0)]),f) +
    choices("sort","Default order",[["risk","Gaps first"],["service","Service"],["owner","Owner"],["recent","Last commit"],["history","Most commits"],["path","Path"]],f) +
    (section==="changes" ? `<label>Changed since <input type="date" name="since" value="${esc(f.since)}"></label>` :
     preview ? "" : `<label>Function lines <input type="number" name="lines" min="1" value="${esc(f.lines || 60)}"></label>
       <label>Control blocks <input type="number" name="blocks" min="1" value="${esc(f.blocks || 10)}"></label>
       <input type="hidden" name="ignored" value="${esc(f.ignored||"")}">`);
  const rows = r.items.map(i=>`<div class="list"><div class="row"><div>${fileButton(i,i.path)}<small>${esc(i.service)} · ${owners(i)}</small></div>
    <div>${i.error ? badge("Parse error","bad") : ""} ${i.unresolved>i.compiler_gaps ? badge((i.unresolved-i.compiler_gaps)+" unresolved targets","warn") : ""} ${i.compiler_gaps ? badge(i.compiler_gaps+" compiler gaps","warn") : ""}
    ${testBadge(i)} ${i.commits ? badge(counted(i.commits,"commit")+" · "+i.last_change) : ""}
    ${i.hotspot ? badge("Hotspot","warn") : ""}${i.test_gap ? badge("No service tests found","warn") : ""}</div></div>
    ${i.findings.map(v=>`<div>${badge(v.kind,"warn")} ${fileButton(i,v.reason+" · L"+v.line,v.line)}</div>`).join("")}
    ${fileActions(i)}
    ${!preview && i.findings.length ? `<button class="link" data-ignore="${esc(i.path)}">Hide maintenance findings for this file</button>` : ""}</div>`).join("");
  const tiles = metrics.map(([name,n]) => name==="Test files"
    ? `<button class="tile" data-status="tests">${name} →<strong>${n}</strong></button>`
    : `<div class="tile">${name}<strong>${n}</strong></div>`).join("");
  const groups = c.groups.map(g=>`<button class="row list" data-area="${esc(g.service)}">${esc(g.service)} · ${esc(g.root)}
    <span>${g.code} code · ${g.unowned} unowned · ${g.tests} tests · ${g.errors} errors</span></button>`).join("");
  const dates = r.history_start ? " Earliest recorded date "+new Date(r.history_start*1000).toISOString().slice(0,10)+"." : "";
  return '<div class="metrics">'+tiles+'</div><details><summary>By service · '+(r.files-c.code)+' other inputs</summary>'+groups+"</details>" +
    (r.counts.test_support ? '<button class="link" data-status="test_support">Review Java test support files →</button>' : "") +
    reportTabs(titles,section) + panel(titles[section],
    (section==="changes" ? "" : "<p>Check functions at either threshold (defaults of 60 lines or 10 blocks), identical files with a function of at least five lines and private Python helpers without indexed callers. Dynamic calls can be missed. Hotspots meet a threshold and have at least two commits. Test gaps flag changed code in services with no indexed tests. Drift means different declared ranges, which may overlap.</p>") +
    "<p>Up to 200 recent non-merge commits per repository, 20 per file, ending at the indexed revision. Shallow clones may have less."+dates+" Signal counts cover all inputs.</p>" +
    (ignored.length ? `<button data-ignore="">Restore hidden findings · ${ignored.length} files</button>` : "")+
    form("filter",controls,"Filter") + (rows || note(section==="changes" && !r.counts.history ? "No history available. Reindex a local Git checkout with commits." : "No matching signals. Clear filters or check file coverage.")) +
    pager(offset,r.next_offset,20), range(r,offset)+`<button class="link" data-section="${section}">Reset</button>`);
}

function peerLinks(peer) {
  return peer.links.map(l=>`<details><summary>${esc(nodeLabel(l.contract))}</summary>
    ${l.evidence.map(e=>fileButton(e,relation(e.relation)+" · "+e.path+":"+e.line,e.line)).join(" ")}</details>`).join("");
}
function architecturePage(r, section, query, offset) {
  const tabs = reportTabs({architecture:"Dependency map",services:"Services",folders:"Folders",files:"Files",guide:"Onboarding guide"}, section);
  const controls = form("filter",prompt("query","Find a "+r.level,query,false),"Find");
  const unit = u => `<button data-unit="${esc(u.root || u.name)}">${esc(u.name)}${u.mutual ? " ↔" : ""}<small>${counted(u.links.length,"link")}</small></button>${peerLinks(u)}`;
  const lane = (title, neighbors, total) => `<div><h3>${title} · ${total}</h3>${neighbors.map(unit).join("") || "<p>None indexed</p>"}</div>`;
  const contracts = u => u.contracts.map(c => `<div class="list">${badge(relation(c.relation))} ${fileButton(c,c.target+" · "+c.path+":"+c.line,c.line)}</div>`).join("");
  const summary = u => `<strong>${esc(u.name)}</strong><small>${owners(u)}</small>
    <p>${counted(u.files,"file")} · ${counted(u.tests,"test file")}</p>${fileButton(u,u.path)}
    ${r.level==="file" ? "" : `<button class="link" data-folder="${esc(u.root)}">Browse files →</button>`}${fileActions(u)}`;
  const first = r.items[0];
  const intro = panel(section==="guide" ? "Workspace guide" : "Explore by "+r.level,
    controls + range(r,offset) + `<p>${r.total} matches · ${r.links} links · ${r.clusters} connected groups across the workspace</p>${esc(r.scope)}`,
    (query ? `<button class="link" data-section="${section}">Clear filter</button>` : "") + (section==="guide" ? `<button data-copy="${esc(r.markdown)}">Copy all matches as Markdown</button>` : ""));
  if (!first) return tabs + intro + empty();
  if (section==="guide") return tabs + intro + r.items.map(u => panel(u.name,
    `<p>${owners(u)} · ${counted(u.files,"file")} · ${counted(u.tests,"test file")}</p>Start with ${fileButton(u,u.path)}
    <p>Used by ${esc(u.dependents.map(v=>v.name).join(", ") || "no indexed services")} · Uses ${esc(u.dependencies.map(v=>v.name).join(", ") || "no indexed services")}</p>${contracts(u)}`)).join("") + pager(offset,r.next_offset,20);
  return tabs + intro + panel("Group "+first.cluster+" · "+first.cluster_size+" connected units",
    (r.cycle?.length ? note("Dependency cycle with "+r.cycle.map(u=>u.name).join(", "),"warn") : "")+
    `<div class="lanes">${lane("Used by",first.dependents,first.incoming)}<div class="focus-unit">${summary(first)}</div>
    ${lane("Uses",first.dependencies,first.outgoing)}</div>` + contracts(first),`<button class="link" data-section="${section}">All units →</button>`) +
    panel("Browse units",r.items.map(i => `<button class="list row" data-unit="${esc(i.root || i.name)}"><b>${esc(i.name)}</b>
      <span>Group ${i.cluster} · ${i.incoming} incoming · ${i.outgoing} outgoing →</span></button>`).join("") + pager(offset,r.next_offset,20));
}

function comparePage() {
  const options = Object.entries(info.checkouts || {}).filter(([,g]) => g.active && g.members[g.active].commit)
    .map(([id,g]) => `<option value="${esc(id)}">${esc(g.active === "." ? label(key) : g.active)} · ${esc(g.members[g.active].branch || "detached")}</option>`).join("");
  if (!options) return note("Add or reindex a local Git checkout with commits to compare revisions.") + jump("repos","Manage workspaces");
  return panel("Compare committed changes", `<p>Use local branch names, HEAD or full commit IDs. Both revisions are indexed separately. Uncommitted edits are excluded.</p>` +
    form("compare",`<select aria-label="Repository" name="repository">${options}</select>` +
    '<label>Base<input name="base" list="branches" placeholder="Branch or commit" required></label>' +
    '<label>Head<input name="head" list="branches" value="HEAD" required></label>' +
    '<datalist id="branches"></datalist><label><input type="checkbox" name="merge"> Compare head to merge base</label>',"Compare revisions") +
    '<button class="link" id="swap">Swap base and head</button>');
}

async function loadBranches() {
  const select = $("#compare select");
  const list = $("#branches");
  const repository = select.value;
  list.replaceChildren();
  try {
    const data = await api("branches",{repository});
    if (select.value === repository) list.innerHTML = data.branches.map(name => `<option value="${esc(name)}"></option>`).join("");
  } catch {
    // Auto-completion is optional. Submitting checks the current revision.
  }
}

function comparison(r) {
  const pinned = (side, path, line = 1) => {
    const ref = Object.values(r[side+"_revisions"])[0];
    return `<button class="link" data-pinned="${esc(ref)}" data-source-path="${esc(path)}" data-line="${line || 1}">${side} · ${esc(path)}:${line || 1}</button>`;
  };
  const evidence = (side, rows) => rows.map(e=>`<p>${pinned(side,e.path,e.line)} ${esc(e.reason || e.relation || "")} ${addPath(r.prefix+e.path)}</p>`).join("");
  const locations = path => ["base","head"].filter(side=>r.file_status[path] !== (side==="base" ? "added" : "deleted"))
    .map(side=>pinned(side,path)).join(" ");
  const checks = r.missing_compatibility_checks.map(p=>`<p>Missing compatibility check · ${locations(p)}</p>`).join("");
  const issues = [r.parse_errors.length && r.parse_errors.length+" files with parse errors across revisions",
    r.missing_compatibility_checks.length && r.missing_compatibility_checks.length+" missing compatibility checks"].filter(Boolean);
  const sha = obj => esc(Object.values(obj).map(s=>s.slice(0,10)).join(", "));
  return panel("Change review",`<p>${sha(r.base_revisions)} → ${sha(r.head_revisions)} · Suggested reviewers · ${esc(r.reviewers.join(", ") || "No owners found")}</p>
    ${issues.length ? note(issues.join(" · "),"warn") : ""}
    ${r.changed_parse_errors.length ? note("Unparsed changes · "+r.changed_parse_errors.join(", "),"bad") : ""}
    <p>${preview ? "" : '<button data-start-comparison>Start review from changed files</button>'}</p><p>Source opens a retained excerpt from the selected commit. Team review uses the current workspace index. Check for differences before sharing.</p>
    <details open><summary>${counted(r.changed.length,"changed indexed file")}</summary>${r.changed.map(p=>`<div class="list">${badge(r.file_status[p])} ${r.diff[p] ? esc("+"+r.diff[p].added+" / −"+r.diff[p].removed) : ""} ${locations(p)} ${addPath(r.prefix+p)}</div>`).join("")}</details>
    ${checks}
    ${r.external_checks.map(c=>`<p>${esc(c.tool)} · ${c.compatible ? "Compatible" : "Check compatibility"} ${locations(c.path)}</p>`).join("")}
    ${r.check_errors.length ? note("Compatibility check errors · "+r.check_errors.length,"warn") : ""}
    <h3>Potential contract changes · ${r.candidates.length}</h3>
    ${r.candidates.slice(0,100).map(c=>`<div class="list">${badge(c.category.replaceAll("_"," "),"warn")} ${esc(c.source)} → ${esc(c.target)}
      <small>${pinned(c.side,c.path,c.line)} ${addPath(r.prefix+c.path)}</small></div>`).join("")}
    <p>${esc(r.scope)}${r.candidates.length>100 ? " Showing the first 100 candidates." : ""}</p>
    ${r.head_context.map(h=>`<h4>Head context · ${esc(r.candidates[h.candidate_index].category.replaceAll("_"," "))}</h4>
      <p>${esc(h.scope)}${h.truncated?" First eight locations.":""}</p>${evidence("head",h.locations)}`).join("")}
    ${Object.entries(r.impact).map(([side,i]) => `<h3>${side==="base" ? "Base" : "Head"} impact</h3>
      <p>Changed services · ${esc(i.changed_services.join(", "))}</p>
      ${i.search_incomplete.length ? note(i.search_incomplete.join(", "),"warn") : ""}
      ${counted(i.totals.own_service_files,"local file")} · ${counted(i.totals.services,"other service")} · ${counted(i.totals.teams,"team")}
      ${i.groups.map(g=>`<div class="list">${esc(g.service)} · ${owners(g)}${evidence(side,g.evidence)}</div>`).join("")}
      ${evidence(side,i.own_service_evidence)}
      <h4>Suggested tests · ${i.tests?.candidates.length || 0}</h4>${evidence(side,i.tests?.candidates || [])}`).join("")}${exportPanel(r)}${more(r)}`);
}


function impactForm() {
  const demo = key === "demo";
  return panel("Choose a starting point", `
    <div class="impact-modes" role="group" aria-label="How to analyze impact">
      <button type="button" aria-pressed="true" aria-controls="impact-proposal" data-impact-mode="proposal">Describe a change</button>
      <button type="button" aria-pressed="false" aria-controls="impact-files" data-impact-mode="files">Check changed files</button>
    </div>
    <form id="impact-proposal" class="impact-form">
      <p>${preview ? "Change the sample order conditions to see which partner policies apply." :
        "Start with a business requirement to find matching capabilities and check partner policies."}</p>
      <label for="impact-requirement">Business requirement</label>
      ${!preview && !info.capabilities.length ? `<p>No capabilities declared. Check changed files below or add a line to <code>rules.depvoyage.jsonl</code> and reindex.</p>
        <pre>{"source":"capability:order cancellation","relation":"implements","target":"route:POST /v1/orders/cancel"}</pre>` : ""}
      <datalist id="capabilities">${info.capabilities.map(c=>`<option value="${esc(impactNode(c))}">${esc(c)}</option>`).join("")}</datalist>
      <input list="capabilities" id="impact-requirement" name="requirement" required value="${demo ? "Allow partial order cancellation" : ""}">
      <label for="impact-conditions">${preview ? "Order conditions" : "Conditions (optional)"}</label>
      <input id="impact-conditions" name="conditions" ${preview ? "" : 'aria-describedby="impact-conditions-hint"'}
        value="${demo ? "paid, before_dispatch" : ""}">
      ${preview ? "" : '<small id="impact-conditions-hint">Separate conditions with commas. Indexed examples · '+esc(info.conditions.join(", ") || "None found")+"</small>"}
      <button class="primary" type="submit">Analyze proposal</button>
    </form>
    <form id="impact-files" class="impact-form" hidden>
      <p>Find dependent services, owners and suggested tests from indexed file paths.</p>
      <label for="impact-paths">${preview ? "Sample changed files" : "Changed file paths"}</label>
      <textarea id="impact-paths" name="paths" rows="3" spellcheck="false" required
        ${preview ? "" : 'aria-describedby="impact-paths-hint"'}>${demo ? "orders/api.py" : ""}</textarea>
      ${preview ? "" : '<small id="impact-paths-hint">Enter up to 100 workspace-relative paths, one per line. The check uses the current index.</small>'}
      <div class="impact-actions">
        <button class="primary" type="submit">Analyze files</button>
        <button type="button" class="link" data-page="files">Browse indexed files →</button>
        ${preview ? "" : '<button type="button" id="use-basket">Use review selection</button>'}
        ${!preview && key !== "shared" && !demo ?
          '<button type="button" id="impact-changes">Use local changes</button> <button type="button" class="link" data-page="compare">Compare committed changes →</button>' : ""}
      </div>
    </form>
    ${preview ? "" : "<p>For provider-specific analysis or field changes, use the CLI or MCP tools. A blocked proposal conflicts with a declared policy. Confirm unknown support with the owner.</p>"}
    <p id="impact-status" role="status"></p>
    <p id="impact-error" role="alert"></p>`);
}

const editImpact = label => `<button class="link" type="button" data-impact-edit>${label}</button>`;
const impactNode = value => value.replace(/^(alias|capability|url|rule|team):/, "");
const impactCitations = facts => facts.length ? `<ul class="impact-citations">${facts.map(e => `<li>${citation(e)} ${addPath(e.path)}</li>`).join("")}</ul>` : "";

function proposalImpact(r) {
  const outcome = {blocked: "Blocked", needs_confirmation: "Needs confirmation", review_required: "Review required"};
  const policy = {
    blocked: ["Blocked", "bad"], conflict: ["Conflicting policies", "bad"],
    unknown: ["Needs confirmation", "warn"], expired: ["Policy expired", "warn"], declared_support: ["Declared support", ""],
  };
  const systems = [...r.blockers, ...r.external_systems.filter(d => !r.blockers.some(b => b.endpoint === d.endpoint))]
    .map(d => {
      const proofs = Object.entries(d.citations).flatMap(([kind, indices]) => indices.map(i => {
        const fact = r.evidence[i];
        const title = {blocks: "Blocking policy", supports: "Support policy", expired: "Expired policy"}[kind];
        return `<details class="impact-policy"><summary>${title} · ${esc(fact.path)}:${fact.line}</summary>
          <p>${citation(fact)} ${addPath(fact.path)}</p><pre>${esc(fact.untrusted_excerpt)}</pre></details>`;
      })).join("");
      const calls = r.evidence.filter(e => e.target === d.endpoint && e.relation.startsWith("calls_"));
      const owners = r.owners.filter(o => o.entity === d.endpoint).map(o => impactNode(o.owner));
      const rules = r.constraints.filter(c => c.endpoint === d.endpoint);
      return `<div class="list">
        <div class="row"><strong>${esc(impactNode(d.endpoint))}</strong>${badge(...policy[d.status])}</div>
        ${owners.length ? `<small>${esc(owners.join(", "))}</small>` : ""}
        ${rules.map(c => `<p>Recorded constraint: ${esc(impactNode(c.rule))} · ${citation(r.evidence[c.citation])} ${addPath(r.evidence[c.citation].path)}</p>`).join("")}
        ${proofs}${impactCitations(calls.slice(0, 3))}
      </div>`;
    }).join("");
  const coverage = [
    r.truncated && "The dependency search reached an analysis limit.",
    r.coverage.native.parse_errors && "Some indexed files could not be parsed.",
    r.coverage.native.stale_repositories?.length && "Some repository snapshots are stale.",
  ].filter(Boolean);
  return panel("Proposal impact",
    (r.matches.length ? `<p><strong>Matched capability</strong> · ${esc(r.matches.map(impactNode).join(", "))}</p>` :
      note("No indexed capability matched this requirement. Try the name of a capability declared in this workspace.", "warn")) +
    (r.alternatives.length ? `<p><strong>Other matches</strong> · ${esc(r.alternatives.map(impactNode).join(", "))}</p>` : "") +
    `<p><strong>Conditions checked</strong> · ${esc(r.conditions.join(", ") || "None supplied")}</p>` +
    (coverage.length ? note(coverage.join(" "), "warn") : "") +
    (r.matches.length ? `<h3>External systems</h3>
      ${systems || "<p>No external endpoints were reached in this analysis.</p>"}` : "") +
    (r.owners.length ? `<h3>Ownership</h3>${r.owners.map(o=>`<p>${esc(impactNode(o.entity))} · ${esc(impactNode(o.owner))} ${citation(r.evidence[o.citation])}</p>`).join("")}` : "") +
    `<details><summary>Index coverage · ${r.coverage.native.parse_errors} parse errors · ${r.coverage.native.unresolved_targets} unresolved targets</summary>
    ${r.coverage.native.skipped ? skippedInputs(r.coverage.native.skipped) : ""}</details>` +
    (r.actions.length || r.review_tasks.length ? `<details open><summary>Review checklist</summary><ul>
      ${r.actions.map(action => `<li>${esc(action.replace(" for url:", " for "))}</li>`).join("")}
      ${r.review_tasks.map(t => `<li>${esc(t.action)}${impactCitations(t.citations.map(i => r.evidence[i]))}</li>`).join("")}</ul></details>` : "") +
    (r.evidence.length ? `<details><summary>Dependency evidence · ${r.evidence.length}</summary>
      ${edges(r.evidence)}</details>` : "") +
    "<p>Review the cited evidence before acting. The index can miss dependencies and policies.</p>" + more(r),
    `<div class="impact-actions">${badge(r.matches.length ? outcome[r.assessment] : "No matching capability",
      r.blockers.length ? "bad" : "warn")}${editImpact("Edit proposal")}</div>`);
}

const fileImpactPageSize = 10;

function fileImpact(r, paths, offset) {
  const known = paths.filter(path => !r.unknown_paths.includes(path));
  const coverageLabels = {
    depth_limit: "The dependency search reached its depth limit.",
    edge_limit: "The dependency search reached its link limit.",
    seed_limit: "Some starting points were omitted because the analysis limit was reached.",
    stale_repository: "A reached repository snapshot is stale.",
  };
  const gaps = [
    ...r.search_incomplete.filter(reason => reason !== "unknown_start").map(reason =>
      coverageLabels[reason] || reason.replaceAll("_", " ")),
    r.parse_errors.in_scope && counted(r.parse_errors.in_scope, "file") + " could not be parsed in the reached services.",
    r.unresolved_calls.total && counted(r.unresolved_calls.total, "call") + " could not be linked across the index.",
  ].filter(Boolean);
  const missing = r.unknown_paths.length ? `<div class="notice warn">
    <strong>${known.length ? "Incomplete analysis" : "No files matched"}</strong>
    <p>The following paths are missing from this index or outside its scope.</p>
    <ul>${r.unknown_paths.map(path => `<li><code>${esc(path)}</code></li>`).join("")}</ul></div>` : "";
  const edit = editImpact("Edit changed files");
  if (!known.length) return panel("File impact", missing, edit);
  const groups = r.groups.map(g => `<div class="list">
    <strong>${esc(g.service)}</strong><small>${esc(g.owners.join(", ") || "No owner recorded")}</small>
    ${g.evidence.length ? `<ul class="impact-citations">${g.evidence.map(e => `<li>${citation(e)} ${addPath(e.path)} · ${esc(
      e.relation === "consumes" && e.target.startsWith("topic:") ? "Subscribes to " + e.target.slice(6) :
        e.relation.replaceAll("_", " "))}</li>`).join("")}</ul>` : ""}</div>`).join("");
  const step = (pos, title) => `<button type="button" data-impact-offset="${pos}">${title}</button>`;
  return panel("File impact", missing +
    (gaps.length ? `<div class="notice warn"><strong>Coverage gaps</strong>
      <ul>${gaps.map(gap => `<li>${esc(gap)}</li>`).join("")}</ul></div>` : "") +
    `<p><strong>Changed services</strong> · ${esc(r.changed_services.join(", ") || "None identified")}</p>
    <p><strong>Owners of changed files</strong> · ${esc(r.changed_owners.join(", ") || "None recorded")}</p>
    <details><summary>${counted(known.length, "indexed file")} checked</summary>
      <ul>${known.map(path => `<li>${fileButton({path}, path)} ${addPath(path)}</li>`).join("")}</ul></details>
    <h3>Downstream impact</h3>
    <p>${counted(r.totals.services, "other service")} · ${counted(r.totals.teams, "downstream team")}</p>
    ${groups || "<p>No downstream services were found in this index.</p>"}
    ${offset || r.next_offset != null ? `<div class="impact-actions">
      ${offset ? step(Math.max(0, offset - fileImpactPageSize), "← Previous services") : ""}
      <span>${offset + 1}–${offset + r.groups.length} of ${r.totals.services}</span>
      ${r.next_offset != null ? step(r.next_offset, "Next services →") : ""}</div>` : ""}
    ${r.totals.own_service_files ? `<details><summary>${counted(r.totals.own_service_files, "related file")} in changed services</summary>
      ${impactCitations(r.own_service_evidence)}</details>` : ""}
    ${testList(r.tests)}
    <p>Review the cited dependencies before acting. The index can miss callers.</p>` + more(r), edit);
}

function setupImpact() {
  const token = serial;
  const modes = [...view.querySelectorAll("[data-impact-mode]")];
  const forms = modes.map(button => document.getElementById(button.getAttribute("aria-controls")));
  const results = $("#results"), status = $("#impact-status"), error = $("#impact-error");
  let active = 0, request = 0, paths;
  const reset = () => {
    request++;
    for (const form of forms) form.querySelector(".primary").disabled = false;
    status.textContent = error.textContent = "";
    results.replaceChildren();
  };
  modes.forEach((button, index) => button.onclick = () => {
    if (active === index) return;
    reset();
    modes[active].setAttribute("aria-pressed", "false");
    forms[active].hidden = true;
    active = index;
    button.setAttribute("aria-pressed", "true");
    forms[active].hidden = false;
  });
  async function run(action, args, show) {
    reset();
    const submit = forms[active].querySelector(".primary");
    const pending = request;
    const current = () => pending === request && token === serial;
    submit.disabled = true;
    status.textContent = "Analyzing impact…";
    try {
      const data = await api(action, args);
      if (!current()) return;
      results.innerHTML = show(data);
      const heading = results.querySelector("h2");
      heading.tabIndex = -1;
      heading.focus({preventScroll: true});
      results.scrollIntoView({block: "start"});
    } catch (err) {
      if (current()) error.textContent = err.message;
    } finally {
      if (current()) {
        submit.disabled = false;
        status.textContent = "";
      }
    }
  }
  const analyzeFiles = (offset = 0) => run("impact_summary", {paths, offset, limit: fileImpactPageSize},
    r => fileImpact(r, paths, offset));
  for (const form of forms) {
    form.addEventListener("input", reset);
    form.addEventListener("submit", e => {
      e.preventDefault();
      e.stopPropagation();
      const fields = form.elements;
      if (form.hidden || form.querySelector(".primary").disabled) return;
      if (fields.paths) {
        paths = changedPaths(fields.paths.value);
        if (!paths.length || paths.length > 100) {
          error.textContent = "Enter 1 to 100 unique workspace-relative paths.";
          fields.paths.focus();
          return;
        }
        analyzeFiles();
      } else {
        const requirement = fields.requirement.value.trim();
        if (!requirement) {
          error.textContent = "Enter a business requirement.";
          fields.requirement.focus();
          return;
        }
        const conditions = fields.conditions.value.split(",").map(condition => condition.trim()).filter(Boolean);
        run("plan_business_change", {requirement, conditions}, proposalImpact);
      }
    });
  }
  results.addEventListener("click", e => {
    const button = e.target.closest("[data-impact-offset], [data-impact-edit]");
    if (!button) return;
    if ("impactEdit" in button.dataset) {
      forms[active].querySelector("input:not([readonly]), textarea, select").focus({preventScroll: true});
      forms[active].closest(".panel").scrollIntoView({block: "start"});
    } else analyzeFiles(Number(button.dataset.impactOffset));
  });
}

function impactBody(r, reviewedFile = null) {
  const onlySelf = r.tests?.candidates.length === 1 && r.tests.candidates[0].path === reviewedFile;
  const links = (facts) => facts.map((e) =>
    fileButton(e, e.path + ":" + e.line + " · " + relation(e.relation), e.line)).join(" ");
  const issues = [
    ...r.search_incomplete.map((s) => s.replaceAll("_", " ")),
    r.parse_errors.in_scope && r.parse_errors.in_scope + " parse errors in reached services",
    r.unresolved_calls.total && r.unresolved_calls.total + " unresolved calls across the index",
  ].filter(Boolean);
  const groups = r.groups.map((g) =>
    `<div class="list"><b>${esc(g.service)}</b> · ${owners(g)}<br>${links(g.evidence)}</div>`
  ).join("");
  return `${badge(counted(r.totals.own_service_files,"local file"))} ${badge(counted(r.totals.services,"other service"))} ${badge(counted(r.totals.teams,"team"))}
    ${issues.length ? note(issues.join(" · "), "warn") : ""}
    <p>Visible candidates only. Missing links can hide dependencies.</p>
    ${links(r.own_service_evidence)}
    ${groups || "<p>No other services found on this page.</p>"}
    ${onlySelf ? "" : testList(r.tests)}`;
}

function reviewPage(data, offset, line) {
  const {file: f, impact: r, source, history} = data;
  const mcp = JSON.stringify({name: "impact_summary", arguments: {path: f.path, limit: 10, offset}});
  const step = (pos, text) => `<button data-file="${esc(f.path)}" data-digest="${esc(f.digest)}" data-line="${line}" data-start="${pos}">${text}</button>`;
  const commits = history.commits.map((c) =>
    `<p><code>${esc(c.commit.slice(0, 10))}</code> · ${esc(c.committed_at.slice(0, 10))} ${esc(c.untrusted_subject)}</p>`
  ).join("");
  return `<div class="file-review"><h2>${esc(f.path)}</h2>
    <p>${esc(f.service)} · ${owners(f)} ${f.owner_sites.map(e=>fileButton(e,e.path+":"+e.line,e.line)).join(" ")}</p>
    <div class="actions">${addPath(f.path)} <button data-copy="${esc(f.path)}">Copy path</button></div>
    <p>Indexed snapshot. Refresh after editing to include changes.</p>
    ${f.error ? note(f.error, "bad") : ""}
    ${f.compiler_gaps ? note(f.compiler_gaps+" unresolved compiler calls. Inspect the compiler diagnostics before drawing conclusions.","warn") : ""}
    ${testDetails(f)}
    <div class="row"><h3>Change impact</h3><button data-draft-path="${esc(f.path)}">Review this change →</button></div>
    ${impactBody(r, f.path)}
    <div class="row">${offset ? step(offset - 10, "← Previous") : ""}${r.next_offset != null ? step(r.next_offset, "Next →") : ""}</div>
    <h3>Indexed source preview</h3>
    ${source ? `<form class="row" id="jump-line" data-path="${esc(f.path)}" data-digest="${esc(f.digest)}"><input aria-label="Line number" name="line" type="number" min="1" max="100000000" required value="${line}"><button>Go to line</button></form>` : ""}
    ${source ? numberedLines(source.untrusted_lines.slice(0,24), line, line) +
      '<div class="row source-pages">' +
      (line > 1 ? fileButton(f, "← Earlier lines", Math.max(1, line - 24)) : "") +
      (source.untrusted_lines.length > 24 ? fileButton(f, "Later lines →", line + 24) : "") + "</div>" +
      (source.clipped ? "<p>Long lines clipped at 400 characters.</p>" : "") :
      "<p>Source was not retained for this file.</p>"}
    ${data.symbols.items.length ? "<h3>Declarations</h3>"+symbolRows(data.symbols)+(data.symbols.next_offset != null ? `<button data-symbols="${esc(f.path)}">Browse all declarations in this file →</button>` : "") : ""}
    ${data.companions.length ? "<h3>Often changed together · up to 5</h3>"+data.companions.map(c => fileButton(c,c.path+" · "+c.commits+" commits")).join(" ") : ""}
    <details><summary>Recent commits · ${history.commits.length}${history.truncated?"+":""}</summary>
      ${commits || "<p>No history in this snapshot. Reindex a local Git checkout to refresh history.</p>"}</details>
    ${preview ? "" : `<h3>Repeat this analysis</h3>
    <div class="row"><button data-copy="${esc(data.cli)}">Copy CLI command</button>
    <button data-copy="${esc(mcp)}">Copy MCP call parameters</button></div>`}
    ${more(r)}</div>`;
}

function catalogPage(data,f,offset) {
  const items = data.items.map(s =>
    `<button class="list row" data-service="${esc(s.root)}">
      <span><b>${esc(s.service)}</b> ${badge(s.identity)}<br>${esc(s.root || "Project root")} · ${s.files} files · ${s.code} code · ${s.tests} tests · ${s.unowned} unowned code · ${s.errors} errors
      <small>${esc([...(s.metadata.hosts||[]),s.metadata.kafka_cluster,s.metadata.environment,s.metadata.database].filter(Boolean).join(" · "))}</small></span>
      <span>${owners(s)} →</span></button>`
  ).join("");
  const conflicts = Object.entries(info.readiness.conflicts).map(([name,roots])=>
    note("Ambiguous service "+name+" · "+roots.map(r=>r||"Project root").join(", "),"warn")).join("");
  const sample = JSON.stringify({services:[{name:"orders",path:"apps/orders",owner:"team:shop/orders",hosts:["orders.internal"]}]},null,2);
  return panel("Service catalog", conflicts +
    '<details><summary>Define components and owners</summary><p>Adapt this depvoyage.services.json at the project root. Choose unique names and relative paths, then refresh.</p>' +
    '<pre>'+esc(sample)+'</pre><button data-copy="'+esc(sample)+'">Copy registry example</button></details>' +
    form("filter",prompt("query","Filter services",f.query,false)+choices("status","All services",[["unowned","Unowned code"]],f)+choices("sort","By name",[["risk","Most errors and ownership gaps"]],f),"Filter") +
    (items || empty()) + pager(offset,data.next_offset,50),range(data,offset)+jump("services","Reset"));
}

function mapPage(data, offset) {
  const r = data.impact;
  const lane = (title, peers) => `<div><h3>${title} · ${peers.length}</h3>` +
    (peers.map(s=>`<button class="list" data-service="${esc(s.root)}"><b>${esc(s.service)}</b> ${s.mutual?"↔":""}</button>${peerLinks(s)}`).join("") || "<p>No indexed peers. Check coverage before ruling out a dependency.</p>") + "</div>";
  const map = `<div class="service-map">${lane("Depends on this service", data.dependents)}
    <strong>→ ${esc(data.name)} →</strong>${lane("This service uses", data.dependencies)}</div>`;
  const issues = [
    ...r.search_incomplete.map((v) => v.replaceAll("_", " ")),
    r.parse_errors.in_scope && r.parse_errors.in_scope + " parse errors in reached services",
    r.unresolved_calls.total && r.unresolved_calls.total + " unresolved calls across the index",
    r.omitted_seeds && r.omitted_seeds + " starting nodes omitted",
  ].filter(Boolean);
  const rows = r.groups.map((g) =>
    `<div class="list"><button class="link" data-service="${esc(g.root)}">${esc(g.service)} →</button>
    ${owners(g)}
    <p>${g.files} files · ${g.hops} graph steps · ${esc(g.relations.map(relation).join(", "))}</p>` +
    g.evidence.map((f) => fileButton(f, f.path + ":" + f.line, f.line)).join(" ") + "</div>"
  ).join("");
  const local = r.own_service_evidence.map((f) =>
    fileButton(f, f.path + ":" + f.line + " · " + f.relation, f.line)
  ).join(" ");
  return panel("Service dependencies", map + (data.external.length ? "<h3>URL destinations</h3>"+data.external.map(e=>fileButton(e,nodeLabel(e.target),e.line)).join(" ") : "") +
    "<p>Direct contract and code links can differ from the downstream file traversal below. Arrows point from caller to provider. Select a service to explore its connections.</p>" +
    fileActions({path:data.entry}) + "<small>Suggested starting file · "+esc(data.entry)+"</small><br>" +
    `<button data-folder="${esc(data.root)}">Browse ${esc(data.root || "workspace")} files →</button>`, backToList("Catalog")) +
    panel("Impact coverage", (issues.length ? note(issues.join(" · "), "warn") : "") +
      (local ? `<p>Within this service · ${r.totals.own_service_files} files</p>${local}` : "") +
      `<p>${r.totals.services} other services · ${r.totals.teams} teams · ${r.totals.files} external files</p>` +
      (rows || "<p>No dependent services found. Missing links can hide dependencies.</p>") +
      pager(offset, r.next_offset, 50) + more(r),
      badge(r.complete ? "No further indexed links found" : "Partial traversal", r.complete ? "" : "warn"));
}

function packagesPage(data, f, offset) {
  if (data.usage) {
    const versions = Object.entries(data.services_by_version).map(([v,n]) =>
      `<div class="list row"><b>${esc(v)}</b>${badge(counted(n,"service"))}</div>`).join("");
    const rows = data.usage.map(u =>
      `<div class="list"><div class="row"><span><b>${esc(u.service)}</b> · ${owners(u)}<br>${fileButton(u,u.path+":"+u.line,u.line)}</span>
      ${badge(u.version || "Unspecified")}<button class="link" data-filter="${esc(u.path)}">Graph →</button></div>${fileActions(u)}</div>`).join("");
    const providers = data.provided_by.map(path=>fileButton({path},path)).join(" ");
    return panel(data.package,versions+"<p>"+esc(data.scope)+"</p>"+(providers?"<p>Internal providers · first five</p>"+providers:""),backToList("Inventory"))+
      panel("Declarations",rows+pager(offset,data.next_offset,50),range({...data,items:data.usage},offset)) + exportPanel(data.usage);
  }
  const controls = prompt("query","Filter packages",f.query,false) +
    choices("ecosystem","All ecosystems",["npm","maven","pypi","gomod"],f)+
    choices("service","All consumers",data.services,f) + prompt("version","Version contains",f.version,false) +
    choices("status","All declarations",[["multiple","Multiple ranges"],["unknown","Unspecified"],["internal","Internal providers"]],f);
  const providers = Object.entries(data.internal).map(([k,paths])=>
    `<div class="list">${esc(k)} · ${paths.map(path=>fileButton({path},path)).join(" ")}</div>`).join("");
  return panel("Package inventory",form("filter",controls,"Filter")+
    "<p>Direct dependencies across all consumers of each match. Different ranges may overlap. Unspecified means no readable range was indexed.</p>"+
    `<details><summary>${data.manifests.length} supported manifests · ${data.manifests.filter(m=>m.error).length} errors</summary>
    <p>Include package.json, pyproject.toml, requirements.txt, go.mod, build.gradle, build.gradle.kts or libs.versions.toml and run <code>depvoyage refresh</code>.</p>
    ${data.manifests.map(m=>fileButton(m,m.path+(m.error?" · parse error":""))).join(" ")}</details>`+
    (providers?"<details><summary>Internal packages</summary>"+providers+"</details>":"")+
    (data.items.map(row=>`<button class="list row" data-package="${esc(row.name)}"><span>${esc(row.name)}
      <small>${counted(row.service_count,"service")} · ${counted(row.owners.length,"owner")}${row.multiple?" · Compare ranges":""}${row.providers.length?" · Internal":""}</small></span>
      <span>${row.versions.map(v=>badge(v||"Unspecified")).join(" ")} →</span></button>`).join("") ||
      note("No matching direct declarations. Clear filters, check supported manifests above and refresh the workspace.")) +
    pager(offset,data.next_offset,50),range(data,offset)+jump("packages","Reset"))+exportPanel(data.items)+
    panel("Compare local inventory",`<p>Load npm package-lock v2/v3, CycloneDX JSON or one OSV advisory. This tab only. Matches use package names, without version or vulnerability evaluation.</p>
    <label>Local JSON (up to 10 MB) <input type="file" id="compare-inventory" accept=".json"></label><div id="inventory-result" role="status"></div>`);
}
async function compareInventory(input) {
  const output = $("#inventory-result"), file = input.files[0];
  if (!file) return;
  try {
    if (file.size>10000000) throw Error("Choose a JSON file under 10 MB.");
    const data = JSON.parse(await file.text());
    let rows, kind;
    if (data.bomFormat==="CycloneDX" && Array.isArray(data.components)) {
      kind = "Top-level SBOM components";
      rows = data.components.map(c=>[c.name,c.version]);
    } else if ([2,3].includes(data.lockfileVersion) && data.packages) {
      kind = "Lock entries including transitive dependencies";
      rows = Object.entries(data.packages).filter(([p])=>p.includes("node_modules/"))
        .map(([p,c])=>[c.name || p.split("node_modules/").pop(),c.version]);
    } else if (typeof data.id==="string" && Array.isArray(data.affected)) {
      kind = "Advisory "+data.id+" · candidate names only";
      rows = data.affected.map(c=>[c.package?.name,c.package?.ecosystem]);
    } else throw Error("Expected a package-lock, CycloneDX or OSV JSON document.");
    rows = rows.filter(([name])=>typeof name==="string" && name);
    output.innerHTML = `<h3>${esc(kind)} · ${rows.length}</h3><p>Select a name to search direct declarations.</p><div id="inventory-rows"></div>`;
    const list = output.querySelector("#inventory-rows");
    function draw(start) {
      list.innerHTML = rows.slice(start,start+50).map(([name,v])=>`<button class="list row" data-dependency="${esc(name)}">${esc(name)} ${badge(v||"Unspecified")}</button>`).join("") +
        `<p>${start+1}–${Math.min(rows.length,start+50)} of ${rows.length}</p>` +
        (start ? '<button data-step="-50">Previous</button>' : "")+(start+50<rows.length ? '<button data-step="50">Next</button>' : "");
      list.onclick = e=>{if (e.target.dataset.step) draw(start+Number(e.target.dataset.step));};
    }
    if (rows.length) draw(0);
  } catch (err) {
    output.textContent = err instanceof SyntaxError ? "Invalid JSON. Check the export." : err.message;
  }
}

async function organization(items) {
  const hub = await api("freshness");
  const attention = hub.repositories.filter(r => r.status !== "indexed");
  const metrics = [
    ["freshness", "Repositories", hub.repositories.length],
    ["freshness", "Sync issues", attention.length],
  ];
  let release = "";
  if (info.governance) {
    try {
      const policy = await api("governance_status");
      const remaining = policy.pending.length;
      const total = policy.registry.length;
      metrics.push(["review", "Evidence recorded", total - remaining], ["review", "Awaiting review", remaining]);
      const stages = policy.registry.map(r => `<div class="list row">
        <b>${esc(r.name)}</b><small>${esc(r.domain)} · ${esc(r.owner)}</small>
        ${badge(r.stage,policy.pending.includes(r.name) ? "warn" : "good")}</div>`).join("");
      release = panel("Release readiness · Policy " + policy.version,
        `<p>${total - remaining} of ${total} repositories verified · ${esc(policy.report.paths.join(", "))}</p>
         <progress aria-label="Verified repositories" max="${total || 1}" value="${total - remaining}"></progress>` +
        (policy.gaps.length ? note(policy.gaps.map(g => g.replaceAll("_"," ")).join(" · "), "warn") : "") +
        stages + jump("review","Inspect release evidence"),
        badge(policy.decision.toUpperCase(),policy.decision === "pass" ? "good" : "bad"));
    } catch {
      release = note("Release policy unavailable. Check the registered plan and graph before proceeding.", "warn");
    }
  } else {
    release = panel("Release readiness", "<p>Compare the synchronized graph with the revisions expected by service owners.</p>" +
      jump("review", "Check expected revisions"));
  }
  const cards = metrics.map(([id,title,n]) =>
    `<button class="tile" data-page="${id}">${title}<strong>${n}</strong><span>${icon(id)}</span></button>`).join("");
  return `<div class="metrics">${cards}</div>` +
    panel("Deployment · " + (hub.environment || "Latest publications"),
      `<p>Sequence ${esc(hub.sequence)} · Last sync ${esc(hub.synced)}</p>` +
      attention.map(r => `<div class="list row"><b>${esc(r.name)}</b>${badge(r.status,"warn")}</div>`).join("") +
      jump("services","Service owners") + jump("architecture","Cross-service dependencies"),
      jump("freshness","Publication details")) + release +
    panel("Dependency map", graph(items, false, Object.values(info.counts).reduce((a,b)=>a+b,0)), jump("links","Explore graph"));
}

function operatorReview(data) {
  const pending = new Set(data.pending);
  const pub = data.report.publication;
  const publications = new Map(pub.repositories.map(r => [r.repository,r]));
  const rows = data.registry.map(r => {
    const state = publications.get(r.name).status;
    return `<div class="list" data-pending="${pending.has(r.name)}">
      <div class="row"><b>${esc(r.name)}</b>${badge(state.replaceAll("_"," "),state==="matched"?"good":"warn")}</div>
      <small>${esc(r.domain)} · ${esc(r.owner)} · ${esc(r.stage)}${r.at ? " · "+esc(r.at) : ""}</small>
      ${pending.has(r.name) ? badge("Verification required","warn") : badge("Evidence recorded","good")}</div>`;
  }).join("");
  return panel("Active release · Policy " + data.version,
    `<p>${esc(pub.environment || "Default environment")} · ${esc(data.base.slice(0,12))} → ${esc(data.head.slice(0,12))} · Sequence ${esc(pub.sequence)}</p>
    <p>${esc(data.report.paths.join(", "))}</p>
    ${data.gaps.length ? note(data.gaps.map(g=>g.replaceAll("_"," ")).join(" · "),"warn") : note("Policy checks passed. Confirm independent test results and release approval.")}
    <div class="row"><label><input id="onlyPending" type="checkbox"> Awaiting verification (${pending.size})</label>
    <button data-page="review">Reload policy</button></div>
    <div class="publication-list">${rows}</div>` +
    more(data),badge(data.decision.toUpperCase(),data.decision==="pass"?"good":"bad"));
}

function draftForm() {
  if (!info.enterprise) {
    const local = !preview && key in info.repos;
    const paths = `<label for="review-paths">${preview ? "Sample changed files" : local ? "Additional paths" : "Changed files"}</label>
      <textarea id="review-paths" name="paths" rows="2" spellcheck="false"
        aria-describedby="${preview ? "draft-error" : "draft-hint draft-error"}">${key === "demo" ? "orders/api.py" : ""}</textarea>
      ${preview ? "" : '<p id="draft-hint">Paste workspace-relative paths, one per line, or find indexed files below.</p>'}`;
    const fields = local ? `<div class="review-git-header row">
        <p id="review-selection" role="status"></p><button id="reloadChanges" type="button">Reload Git status</button>
      </div><label>Filter this page <input type="search" id="review-filter" placeholder="Repository, status or extension"></label>
      <label><input type="checkbox" id="snapshot-details"> Include indexed branches, commits and file digests in Markdown</label>
      <p id="review-git-status" role="status"></p><div id="review-git-files"></div><div id="review-git-pages" class="row"></div>
      <details id="review-extra-paths"><summary>Add paths manually</summary>${paths}</details>` : paths;
    return panel(local ? "Local Changes" : "Choose changed files", (local ?
      "<p>Select files from your active Git checkouts. Refresh the workspace to include your latest edits in the draft.</p>" : "") +
      "<p>DepVoyage builds the draft from indexed dependencies, owners and test candidates without an LLM.</p>" +
      form("draft", fields, "Build review draft") + '<p id="draft-error" role="alert"></p>' +
      (preview ? "" : `<details class="review-file-picker">
        <summary>Find indexed files</summary>
        ${form("review-file-search", '<label>File name or path <input type="search" name="query" required></label>', "Find files")}
        <p id="review-file-status" role="status"></p><ul id="review-file-matches"></ul>
      </details>`) + '<p id="draft-status" role="status"></p>');
  }

  const fields = `<label>${preview ? "Commerce sample" : "Indexed paths · one per line"}
    <textarea name="paths" rows="2" required placeholder="orders/api.py">${key === "demo" ? "orders/api.py" : ""}</textarea></label>` +
    (preview ? "<p>Using the sample staging release and its expected revisions.</p>" : `<label>Expected revisions · JSON
      <textarea name="manifest" required rows="5" spellcheck="false"
        placeholder='{"environment":"","max_sync_age_seconds":3600,"repositories":{"orders":"…"}}'></textarea></label>
      <label>Load a release plan <input type="file" id="planFile" accept=".json"></label>
      <p>Paste or load an independent release plan. The report includes every repository on this host.</p>`);
  return panel("Check a release plan", form("draft", fields, "Check coverage"),
    jump("freshness", "Inspect publications"));
}

function publicationPanel(p) {
  const issues = p.repositories.filter(r => r.status !== "matched" || r.parse_errors);
  const rows = p.repositories.map(r =>
    `<details class="list" data-issue="${r.status !== "matched" || !!r.parse_errors}">
      <summary>${badge(r.status.replaceAll("_", " "), r.status === "matched" && !r.parse_errors ? "good" : "warn")} ${esc(r.repository)}
        · ${counted(r.files, "file")} · ${counted(r.parse_errors, "parse error")}</summary>
      <p>Publication · ${esc(r.publication_status)}</p>
      <p>Expected · <code>${esc(r.expected || "Unlisted")}</code></p>
      <p>Indexed · <code>${esc(r.actual || "Missing")}</code></p></details>`).join("");
  return panel("Repository coverage",
    `<p>${esc(p.environment || "Default environment")} · Sequence ${esc(p.sequence)} · Sync ${esc(p.sync_status)} · ${esc(p.synced)} · Limit ${p.max_sync_age_seconds}s</p>
    <label><input id="issuesOnly" type="checkbox"> Show only repositories needing attention</label>
    <div class="publication-list">${rows}</div>`,
    badge(issues.length + " of " + p.repositories.length + " need attention", issues.length ? "warn" : "good"));
}

const stages = ["To review", "In progress", "Blocked", "Verified"];
function tracker(groups) {
  return panel("Consumer migrations",
    "<p>Record the owner's decision and test evidence. Save notes before leaving or rerunning this review. Status is self-reported.</p>" +
    groups.map(g => `<div class="migration list">
      <div><b>${esc(g.service)}</b><small>${owners(g)}</small></div>
      <select aria-label="Status for ${esc(g.service)}">${stages.map(s => "<option>" + s + "</option>").join("")}</select>
      <input maxlength="1000" aria-label="Evidence for ${esc(g.service)}" placeholder="Owner decision or test reference">
      </div>`).join("") +
    `<div class="row"><button id="saveNotes">Save notes</button>
    <label>Restore notes <input type="file" accept=".json" id="loadNotes"></label></div>
    <p id="notesStatus" role="status"></p>`, '<span id="progress" class="badge"></span>');
}

function download(filename, content) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([content], {type:"application/octet-stream"}));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function wireTracker(report) {
  const rows = [...document.querySelectorAll(".migration")].map(row =>
    [row.querySelector("select"), row.querySelector("input")]);
  const snapshot = JSON.stringify([report.paths, report.publication.environment, report.publication.sequence,
    report.publication.max_sync_age_seconds, report.publication.repositories, report.impact.groups.map(g => [g.root, g.service, g.owners])]);
  const status = $("#notesStatus");
  const update = () => {
    const verified = rows.filter(([s, input]) => s.value === "Verified" && input.value.trim()).length;
    $("#progress").textContent = verified + " of " + rows.length + " verified with evidence";
  };
  update();
  for (const pair of rows) for (const field of pair) field.oninput = () => {
    status.textContent = "Unsaved notes";
    update();
  };
  $("#saveNotes").onclick = () => {
    const notes = rows.map(([s, input]) => [s.value, input.value]);
    download("migration-notes.json", JSON.stringify({snapshot, notes}));
    status.textContent = "Download requested. Keep this file private.";
  };
  $("#loadNotes").onchange = async e => {
    const file = e.target.files[0];
    if (!file) return;
    e.target.value = "";
    try {
      if (file.size > 8000000) throw Error();
      const saved = JSON.parse(await file.text());
      if (!status.isConnected) return;
      if (saved.snapshot !== snapshot || !Array.isArray(saved.notes) || saved.notes.length !== rows.length ||
          !saved.notes.every(pair => Array.isArray(pair) && stages.includes(pair[0]) &&
            typeof pair[1] === "string" && pair[1].length <= 1000)) throw Error();
      if (rows.some(([s, input]) => s.selectedIndex || input.value) && !confirm("Replace the current notes?")) return;
      rows.forEach(([s, input], i) => [s.value, input.value] = saved.notes[i]);
      update();
      status.textContent = "Notes restored. Verify each reference before relying on it.";
    } catch {
      status.textContent = "Cannot restore notes. Choose a valid file for this change and snapshot.";
    }
  };
}

function showEnterpriseDraft({report, markdown}) {
  const r = report.impact, p = report.publication;
  const metrics = [[report.paths.length,"Paths"], [r.totals.services,"Other services"],
    [r.totals.teams,"Teams"], [r.tests?.candidates.length || 0,"Suggested tests"]];
  const track = !preview && p && r.groups.length;
  $("#results").innerHTML =
    '<div class="review-counts">' + metrics.map(([n,label]) => `<div><strong>${n}</strong>${label}</div>`).join("") + "</div>" +
    (report.gaps.length ? note("Check before proceeding · " + report.gaps.map(g => g.replaceAll("_"," ")).join(" · "), "warn") : "") +
    (r.unknown_paths.length ? note("Unknown paths · " + r.unknown_paths.join(", "), "warn") : "") +
    (p ? publicationPanel(p) : "") +
    panel("Review evidence", `<p>Changed services · ${esc(r.changed_services.join(", ") || "Unknown")}</p>
      <p>Owners · ${esc(r.changed_owners.join(", ") || "None recorded")}</p>${impactBody(r)}` +
      (r.next_offset != null ? note("Showing the first 200 services. Continue in Impact analysis for additional consumers.", "warn") : ""),
      badge("Advisory")) +
    (track ? tracker(r.groups) : "") +
    panel("Markdown draft", (preview ? "<pre>" + esc(markdown) + "</pre>" :
      '<p>Check the audience before sharing. Edits stay here until you download the draft.</p><textarea id="markdown" aria-label="Markdown draft" rows="12"></textarea>'),
      preview ? "" : '<button id="saveReview">Download Markdown</button>');
  if (!preview) wireDraftEditor(markdown);
  if (p) $("#issuesOnly").onchange = e => {
    for (const row of document.querySelectorAll('[data-issue="false"]')) row.hidden = e.target.checked;
  };
  if (track) wireTracker(report);
  $(".review-counts").scrollIntoView({block:"nearest"});
}

function wireDraftEditor(markdown) {
  const lines = markdown.split("\n");
  const citations = lines.flatMap((text, index) => /^- (?:\[ \] )?`/.test(text)
    ? [`<label><input type="checkbox" data-cite="${index}" checked> ${esc(text.slice(2))}</label>`] : []);
  const editor = $("#markdown");
  if (citations.length) {
    editor.insertAdjacentHTML("beforebegin", `<details class="draft-choices">
      <summary>Choose citations and tests</summary>${citations.join("")}
      <button id="applyDraft">Regenerate from selection</button></details>`);
    let previous = markdown;
    $("#applyDraft").onclick = () => {
      if (editor.value !== previous && !confirm("Replace manual edits with the selected evidence?")) return;
      const omitted = new Set([...document.querySelectorAll("[data-cite]:not(:checked)")].map(el => Number(el.dataset.cite)));
      previous = lines.filter((line,i) => !omitted.has(i)).join("\n") +
        (omitted.size ? "\n\nSome citations or test suggestions were omitted by the reviewer." : "");
      editor.value = previous;
    };
  }
  if ($("#copy-review")) {
    const presets = {
      "HTTP API":"Check request and response compatibility with callers and verify routing and timeout settings.",
      "Library":"Run downstream builds and check public signatures and dynamic imports.",
      "Dependency upgrade":"Inspect the lockfile and release notes, then run affected builds and integration tests.",
      "Data pipeline":"Check schema compatibility, retries, backfills and downstream consumers.",
    };
    editor.insertAdjacentHTML("beforebegin",`<div class="row">${choices("preset","Verification checklist",Object.keys(presets),{})}
      <button id="append-check">Append verification</button></div>
      <div class="row"><input id="owner-question" aria-label="Question for owners" placeholder="Question for owners"><button id="append-question">Append question</button></div>`);
    $("#append-check").onclick=()=>{
      const check=presets[$("#team-markdown [name=preset]").value];
      if (check) editor.value+="\n- [ ] "+check+"\n";
    };
    $("#append-question").onclick=()=>{
      const field=$("#owner-question");
      if (field.value.trim()) editor.value+="\n- [ ] Ask owners · "+field.value.trim()+"\n";
      field.value="";
    };
  }
  editor.defaultValue = editor.value = markdown;
  $("#saveReview").onclick = () => {
    download("change-review.md", editor.value);
    editor.defaultValue = editor.value;
  };
}

function showTeamDraft({report, markdown}) {
  const r = report.impact;
  const known = report.paths.filter(path => !r.unknown_paths.includes(path));
  const gapLabels = {
    depth_limit: "The dependency search reached its depth limit.",
    edge_limit: "The dependency search reached its link limit.",
    stale_repository: "A repository snapshot is stale. Check Hub & freshness.",
    parse_errors: "Some files in the affected services could not be parsed.",
    unresolved_calls: counted(r.unresolved_calls.total, "call") + " could not be linked across the index.",
    missing_owners: "Some affected services have no recorded owner.",
    more_services: "Showing up to 200 affected services. Use Impact analysis for the rest.",
  };
  const gaps = report.gaps.filter(gap => gap !== "unknown_start").map(gap => gapLabels[gap] || gap.replaceAll("_", " "));
  const unknown = r.unknown_paths.length ? `<p>Missing from this index and omitted from the analysis</p>
    <ul>${r.unknown_paths.map(path => `<li><code>${esc(path)}</code></li>`).join("")}</ul>
    <button type="button" class="link" id="fixReviewPaths">Edit changed files</button>` : "";
  const snapshot = report.snapshot;
  const stale = snapshot?.files.filter(f=>f.state!=="unchanged") || [];
  if (stale.length) gaps.unshift("The index differs from the working tree or could not be verified. Citations refer to indexed content.");
  const coverage = unknown || gaps.length ? `<section class="notice warn review-coverage">
    <h3>Check coverage before sharing</h3>${unknown}
    ${stale.map(f=>`<p>${badge(f.state,"bad")} ${fileButton(f,f.path)}</p>`).join("")}
    ${stale.length ? '<button id="refresh-review" type="button">Reindex and rebuild draft</button>' : ""}
    ${gaps.length ? `<ul>${gaps.map(gap => `<li>${esc(gap)}</li>`).join("")}</ul>` : ""}</section>` : "";
  const links = evidence => evidence.map(e => `<li>${citation(e)} <small>${
    e.relation === "consumes" && e.target.startsWith("topic:") ? "Subscribes to " + esc(e.target.slice(6)) :
      esc(e.relation.replaceAll("_", " "))}</small></li>`).join("");
  const groups = r.groups.map(g => `<div class="list"><strong>${esc(g.service)}</strong>
    <small>${owners(g)}</small>
    ${g.evidence.length ? `<ul>${links(g.evidence)}</ul>` : ""}</div>`).join("");
  const actions = `<div class="review-actions">
    <button id="openReviewDraft" type="button" class="${preview ? "primary" : ""}">${preview ? "Preview draft" : "Edit draft"}</button>
    ${preview ? "" : '<button id="saveReview" type="button" class="primary">Download Markdown</button> <button id="copy-review" type="button">Copy Markdown</button>'}</div>`;
  $("#results").innerHTML = `<div id="team-review-output">${panel("Change review summary", `
    <p><strong>${esc(r.changed_services.join(", ") || "Unknown service")}</strong> · ${esc(r.changed_owners.join(", ") || "No owner recorded")}
    · ${counted(known.length, "indexed file")}</p>
    <p id="previousReview" class="notice warn" hidden></p>${coverage}
    ${snapshot ? `<p>Index updated ${esc(snapshot.indexed)} · selected files checked when the draft was built. Other files may have changed.</p>` : ""}
    <details><summary>Index coverage and exclusions</summary>
      <p>Compilers · ${esc(info.status.native.enabled_compilers.join(", ") || "None enabled")}</p>
      ${report.skipped ? skippedInputs(report.skipped) : "Skipped inputs unavailable"}</details>
    ${snapshot ? `<details><summary>Indexed file versions</summary>${snapshot.files.map(f=>`<p>${fileButton(f,f.path)} · ${esc(f.state)}
      <small>${esc([f.indexed,f.branch,f.commit,f.digest].filter(Boolean).join(" · "))}</small></p>`).join("")}</details>` : ""}
    <div class="review-findings"><div><h3>Who to involve</h3>
    ${groups ? '<p>Ask the owners of these potentially affected services to review the cited dependencies.</p>' + groups :
      '<p>No other services found in this index. Check known callers and related repositories.</p>'}</div>
    <div>${testList(r.tests || {candidates: []})}</div></div>
    <details class="review-scope"><summary>Reviewed files and same-service evidence</summary>
    <ul>${known.map(path => `<li>${fileButton({path}, path)}</li>`).join("")}${links(r.own_service_evidence)}</ul>
    </details><p>Based on the current index. Missing links can hide dependencies.</p>`, actions)}
    <details id="team-markdown" class="panel"><summary>Markdown draft</summary>
    ${preview ? `<pre>${esc(markdown)}</pre>` : `<p>Check citations and remove private details before sharing.</p>
    <textarea id="markdown" aria-label="Markdown draft" rows="12"></textarea>`}</details></div>`;
  if (!preview) wireDraftEditor(markdown);
  $("#openReviewDraft").onclick = () => {
    const draft = $("#team-markdown");
    draft.open = true;
    ($("#markdown") || draft.querySelector("summary")).focus();
  };
  if ($("#copy-review")) $("#copy-review").onclick = async e => {
    const button = e.currentTarget;
    try { await navigator.clipboard.writeText($("#markdown").value); button.textContent="Copied"; }
    catch { $("#team-markdown").open=true; $("#markdown").select(); }
  };
  if ($("#refresh-review")) $("#refresh-review").onclick = async e => {
    const button = e.currentTarget;
    button.disabled = true;
    if (await watchJob(key,null,{}) && button.isConnected) {
      $("#reloadChanges")?.click();
      $("#draft").requestSubmit();
    }
    button.disabled = false;
  };
  if (unknown) $("#fixReviewPaths").onclick = () => focusReviewPaths(r.unknown_paths);
  return $("#team-review-output h2");
}

const changedPaths = value => [...new Set(value.split(/\r?\n/).filter(path => path.trim()))];
function focusReviewPaths(missing = []) {
  const match = [...document.querySelectorAll("#review-git-files input")].find(input => missing.includes(input.value));
  if (match) {
    match.focus();
    return;
  }
  const additional = $("#review-extra-paths");
  if (additional) additional.open = true;
  $("#review-paths").focus();
}

function editedTeamDraft() {
  const editor = $("#team-review-output #markdown");
  return editor && editor.value !== editor.defaultValue;
}

function setupTeamReview() {
  const form = $("#draft"), field = form.elements.paths, button = form.querySelector(".primary");
  const status = $("#draft-status"), error = $("#draft-error");
  const selected = new Set();
  const paths = () => [...new Set([...selected, ...changedPaths(field.value)])].sort();
  const selection = () => JSON.stringify([paths(), $("#snapshot-details")?.checked]);
  const count = $("#review-selection");
  const updateCount = () => {
    if (!count) return;
    const chosen = new Set(paths());
    count.textContent = counted(chosen.size, "file") + " selected";
    for (const box of document.querySelectorAll("#review-git-files input")) box.checked = chosen.has(box.value);
  };
  let reviewed;
  const changed = () => {
    updateCount();
    error.textContent = "";
    field.removeAttribute("aria-invalid");
    const stale = reviewed !== undefined && selection() !== reviewed;
    const previous = $("#previousReview");
    if (previous) {
      previous.hidden = !stale;
      previous.textContent = stale ? "File selection changed. This draft still covers the previous selection." : "";
    }
    status.textContent = stale ? "File selection changed. Build a new draft when ready." : "";
  };
  field.oninput = changed;
  if ($("#snapshot-details")) $("#snapshot-details").onchange=changed;
  form.onreset = () => selected.clear();
  form.onsubmit = async e => {
    e.preventDefault();
    e.stopPropagation();
    if (button.disabled) return;
    const files = paths(), submitted = selection();
    if (!files.length || files.length > 100) {
      error.textContent = "Select or enter 1 to 100 file paths.";
      const first = $("#review-git-files input");
      if (first) first.focus();
      else focusReviewPaths();
      return;
    }
    button.disabled = true;
    error.textContent = "";
    status.textContent = "Building review draft…";
    const current = () => field.isConnected && selection() === submitted;
    try {
      const result = await api("change_review", {paths: files, provenance:$("#snapshot-details")?.checked});
      if (!current()) return;
      if (result.report.impact.unknown_paths.length === result.report.paths.length) {
        error.textContent = "No files matched this index. Refresh the workspace or choose indexed files.";
        const first = $("#review-git-files input:checked");
        if (first) first.focus();
        else {
          field.setAttribute("aria-invalid", "true");
          focusReviewPaths();
        }
        status.textContent = "";
        return;
      }
      if (editedTeamDraft() && !confirm("Replace the current draft and discard your edits?")) {
        status.textContent = "Kept the current draft.";
        button.disabled = false;
        button.focus();
        return;
      }
      const heading = showTeamDraft(result);
      reviewed = submitted;
      status.textContent = "Review draft ready.";
      heading.tabIndex = -1;
      heading.focus({preventScroll: true});
      heading.closest(".panel").scrollIntoView({block: "start"});
    } catch (err) {
      if (!current()) return;
      error.textContent = err.message;
      status.textContent = "";
      button.disabled = false;
      button.focus();
    } finally {
      button.disabled = false;
    }
  };
  if (count) {
    updateCount();
    setupReviewChanges(field, selected, updateCount, changed);
  }
  if (!preview) setupReviewFileSearch(field);
}

function setupReviewChanges(field, selected, updateCount, changed) {
  const status = $("#review-git-status"), files = $("#review-git-files"), reload = $("#reloadChanges");
  const pages = $("#review-git-pages");
  const labels = {A:"Added", M:"Modified", D:"Deleted", R:"Renamed", C:"Copied", T:"Type changed"};
  const conflicts = new Set(["DD", "AU", "UD", "UA", "DU", "AA", "UU"]);
  const describe = code => {
    if (code === "??") return ["Untracked"];
    if (conflicts.has(code)) return ["Merge conflict"];
    return [...code].flatMap((type, i) => type === " " ? [] :
      [(labels[type] || "Changed") + (i ? " · Unstaged" : " · Staged")]);
  };
  const row = (path, status, previous) => `<label class="review-git-file">
    <input type="checkbox"><span><code>${esc(path)}</code>
    ${previous ? `<small>Previously ${esc(previous)}</small>` : ""}<small>${esc(status)}</small></span></label>`;
  const load = async (offset = 0) => {
    if (reload.disabled) return;
    const restoreFocus = pages.contains(document.activeElement);
    reload.disabled = true;
    status.textContent = "Reading Git status…";
    try {
      const {repositories, total, next_offset, previous_offset} = await api("local_changes", {offset,check:true});
      if (!files.isConnected) return;
      const hasErrors = repositories.some(repo => repo.error);
      const visible = repositories.flatMap(repo => repo.changes.map(file => file.path));
      status.textContent = visible.length && total > visible.length ?
        `Showing ${offset + 1}–${offset + visible.length} of ${total} changed files.` :
        total ? counted(total, "changed file") : !repositories.length ? "No active Git checkouts in this workspace." :
          hasErrors ? "Git status is unavailable for one or more checkouts." : "No local changes in the active checkouts.";
      const listed = new Set(visible);
      const retained = [...selected].filter(path => !listed.has(path));
      files.innerHTML = repositories.filter(repo => repo.error || repo.changes.length).map(repo => `
        <fieldset><legend>${esc(repo.name)}</legend>
        ${repo.error ? `<p>${esc(repo.error)}</p>` : ""}
        ${repo.changes.map(file => row(file.path,
          describe(file.code).join(" / ") + (file.indexed ? " · "+(file.state==="unchanged" ? "Matches index" : file.state+" since indexing") : " · Outside the current index"), file.previous)).join("")}
        </fieldset>`).join("") + (retained.length ? `<fieldset><legend>Still selected</legend>
          ${retained.map(path => row(path, "Outside the displayed Git changes")).join("")}</fieldset>` : "");
      const choices = [...visible, ...retained];
      files.querySelectorAll("input").forEach((box, index) => { box.value = choices[index]; });
      const filter=$("#review-filter");
      const shown=new Set();
      filter.oninput=()=>{
        shown.clear();
        for (const row of files.querySelectorAll("label")) {
          const path=row.querySelector("input").value;
          row.hidden=listed.has(path) && !(row.parentElement.querySelector("legend").textContent+" "+row.textContent).toLowerCase().includes(filter.value.trim().toLowerCase());
          if (listed.has(path) && !row.hidden) shown.add(path);
        }
      };
      filter.oninput();
      const pageButton = (label, next) => next == null ? "" :
        `<button type="button" data-git-page="${next}">${label}</button>`;
      pages.innerHTML = pageButton("Previous files", previous_offset) + pageButton("Next files", next_offset) +
        (visible.length ? '<button type="button" data-bulk="all">Select page</button> <button type="button" data-bulk="indexed">Select indexed on page</button> <button type="button" data-bulk="none">Clear page</button>' : "");
      const indexed = new Set(repositories.flatMap(repo=>repo.changes.filter(f=>f.indexed).map(f=>f.path)));
      for (const button of pages.querySelectorAll("[data-bulk]")) button.onclick = () => {
        for (const path of shown) {
          if (button.dataset.bulk==="none") selected.delete(path);
          else if (button.dataset.bulk==="all" || indexed.has(path)) selected.add(path);
        }
        if (button.dataset.bulk==="none") field.value=changedPaths(field.value).filter(path=>!shown.has(path)).join("\n");
        changed();
      };
      updateCount();
      if (document.activeElement === document.body && restoreFocus) {
        const first = files.querySelector("input") || pages.querySelector("button");
        first?.focus();
      }
    } catch (err) {
      if (files.isConnected) status.textContent = err.message;
    } finally {
      reload.disabled = false;
    }
  };
  files.onchange = e => {
    const box = e.target;
    if (box.checked) selected.add(box.value);
    else {
      selected.delete(box.value);
      field.value = changedPaths(field.value).filter(path => path !== box.value).join("\n");
    }
    changed();
  };
  pages.onclick = e => {
    const target = e.target.closest("[data-git-page]");
    if (target) load(Number(target.dataset.gitPage));
  };
  reload.onclick = () => load();
  load();
}

function setupReviewFileSearch(field) {
  const form = $("#review-file-search"), query = form.elements.query;
  const status = $("#review-file-status"), matches = $("#review-file-matches");
  query.oninput = () => {
    matches.replaceChildren();
    status.textContent = "";
  };
  form.onsubmit = async e => {
    e.preventDefault();
    e.stopPropagation();
    const button = form.querySelector("button"), term = query.value.trim(), limit = 8;
    if (button.disabled || !term) return;
    const current = () => query.isConnected && query.value.trim() === term;
    button.disabled = true;
    matches.replaceChildren();
    status.textContent = "Finding indexed files…";
    try {
      const {files, total} = await api("list_files", {query: term, limit});
      if (!current()) return;
      status.textContent = total === 0 ? "No indexed files match. Try a shorter file name." :
        total > limit ? `Showing ${limit} of ${total} matches. Narrow the search for more specific results.` : counted(total, "matching file");
      matches.innerHTML = files.map(file => `<li><button type="button" class="link" data-add-path="${esc(file.path)}">
        Add <code>${esc(file.path)}</code></button></li>`).join("");
    } catch (err) {
      if (current()) status.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  };
  matches.onclick = e => {
    const path = e.target.closest("[data-add-path]")?.dataset.addPath;
    if (!path) return;
    const paths = changedPaths(field.value);
    if (paths.includes(path)) {
      status.textContent = `${path} is already in Changed files.`;
      return;
    }
    field.value = [...paths, path].join("\n");
    field.dispatchEvent(new Event("input", {bubbles: true}));
    status.textContent = `Added ${path} to Changed files.`;
  };
}

function freshnessPage(data) {
  const time = (stamp) => stamp ? esc(new Date(stamp).toLocaleString()) : "Unavailable";
  const hub = ["hub","replica"].includes(data.mode);
  const age = (Date.now()-Date.parse(data.synced))/60000;
  const elapsed = !Number.isFinite(age) ? "unknown" : age<0 ? "future timestamp" : age>=1440 ? Math.floor(age/1440)+" days" : Math.floor(age)+" minutes";
  const statuses = new Map();
  for (const row of data.repositories) statuses.set(row.status,(statuses.get(row.status)||0)+1);
  const rows = data.repositories.map((r) =>
    `<div class="list" data-freshness="${esc(r.status)}"><div class="row"><b>${esc(r.name)}</b>${badge(r.status, r.status === "indexed" ? (hub?"good":"") : "bad")}</div>
      <p>${hub ? "Published" : "Indexed"} ${time(r.published)} · ${esc([r.branch,r.revision].filter(Boolean).join(" · ") || (hub ? "No applied revision" : "No indexed commit"))}</p>
      ${r.target ? "<p>Waiting for " + esc(r.target) + "</p>" : ""}
      ${r.error ? note(r.error, "warn") : ""}</div>`).join("");
  const gaps = data.repositories.filter((r) => r.status !== "indexed").length;
  return panel(data.mode==="replica" ? "Replica synchronization" : hub ? "Hub synchronization" : "Index status",
    (hub ? `<p>Environment · ${esc(data.environment || "Latest publications")} · Sequence ${esc(data.sequence)}</p>
      <p>Last successful sync · ${time(data.synced)} · Sync age ${elapsed}</p>` : "<p>Indexed means captured at refresh time. It does not check subsequent edits. Build a Team review to verify selected local files.</p>"+jump("review","Check selected files")) +
    `<p>Last graph update · ${time(data.refreshed)} · Checked ${esc(new Date().toLocaleString(undefined,{timeZoneName:"short"}))}</p>` +
    (preview ? "<p>Read-only sample from the staging release.</p>" : key === "shared" ? "<p>Read-only snapshot. Reload to see the latest local sync.</p>" :
      "<p>To inspect a synchronized graph, start the dashboard with <code>depvoyage web --graph /path/to/graph.sqlite</code>.</p>"),
    '<button data-page="freshness">Reload status</button>') +
    panel("Repository freshness", (hub ? "<p>Pending awaits publication. Rejected requires a corrected publication. Stale means the applied revision is behind.</p>" : "") +
      '<label>Repository status <select id="fresh-filter"><option value="">All statuses</option>'+
      [...statuses].map(([s,n])=>`<option value="${esc(s)}">${esc(s)} (${n})</option>`).join("")+'</select></label>' + (rows || "<p>No Git repository records in this index. See Overview for indexed folders.</p>") +
      (info.enterprise || key === "shared" ? jump("services","Inspect services") : jump("repos","Manage and reindex workspaces")),
      badge(data.repositories.length + " repositories") + (gaps ? badge(gaps+" need attention","bad") : badge(hub?"No flagged revisions":"Snapshot only")));
}

const catalogSections = {
  exposed: ["Exposed APIs", "Browse route handlers, OpenAPI operations and GraphQL fields."],
  outbound: ["Outbound calls", "Browse destinations called by indexed code, including other services in this workspace."],
  topics: ["Message topics", "Expand a topic to see its publishers and consumers."],
  rpc: ["gRPC", "Browse protobuf RPCs, handlers and callers."],
  schemas: ["Schemas", "Browse indexed OpenAPI, Avro and protobuf fields by schema."],
};

function apiCatalogPage(data, filters, offset) {
  const kind = filters.kind || "exposed";
  const [title, hint] = catalogSections[kind];
  const verbs = kind === "exposed" || kind === "outbound";
  const options = (choices, selected) => choices.map(([value, label]) =>
    `<option value="${esc(value)}"${value === selected ? " selected" : ""}>${esc(label)}</option>`).join("");
  const tabs = Object.entries(catalogSections).map(([id, [label]]) =>
    `<button type="button" data-catalog-section="${id}" aria-pressed="${id === kind}">${label}</button>`).join("");
  const scopeLabel = data.scope_label === "Repository" ? "All repositories" : "All folders";
  // The empty scope is meaningful for files outside any checkout. Reserve a
  // distinct value for "all" and prefix every indexed option.
  const scopes = options([["", scopeLabel], ...data.scopes.map(([id, name]) => ["@" + id, name])],
    filters.scope == null ? "" : "@" + filters.scope);
  const methods = options([["", "All methods"], ...data.methods.map(m => [m, m])], filters.method || "");
  const controls = `<form id="catalog-filter">
    <label class="catalog-search">Search <input type="search" name="query" maxlength="250"
      placeholder="${kind === "topics" ? "Topic, file or symbol" : "Path, destination or symbol"}" value="${esc(filters.query || "")}"></label>
    <label>${data.scope_label}<select name="scope" aria-label="${esc(data.scope_label)}">${scopes}</select></label>
    ${verbs ? `<label>HTTP method <select name="method" aria-label="HTTP method">${methods}</select></label>` : ""}
    <button class="primary">Apply filters</button>
    <label class="catalog-tests"><input type="checkbox" name="tests"${filters.tests ? " checked" : ""}> Include test code</label>
    <label class="catalog-tests"><input type="checkbox" name="unresolved"${filters.unresolved ? " checked" : ""}> Unresolved only</label>
    <div class="search-facets">${facets(data.facets,filters.filters || {})}</div>
    ${filters.query || filters.scope != null || filters.method || filters.tests || filters.unresolved || Object.keys(filters.filters||{}).length
      ? '<button type="button" class="link" data-catalog-reset>Clear filters</button>' : ""}
  </form>`;
  let lastSection;
  const rows = data.items.map(item => {
    const section = item.section && item.section !== lastSection ? `<h3>${esc(item.section)}</h3>` : "";
    lastSection = item.section;
    const evidence = item.evidence.map(e => `<li>
      <div class="catalog-evidence-role">${esc(e.role)}${e.test ? badge("Test") : ""}</div>
      <div>${citation(e)} <code>${esc(e.symbol)}</code>
        <small>${esc(e.language)} · ${esc(e.service)} · ${owners(e)}</small>
        ${e.unresolved ? note("Destination unresolved. Check configuration or dynamic routing before relying on this entry.","warn") : ""}
        ${fileActions(e)}</div>
    </li>`).join("");
    return section + `<details class="catalog-operation" data-method="${esc(item.method)}">
      <summary>${item.method ? `<span class="catalog-method">${esc(item.method)}</span>` : ""}
        <code>${esc(item.name)}${item.evidence.some(e=>e.unresolved) ? badge("Unresolved","warn") : ""}</code><span class="catalog-count">${item.total} ${item.total === 1 ? "source" : "sources"}</span>
      </summary>
      <ul class="catalog-evidence">${evidence}</ul>
      ${item.total > item.evidence.length ? "<p>Showing the first " + item.evidence.length +
        " source locations. Filter by repository, path or symbol to find others.</p>" : ""}
    </details>`;
  }).join("");
  let count = "No matches";
  if (data.items.length) {
    count = offset || data.next_offset != null
      ? `Showing ${offset + 1}–${offset + data.items.length} of ${data.total}`
      : `${data.total} ${data.total === 1 ? "result" : "results"}`;
  }
  return `<section class="panel catalog" aria-labelledby="catalog-title">
    <div class="catalog-sections" role="group" aria-label="Catalog category">${tabs}</div>
    <h2 id="catalog-title">${title}</h2>
    <p>${hint}</p>
    ${controls}
    <p class="catalog-status" role="status">${count}</p>
    <div class="catalog-operations">${rows || "<p>Nothing indexed in this category matches these filters. Clear filters, check skipped formats and parse errors in Repository health, then refresh the workspace.</p>"}</div>
    ${pager(offset, data.next_offset, 25)}
    ${preview ? "" : exportPanel(data.items)}
  </section>`;
}

function catalogFilters(form) {
  return {
    kind: currentFilter.kind || "exposed",
    query: form.elements.query.value.trim(),
    scope: form.elements.scope.value ? form.elements.scope.value.slice(1) : null,
    method: form.elements.method?.value || "",
    filters:Object.fromEntries(["service","owner","language","role"].map(k=>[k,form.elements[k].value]).filter(([,v])=>v)),
    tests: form.elements.tests.checked, unresolved: form.elements.unresolved.checked,
  };
}

const backToList = title => `<button class="link" data-list>← ${title}</button>`;
let currentFilter = "", currentDetail = false, currentOffset = 0;
const listPositions = new Map();
const searchHistory = new Map();
let searchRun;

function searchForm() {
  return `<form id="search" class="code-search">
    <div class="search-fields">
      <label>Search for<textarea name="query" rows="2" maxlength="2000" required autocomplete="off" autocapitalize="off" spellcheck="false"></textarea></label>
      <label>Mode<select name="mode">
        <option value="text">Text</option>
        ${preview ? "" : '<option value="regex"'+(info.search.regex?"":" disabled")+'>Regular expression</option>'}
        <option value="keywords">Ranked keywords</option>
      </select></label>
    </div>
    <fieldset class="search-filters">
      <legend>Filters</legend>
      <div class="search-facets">${choices("scope",info.search.label==="Repository"?"All repositories":"All source folders",info.search.scopes.map(([id,n])=>["@"+id,n]),{})}${facets(info.search,{})}</div>
      <div class="row search-switches">
        <label><input type="checkbox" name="match_case"> Match case</label>
        <label><input type="checkbox" name="whole_words"> Whole words</label>
      </div>
      <div class="search-fields search-scope">
        <label>Directory<input name="folder" list="search-folders" maxlength="1000" placeholder="Entire indexed workspace" spellcheck="false"><datalist id="search-folders">${info.search.folders.filter(f=>f!==".").slice(0,500).map(f=>`<option value="${esc(f)}"></option>`).join("")}</datalist></label>
        <label>File masks<input name="masks" maxlength="1000" placeholder="*.py,!test_*.py" spellcheck="false"></label>
      </div>
    </fieldset>
    <small>${preview ? "Sample keyword ranking uses term coverage. Regex and semantic search require a local installation." :
      (info.search.regex ? "" : "Install the regex extra with pip install 'depvoyage[regex]' and restart for RE2. ") +
      "Semantic search is available through search_code on a vector index. The dashboard uses lexical search."}</small>
    ${preview ? "" : '<label><input type="checkbox" id="remember-search"> Remember the last 10 searches in this browser for this workspace. Uncheck to erase.</label>'}
    <div class="row search-actions">
      <button class="primary" type="submit">Find</button>
      <span id="searchHint">Shift+Enter adds a line.</span>
      <label class="search-recent" hidden>Recent searches<select name="recent"></select></label>
    </div>
  </form>`;
}

function searchMode(f) {
  const mode = f.elements.mode.value;
  f.querySelector(".search-switches").hidden = mode === "keywords";
  f.elements.whole_words.disabled = mode === "regex";
  $("#searchHint").textContent = {
    text: "Shift+Enter adds a line.",
    regex: "RE2 syntax · Shift+Enter adds a line.",
    keywords: "Ranks keywords. Filters apply to the first 500 ranked chunks.",
  }[mode];
}

function updateSearchHistory(f) {
  const recent = f.elements.recent, history = searchHistory.get(key) || [];
  recent.replaceChildren(new Option("Choose a previous search", ""), ...history.map((entry, index) => {
    const query = entry.query.replace(/\s+/g, " ").trim().slice(0, 80) || "(Whitespace)";
    const settings = entry.mode === "keywords" ? ["Keywords",entry.folder,entry.masks] : [
      entry.mode === "regex" && "Regex", entry.folder, entry.masks,
      entry.match_case && "Match case", entry.mode === "text" && entry.whole_words && "Whole words",
    ];
    settings.push(entry.scope,entry.language,entry.owner,entry.service,entry.role);
    return new Option([query, ...settings.filter(Boolean)].join(" · "), index);
  }));
  recent.parentElement.hidden = !history.length;
}

function saveSearches() {
  const name = "searches:"+key;
  if ($("#remember-search")?.checked) localStorage.setItem(name,JSON.stringify(searchHistory.get(key) || []));
  else if (!preview) localStorage.removeItem(name);
}

function setupSearch(f) {
  if (!f) return;
  const remember = $("#remember-search");
  if (remember) {
    const stored = localStorage.getItem("searches:"+key);
    remember.checked = !!stored;
    if (stored) {
      try {
        const history = JSON.parse(stored);
        if (Array.isArray(history)) searchHistory.set(key,history.filter(e=>typeof e?.query==="string").slice(0,10));
      } catch { remember.checked=false; }
    }
    remember.onchange=()=>{
      if (!remember.checked) searchHistory.delete(key);
      saveSearches();
      updateSearchHistory(f);
    };
  }
  updateSearchHistory(f);
  f.elements.recent.onchange = () => {
    const entry = (searchHistory.get(key) || [])[f.elements.recent.value];
    if (!entry) return;
    for (const [name, value] of Object.entries(entry)) {
      const field = f.elements.namedItem(name);
      if (!field || (name==="mode" && value==="regex" && !info.search.regex)) continue;
      if (field.type === "checkbox") field.checked = value;
      else field.value = value;
    }
    searchMode(f);
    f.requestSubmit();
  };
  f.elements.mode.onchange = () => searchMode(f);
  f.elements.query.focus();
}

function matchSnippet(hit) {
  const lines = hit.lines.map(row => {
    const chars = Array.from(row.text);
    let pos = 0, html = row.left ? "…" : "";
    for (const [start, end] of row.spans) {
      html += esc(chars.slice(pos, start).join("")) +
        `<mark>${start === end ? "▏" : esc(chars.slice(start, end).join(""))}</mark>`;
      pos = end;
    }
    return `<span class="search-line"><span class="search-line-number">${row.line}</span><span>${html + esc(chars.slice(pos).join(""))}${row.clipped ? "…" : ""}</span></span>`;
  });
  return '<pre>' + lines.join("") + "</pre>";
}

async function showSearch(args, cursors = [null], moveFocus = false, request = ++requestId) {
  const token = serial;
  const {query, mode, folder, masks, match_case, whole_words} = args;
  const ranked = mode === "keywords";
  const filters = Object.fromEntries(["owner","language","service","role","scope"].filter(k=>args[k]).map(k=>[k,k==="scope"?args[k].slice(1):args[k]]));
  let r;
  try {
    r = ranked
      ? await api("search_code", {query, filters, folder, masks, offset:cursors.at(-1) || 0})
      : await api("find_in_files", {query, filters, folder, masks, match_case,
        whole_words: mode === "text" && whole_words, regex: mode === "regex", after: cursors.at(-1)});
  } catch (err) {
    if (token === serial && request === requestId) throw err;
    return;
  }
  if (token !== serial || request !== requestId) return;
  searchRun = {args, cursors, next: r.after};
  const navigation = (r.after || cursors.length > 1) ? `<div class="row search-pager">
    ${cursors.length > 1 ? '<button data-search-page="previous">← Previous</button>' : ""}
    <span>Page ${cursors.length}</span>
    ${r.after ? '<button data-search-page="next">Next →</button>' : ""}
    </div>` : "";
  const references = ranked ? r.matches.map(m=>m.path+":"+m.line) : r.files.flatMap(f=>f.matches.map(m=>f.path+":"+m.line));
  const actions = preview || !references.length ? "" : '<button data-select-hits>Add result files on this page to review</button>'+
    `<button data-copy="${esc(references.join("\n"))}">Copy references</button>`+exportPanel(r);
  if (ranked) {
    const terms = query.match(/[\p{L}\p{N}]+/gu) || [];
    const pattern = new RegExp("("+terms.slice(0,24).join("|")+")","giu");
    const highlight = text=>text.split(pattern).map((s,i)=>i%2?"<mark>"+esc(s)+"</mark>":esc(s)).join("");
    $("#results").innerHTML = panel("Ranked results", (r.truncated ? note("Ranking limited to 500 chunks. Narrow the query.","warn") : "") +
      (r.matches.map(m => `<div class="list">${fileButton(m, m.path + ":" + m.line, m.line)}
        ${addPath(m.path)}<pre>${highlight(m.body)}</pre></div>`).join("") || empty()) + navigation + actions);
    if (moveFocus) $("#results").scrollIntoView({block:"start"});
    return;
  }
  const count = r.files.reduce((total, file) => total + file.matches.length, 0);
  const groups = r.files.map(file => `<details class="search-file" open>
    <summary><strong>${esc(file.path)}</strong> ${badge(counted(file.matches.length, "matching line"))}</summary>
    ${addPath(file.path)}${file.matches.map(hit => `<div class="search-hit">
      <div class="row">${fileButton(file, "Line " + hit.line, hit.line)}
        <small>${counted(hit.count, "occurrence")}${hit.clipped ? " · Preview clipped" : ""}</small>
        <button class="link search-copy" data-copy="${esc(file.path + ":" + hit.line)}">Copy reference</button>
      </div>${matchSnippet(hit)}
    </div>`).join("")}</details>`).join("");
  $("#results").innerHTML = panel("Search results",
    (groups || '<p>No matches in retained source for this scope.</p>') + navigation + actions,
    `<span class="search-result-count" role="status" tabindex="-1">${counted(count, "matching line")} in ${counted(r.files.length, "file")}${navigation ? " on this page" : ""}</span>`);
  if (moveFocus) {
    $(".search-result-count").focus({preventScroll:true});
    $("#results").scrollIntoView({block:"start"});
  }
}

async function render(id = "home", filter = "", offset = 0, detail = false, workspace = key) {
  if (editedTeamDraft() && !confirm("Leave Team review and discard your edits?")) {
    project.value = key;
    return;
  }
  if (["files","symbols","health","architecture","services","packages","links"].includes(page))
    positions.set(key+":"+page,{filter:currentFilter,offset:currentOffset,detail:currentDetail,top:window.scrollY});
  if (workspace !== key) {
    key = workspace;
    localStorage.project = key;
  }
  if (detail && (id === "packages" || id === "services") && page===id && !currentDetail)
    listPositions.set(key+":"+page,{filter:currentFilter,offset:currentOffset});
  const pathFields = id === "links" && page === "links" && $("#path")
    ? new FormData($("#path")) : null;
  currentFilter = filter;
  currentDetail = detail;
  currentOffset = offset;
  const token = ++serial;
  page = id;
  $("#error").textContent = "";
  dialog.close();
  view.textContent = "Reading index…";
  const data = await api("summary", { overview: id === "home", workspaces: id === "repos", compare: id === "compare", tools: id === "tools", search: id === "search", impact: id === "impact", traces:id==="traces" });
  if (serial !== token) return;
  info = data;
  pages.home[0] = info.enterprise ? "Organization" : "Overview";
  $('nav [data-page="home"]').lastChild.textContent = pages.home[0];
  pages.review[0] = info.enterprise ? "Enterprise review" : "Team review";
  $('nav [data-page="review"]').lastChild.textContent = pages.review[0];
  project.innerHTML = Object.keys({ demo: "", ...(info.shared ? { shared: "" } : {}), ...info.repos })
    .map((k) => `<option value="${esc(k)}">${esc(label(k))}</option>`)
    .join("");
  project.value = key;
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.classList.toggle("active", b.dataset.page === id));
  $("#crumb").textContent = label(key) + "  /  " + pages[id][0];
  const demo = key === "demo";
  const descriptions = {
    review: info.enterprise ? "Compare expected revisions, investigate gaps and track consumer migrations." :
      "Prepare a Markdown draft for your pull request with affected teams, source citations and suggested tests.",
    health: "Choose a file to inspect its source, owners, impact and suggested tests.",
    symbols: "Find declarations by name and inspect indexed callers and callees.",
    architecture: "Follow direct links between services or folders. Select a neighbor to change focus.",
    compare: "Review the impact of a proposed change before merging.",
    files: "Select a file to check its owner, source and dependent services.",
    services: "Explore service ownership, direct links and downstream impact.",
    packages: "Compare declared dependency versions across services.",
    freshness: "Check publication times, pending revisions and stale repositories.",
    home: info.enterprise ? "Check repository publications and owner verification before release." : "Explore your services, dependencies and index health.",
    links:
      "Drag to pan, zoom with + and −, or select a node to inspect its connections.",
    api: "Explore interfaces and integrations found in the indexed source.",
    search: "Find text across the retained source in this workspace.",
    impact: "Start with a proposal or with the files you expect to change.",
    traces: "Investigate a recorded request using imported telemetry. A trace follows a request across services and can show where it failed.",
    repos: "Each workspace shares one index across its repositories.",
    tools: "Connect local exports and coding agents.",
  };
  let body = "";
  if (id === "api") {
    const filters = filter || {};
    const data = await api("api", {...filters, offset});
    if (serial !== token) return;
    body = apiCatalogPage(data, filters, offset);
  }
  const f = typeof filter==="string" ? {query:filter} : filter;
  if (id==="home") {
    const result = await api("browse",{view:"links",filters:f});
    if (serial!==token) return;
    body = info.enterprise ? await organization(result.items) : overview(result,f.service || "");
  }
  if (id==="links") {
    const r = await api("browse",{view:id,filters:f,offset});
    if (serial!==token) return;
    const nodes = [...new Set(r.items.flatMap(e=>[e.source,e.target]))];
    body = panel("Find connections",
      form("filter",prompt("query","Filter by node, path or relation",f.query,false)+
        choices("relation","All relations",r.relations.map(k=>[k,relation(k)]),f)+
        choices("source","Source type",r.sources,f)+choices("type","Target type",r.targets,f)+
        choices("service","Evidence service",r.services,f)+choices("owner","Evidence owner",r.owners,f)+
        choices("folder","Evidence folder",r.folders,f)+choices("tests","Include tests",[["exclude","Exclude tests"]],f)+
        choices("sort","By path",[["relation","By relation"]],f)+
        (f.focus ? `<input type="hidden" name="focus" value="${esc(f.focus)}">` : ""),"Filter")+
      (f.focus ? note("Direct neighbors of "+nodeLabel(f.focus)) : "") +
      "<p>Indexed relations point from source to target. Use Architecture to group by component, folder or file.</p>" +
      jump("architecture","Group connections") + (preview ? "<p>Run depvoyage web locally to trace paths and export results.</p>" : "") +
      '<datalist id="endpoints">'+nodes.map(n=>`<option value="${esc(n)}">${esc(nodeLabel(n))}</option>`).join("")+"</datalist>" +
      (r.items.length ? graph(r.items,true,r.total) : "") + edges(r.items)+pager(offset,r.next_offset,200),
      range(r,offset)+jump("links","Reset"));
    if (!preview) body += exportPanel(r.items);
  }
  if (id === "links" && !preview)
    body =
      panel(
        "Trace a path",
        "<p>Search endpoints on this page or select nodes across pages. Forward follows arrows, backward reverses them, both allows either.</p>" + form(
          "path",
          prompt("node", "Start node ID") +
            prompt("end", "End node ID") +
            '<select name="direction" aria-label="Direction"><option>both</option><option>forward</option><option>backward</option></select>',
          "Find path",
        ),
      ) +
      '<div id="pathResult"></div>' +
      body;
  if (id === "compare") body = comparePage();
  if (id==="symbols") {
    const filters = detail ? {...f,path:detail} : f;
    const r = await api("browse",{view:id,offset,filters});
    body = panel("Declarations", (detail ? "<p>In <b>"+esc(detail)+"</b></p>" : "") +
      form("filter",prompt("query","Function, class or initials",f.query,false) +
        (detail ? "" : prompt("path","Path contains",f.path,false)) +
        choices("kind","All kinds",r.kinds,f) + facets(r,f,false) +
        choices("tests","Include tests",[["exclude","Exclude tests"]],f),"Search") +
      (symbolRows(r) || note("No matching parsed declarations. Clear filters, check skipped extensions and parser errors in Overview, then refresh.")) +
      pager(offset,r.next_offset,25),range(r,offset)+jump("symbols","Reset"));
  }
  if (id==="architecture") {
    const section = detail || id;
    body = architecturePage(await api("components",{section,offset,query:f.query}),section,f.query,offset);
  }
  if (id==="health" || id==="files") {
    const section = id==="health" ? detail || id : "";
    const r = await api("browse",{view:id,section,filters:f,offset});
    body = section ? healthPage(r,section,f,offset) : filesPage(r,f,offset);
  }
  if (id==="services") {
    body = detail ? mapPage(await api("service_map",{root:filter,offset}),offset)
      : catalogPage(await api("services",{...f,offset}),f,offset);
  }
  if (id === "packages") {
    const data = detail
      ? await api("package_usage", { package: filter, offset })
      : await api("inventory", { ...f, offset });
    if (token!==serial) return;
    body = packagesPage(data, f, offset);
  }
  if (id === "review") {
    body = draftForm();
    if (info.governance) body = operatorReview(await api("governance_status")) + body;
  }
  if (id === "freshness") body = freshnessPage(await api("freshness"));
  if (serial !== token) return;
  if (id === "repos") body = workspaces();
  if (id === "tools") body = tools();
  if (id === "search")
    body = !info.status.native.source_search
      ? panel("Source search unavailable", "<p>This index has no searchable source. Browse indexed paths or declarations instead.</p>" +
        jump("files","Find files") + jump("symbols","Find symbols"))
      : panel("Find in files", searchForm());
  if (id === "impact") body = impactForm();
  if (id === "traces") body = incidentList();
  if (token !== serial) return;
  view.innerHTML =
    '<div class="row"><h1>' +
    pages[id][0] +
    "</h1>" +
    "</div><p>" +
    descriptions[id] +
    "</p>" + coverageBar() +
    (info.status.native.parse_errors
      ? note("Partial index. Check parser errors below.", "warn") +
        more(info.status.native.error_samples)
      : "") +
    body +
    '<div id="results"></div>';
  syncBasket();
  if ($(".map-choice select")) $(".map-choice select").onchange = e=>render("home",{service:e.target.value}).catch(fail);
  if ($("#compare-inventory")) $("#compare-inventory").onchange = e=>compareInventory(e.target);
  if ($("#path")) for (const input of $("#path").querySelectorAll("input")) input.setAttribute("list","endpoints");
  if (pathFields) {
    for (const [name,value] of pathFields) $("#path").elements.namedItem(name).value = value;
  }
  if (id === "api") $("#catalog-filter").onchange = e => {
    if (e.target.name !== "query") e.currentTarget.requestSubmit();
  };
  if ($("#compare select")) {
    $("#swap").onclick = () => {
      const base = $("#compare [name=base]"), head = $("#compare [name=head]");
      [base.value, head.value] = [head.value, base.value];
      $("#results").replaceChildren();
      $("#error").textContent = "";
    };
    $("#compare").oninput = () => $("#results").replaceChildren();
    $("#compare select").onchange = () => {
      $("#results").replaceChildren();
      $("#compare [name=base]").value = "";
      $("#compare [name=head]").value = "HEAD";
      loadBranches();
    };
    loadBranches();
  }
  if ($("#onlyPending")) $("#onlyPending").onchange = e => {
    for (const row of document.querySelectorAll('[data-pending="false"]')) row.hidden = e.target.checked;
  };
  if ($("#planFile")) $("#planFile").onchange = async e => {
    const file = e.target.files[0];
    if (!file) return;
    e.target.value = "";
    const field = $("#draft [name=manifest]");
    field.value = "";
    e.target.disabled = true;
    field.disabled = true;
    $("#draft button").disabled = true;
    try {
      if (file.size > 65536) throw Error("Use enterprise-review in the CLI for large manifests.");
      field.value = await file.text();
    } catch (err) {
      if (token === serial) fail(err);
    } finally {
      if (token === serial) {
        e.target.disabled = false;
        field.disabled = false;
        $("#draft button").disabled = false;
      }
    }
  };
  if (preview) preview.prepare(id);
  else followJobs();
  wireGraph();
  if (id === "review" && !info.enterprise) setupTeamReview();
  if ($("#fresh-filter")) $("#fresh-filter").onchange = e=>{
    for (const row of view.querySelectorAll("[data-freshness]")) row.hidden=!!e.target.value && row.dataset.freshness!==e.target.value;
  };
  if ($("#trace-filter")) $("#trace-filter").oninput = e=>{
    for (const row of view.querySelectorAll("[data-trace]")) {
      const t=info.traces[row.dataset.trace];
      row.hidden=![t.trace,t.environment,t.services,t.http,t.errors?"error":"",new Date(t.latest/1e6).toISOString()].join(" ").toLowerCase().includes(e.target.value.toLowerCase().trim());
    }
  };
  if (id === "impact") setupImpact();
  if ($("#impact-changes")) $("#impact-changes").onclick=async e=>{
    const button=e.currentTarget;
    try {
      const {repositories,total}=await api("local_changes");
      if (!button.isConnected) return;
      if (repositories.some(r=>r.error)) throw Error("Git status incomplete. Check Team review.");
      if (!total) throw Error("No Git changes found. Browse Files to choose paths.");
      if (total>100) throw Error("More than 100 changes. Select a subset in Team review.");
      const field=$("#impact-paths");
      field.value=repositories.flatMap(r=>r.changes.map(f=>f.path)).join("\n");
      field.dispatchEvent(new Event("input",{bubbles:true}));
      $("#impact-status").textContent="Paths from Git status. Analysis uses indexed contents. Team review can check for edits since indexing.";
    } catch (err) { if (button.isConnected) $("#impact-error").textContent=err.message; }
  };
  if ($("#use-basket")) $("#use-basket").onclick = ()=>{
    if (!basket().size) { $("#impact-error").textContent="Add files to review from Files or Code search first."; return; }
    const field = $("#impact-paths");
    field.value=[...basket()].join("\n");
    field.dispatchEvent(new Event("input",{bubbles:true}));
  };
  if (id === "search") setupSearch($("#search"));
  if (!preview) window.scrollTo(0, 0);
}
let exportRows;
function exportPanel(rows) {
  exportRows = rows;
  return '<p><button data-export-page>Export this page · JSON</button> Review private paths, source and owners before sharing.</p>';
}
function openFinder() {
  showDetail('<h2>Find anything</h2>'+form("finder",prompt("query","File, symbol, service, package, route or page"),"Find")+'<div id="found"></div>');
  $("#finder input").focus();
}
async function findAnything(query) {
  const target = $("#found");
  const matches = v=>v.toLowerCase().includes(query.toLowerCase());
  const [files,symbols,services,links,packages] = await Promise.all([
    api("browse",{view:"files",filters:{query}}),api("browse",{view:"symbols",filters:{query}}),
    api("services",{query}),api("browse",{view:"links",filters:{query}}),
    preview ? {packages:[]} : api("inventory",{query})]);
  const group = (name,rows,total=rows.length)=>rows.length ? `<h3>${name} · ${Math.min(5,rows.length)} of ${total}</h3>`+rows.slice(0,5).join(" ") : "";
  target.innerHTML = group("Pages",Object.entries(pages).filter(([id,[name]])=>(!preview||preview.pages.includes(id))&&matches(name)).map(([id,[name]])=>jump(id,name)))+
    group("Files",files.items.map(f=>fileButton(f,f.path)),files.total)+
    group("Symbols",symbols.items.map(s=>fileButton(s,s.name+" · "+s.path,s.line)),symbols.total)+
    group("Services",services.items.map(s=>`<button data-service="${esc(s.root)}">${esc(s.service)}</button>`),services.total)+
    group("Routes and links",links.items.map(e=>`<button data-focus="${esc(matches(e.source)?e.source:e.target)}">${esc(nodeLabel(e.source)+" → "+nodeLabel(e.target))}</button>`),links.total)+
    group("Packages",packages.packages.map(k=>`<button data-package="${esc(k)}">${esc(k)}</button>`),packages.total) || empty();
}
function fail(err) {
  if (dialog.open) {
    let error = $("#detail [role=alert]");
    if (!error) {
      error = document.createElement("p");
      error.setAttribute("role","alert");
      $("#detail").prepend(error);
    }
    error.textContent = err.message;
    error.scrollIntoView();
    return;
  }
  $("#error").textContent = err.message;
  $("#error").scrollIntoView();
}
async function select(k) {
  await render("home", "", 0, false, k);
}
project.onchange = () => select(project.value).catch(fail);
if (!preview) window.addEventListener("beforeunload", e => {
  if (editedTeamDraft()) e.preventDefault();
});
document.onkeydown = (e) => {
  if (e.isComposing) return;
  const shortcut = (e.metaKey || e.ctrlKey) && (e.key.toLowerCase() === "k" || e.shiftKey && e.key.toLowerCase() === "f");
  if (shortcut && !dialog.open) {
    e.preventDefault();
    if (e.key.toLowerCase()==="k") return openFinder();
    const query = $("#search textarea");
    if (query) query.focus();
    else render("search").catch(fail);
  }
  if (e.key === "Enter" && !e.shiftKey && e.target.matches("#search textarea")) {
    e.preventDefault();
    const form = e.target.form;
    if (!form.querySelector("button").disabled) form.requestSubmit();
  }
  if (["Enter"," "].includes(e.key) && e.target.matches("svg [data-node]")) {
    e.preventDefault();
    e.target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  }
};
let requestId = 0;
document.addEventListener("input", (e) => {
  const form = e.target.form;
  if (!form || !["search","draft","path"].includes(form.id)) return;
  if (form.id === "draft" && !info.enterprise) return;
  requestId++;
  $(form.id === "path" ? "#pathResult" : "#results").replaceChildren();
  $("#error").textContent = "";
});
const previousDetails = [];
function showDetail(html) {
  const detail = $("#detail");
  if (dialog.open) {
    previousDetails.push([detail.innerHTML,dialog.scrollTop]);
    if (previousDetails.length > 12) previousDetails.shift();
  } else previousDetails.length = 0;
  detail.innerHTML = (previousDetails.length ? '<button data-back>← Back</button>' : "") + html;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
document.onclick = async (e) => {
  const b = e.target.closest("button,[data-node]");
  if (!b) return;
  const d = b.dataset,
    token = serial;
  try {
    if (d.pinned) {
      const line = Number(d.line);
      const repository = $("#compare select").value;
      b.disabled=true;
      const original=b.textContent;
      b.textContent="Reading pinned revision…";
      let source;
      try { source=await api("compare_source", {repository, ref:d.pinned, path:d.sourcePath, line}); }
      finally { b.textContent=original; b.disabled=false; }
      if (token===serial && b.isConnected) showDetail(`<h2>${esc(source.path)}</h2><p>Commit <code>${esc(source.commit)}</code></p>` +
        numberedLines(source.untrusted_lines,source.line,line) + "<p>Indexed excerpt · lines limited to 400 characters.</p>");
    }
    if (b.id === "guide") {
      const name = "guide:" + key;
      localStorage[name] = localStorage[name] === "done" ? "" : "done";
      await render();
    }
    if ("back" in d && previousDetails.length) {
      const [html,top] = previousDetails.pop();
      $("#detail").innerHTML = html;
      if (!previousDetails.length) $("#detail [data-back]")?.remove();
      dialog.scrollTop = top;
      return;
    }
    if (d.draftPath) {
      if (/[\r\n]/.test(d.draftPath)) throw Error("Review requires one path per line.");
      if (!$("#review-paths")) await render("review");
      if (page !== "review") return;
      dialog.close();
      const form = $("#draft"), field = form.elements.paths;
      if (!info.enterprise) form.reset();
      field.value = d.draftPath;
      field.dispatchEvent(new Event("input", {bubbles: true}));
      if (info.enterprise && !preview) $("#draft [name=manifest]").focus();
      else form.requestSubmit();
      return;
    }
    if (d.catalogSection) {
      const filters = catalogFilters($("#catalog-filter"));
      if (filters.kind !== d.catalogSection) {
        await render("api", {...filters, filters:{}, kind: d.catalogSection, method: ""});
        $(`[data-catalog-section="${d.catalogSection}"]`)?.focus({preventScroll: true});
      }
      return;
    }
    if ("catalogReset" in d) {
      const kind = currentFilter.kind;
      await render("api", {kind});
      $("#catalog-filter [name=query]")?.focus({preventScroll: true});
      return;
    }
    if ("clearBasket" in d) {
      basket().clear();
      syncBasket();
    }
    if (d.page) {
      const state = b.closest("nav") && positions.get(key+":"+d.page);
      if (state && page!==d.page) {
        await render(d.page,state.filter,state.offset,state.detail);
        window.scrollTo(0,state.top);
      } else await render(d.page);
    }
    if ("map" in d) await render("links",{service:d.map});
    if ("find" in d) openFinder();
    if ("ignore" in d) {
      const filters = Object.fromEntries(new FormData($("#filter")));
      filters.ignored = d.ignore ? [...changedPaths(filters.ignored || ""),d.ignore].join("\n") : "";
      await render("health",filters,0,currentDetail);
    }
    if (d.area) await render("health",{service:d.area},0,currentDetail);
    if ("startComparison" in d) {
      const paths=exportRows.changed.map(p=>exportRows.prefix+p);
      if (!paths.length || paths.length>100 || paths.some(p=>/[\r\n]/.test(p))) throw Error("Select 1 to 100 changed files individually.");
      await render("review");
      if (page!=="review") return;
      $("#review-paths").value=paths.join("\n");
      $("#review-paths").dispatchEvent(new Event("input",{bubbles:true}));
      $("#review-extra-paths").open=true;
      $("#draft").requestSubmit();
    }
    if ("selectHits" in d) {
      const paths = new Set([...basket(), ...Array.from(document.querySelectorAll("#results [data-pick]"),b=>b.dataset.pick)]);
      if (paths.size>100) throw Error("Review up to 100 files at once.");
      baskets.set(key,paths);
      syncBasket();
    }
    if (d.pick) {
      if (basket().has(d.pick)) basket().delete(d.pick);
      else if (basket().size>=100) throw Error("Review up to 100 files at once.");
      else basket().add(d.pick);
      syncBasket();
    }
    if ("basket" in d) {
      const paths = [...basket()];
      const fresh = page!=="review";
      if (fresh) await render("review");
      if (page!=="review") return;
      const field = $("#draft").elements.paths;
      field.value = [...new Set([...changedPaths(fresh ? "" : field.value),...paths])].join("\n");
      field.dispatchEvent(new Event("input",{bubbles:true}));
      if ($("#review-extra-paths")) $("#review-extra-paths").open = true;
      field.focus();
    }
    if ("exportPage" in d) download(page+".json",JSON.stringify(exportRows,null,2));
    if ("list" in d) {
      const state = listPositions.get(key+":"+page);
      await render(page,state?.filter,state?.offset);
    }
    if (d.endpoint) {
      const input = $("#path").elements.namedItem(d.endpoint);
      input.value = d.value;
      input.dispatchEvent(new Event("input", {bubbles:true}));
      dialog.close();
      input.focus();
    }
    if (d.searchPage && searchRun) {
      const {args, cursors, next} = searchRun;
      b.disabled = true;
      $("#error").textContent = "";
      try {
        await showSearch(args, d.searchPage === "next" ? [...cursors, next] : cursors.slice(0, -1), true);
      } finally {
        b.disabled = false;
      }
    }
    if (d.symbols) await render("symbols", "", 0, d.symbols);
    if (d.section) await render(page,"",0,d.section);
    if (d.unit) await render("architecture",d.unit,0,currentDetail);
    if ("folder" in d) await render("files", {folder: d.folder});
    if ("status" in d) await render("files", {status: d.status});
    if ("file" in d || d.impactFile) {
      const showSource = b.closest(".test-details, .source-pages, .catalog-evidence, .review-findings, .impact-citations") || Number(d.line) > 1;
      const line = Number(d.line || 1), offset = Number(d.start || 0);
      const review = await api("file_review", {path: d.file || d.impactFile, line, offset, digest: d.digest || null});
      if (token !== serial) return;
      showDetail(reviewPage(review, offset, line));
      if (showSource) $(".file-review mark")?.scrollIntoView({block:"center"});
    }
    if ("service" in d) await render("services", d.service, 0, true);
    if (d.dependency) await render("packages",{query:d.dependency});
    if ("package" in d) await render("packages", d.package, 0, true);
    if ("offset" in d) await render(page, currentFilter, Number(d.offset), currentDetail);
    if ("filter" in d) await render("links", d.filter);
    if (d.focus) await render("links",{focus:d.focus});
    if (d.workspace) await render(d.view,"",0,false,d.workspace);
    if (d.open) await select(d.open);
    if (
      d.remove &&
      confirm(
        "Remove " +
          label(d.remove) +
          " from the list? The source and private index will remain on disk.",
      )
    ) {
      await api("remove", {}, "", d.remove);
      if (d.remove === key) await select("demo");
      else await render("repos");
    }
    if (d.cancel) {
      b.disabled = true;
      await api("cancel", {}, d.job, d.cancel);
      b.textContent = "Cancelling…";
    }
    if (d.removeExport && confirm("Remove all links for this export? Keep its JSON to restore it by reimporting.")) {
      await api("remove_export",{provider:d.removeExport,artifact:d.artifact});
      if (token===serial) await render("tools");
    }
    if (d.refresh) {
      if (d.tree!==undefined && !confirm("Use "+d.tree+" for "+d.group+" and refresh the whole workspace? The previous worktree leaves the index. Your files and local edits stay on disk.")) return;
      b.disabled = true;
      const args = d.tree !== undefined
        ? { switch: [d.group, d.tree] }
        : d.repo === undefined ? {} : { repos: [d.repo] };
      watchJob(d.refresh, null, args);
    }
    if (d.copy) {
      await navigator.clipboard.writeText(d.copy);
      b.textContent = "Copied";
    }
    if (b.id === "copy") {
      await navigator.clipboard.writeText(
        JSON.stringify({ mcpServers: { depvoyage: info.mcp } }, null, 2),
      );
      b.textContent = "Copied";
    }
    if (b.id === "close") dialog.close();
    if (d.nodeImpact) {
      const offset = Number(d.start || 0);
      const result = await api("impact_summary",{node:d.nodeImpact,limit:10,offset});
      if (token !== serial) return;
      const step = (pos,title)=>`<button data-node-impact="${esc(d.nodeImpact)}" data-start="${pos}">${title}</button>`;
      showDetail("<h2>Impact · "+esc(nodeLabel(d.nodeImpact))+"</h2>"+impactBody(result)+
        (offset ? step(offset-10,"Previous") : "")+(result.next_offset!=null ? step(result.next_offset,"Next") : "")+more(result));
    }
    if (d.node) {
      const edgesFor = items => items.length ? items.map(e =>
        `<div class="list">${badge(relation(e.relation))} ${esc(nodeLabel(e.target===d.node ? e.source : e.target))}
        <br>${e.digest && !e.path.startsWith("@") ? fileButton(e,e.path+":"+e.line,e.line) : esc(e.path)}
        ${e.body ? "<details><summary>Source</summary><pre>"+esc(e.body)+"</pre></details>" : ""}</div>`).join("") : "<p>None indexed</p>";
      const r = await api("expand_node", { node: d.node });
      if (token !== serial) return;
      showDetail(
        "<h2>" +
        esc(nodeLabel(d.node)) +
        "</h2>" +
        limited(r) +
        `<button data-node-impact="${esc(d.node)}">Impact of changing this</button>`+
        "<h3>Callers & incoming links</h3>" + (edgesFor(r.evidence.filter(e=>e.target===d.node))) +
        "<h3>Callees & outgoing links</h3>" + (edgesFor(r.evidence.filter(e=>e.source===d.node))) +
        [...new Map(r.evidence.filter(e=>e.digest && !e.path.startsWith("@")).map(e=>[e.path,e])).values()].map(e=>"<p>"+esc(e.path)+"</p>"+fileActions(e)).join("") +
        '<button data-focus="' +
        esc(d.node) +
        '">Focus graph</button> <button data-copy="' +
        esc(d.node) +
        '">Copy node ID</button>' +
        ($("#path") ? ` <button data-endpoint="node" data-value="${esc(d.node)}">Use as start</button>
          <button data-endpoint="end" data-value="${esc(d.node)}">Use as end</button>` : ""));
    }
    if (d.trace !== undefined) {
      const request = ++requestId;
      const { trace, environment } = info.traces[d.trace];
      const results = $("#results");
      $("#error").textContent = "";
      for (const choice of view.querySelectorAll("[data-trace]")) {
        choice.setAttribute("aria-pressed", choice === b);
      }
      results.innerHTML = '<p role="status">Reading trace…</p>';
      let r;
      try {
        r = await api("diagnose_incident", { trace, environment });
      } catch (err) {
        if (token === serial && request === requestId) {
          results.replaceChildren();
          fail(err);
        }
        return;
      }
      if (token !== serial || request !== requestId) return;
      results.innerHTML = incidentResult(trace, environment, r);
      const heading = results.querySelector("h2");
      heading.tabIndex = -1;
      heading.focus({preventScroll: true});
      results.scrollIntoView({block:"start"});
    }
  } catch (err) {
    if ((d.file || d.impactFile) && dialog.open) dialog.close();
    fail(err);
    if (d.refresh) {
      b.disabled = false;
      b.textContent = "Retry";
    }
  }
};
document.onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target,
    id = f.id,
    request = ++requestId,
    token = serial,
    a = Object.fromEntries(new FormData(f)),
    btn = f.querySelector("button"),
    old = btn.textContent;
  btn.disabled = true;
  btn.textContent = id === "add" ? "Indexing…" : "Working…";
  $("#error").textContent = "";
  $("#results").innerHTML = "";
  if (id === "path") $("#pathResult").replaceChildren();
  try {
    if (id === "add") {
      const scope = {repos_only:a.scope==="git"};
      const scan = await api("preview_scope",scope,a.path);
      if (token!==serial || !confirm(`Index ${scan.count} supported files under ${a.path}?
Repositories · ${scan.repositories.join(", ") || "None"}
Included · ${scan.only?.join(", ") || "All folders in scope"}
Skipped · ${scan.skipped.unsupported_files} unsupported files
Excluded directories · ${scan.exclude.join(", ")}
Examples
${scan.examples.join("\n")}

This stores searchable source in a private local index.`)) return;
      const r = await api("start_add", scope, a.path);
      await watchJob(r.key, token);
    }
    if (["graphify", "repowise"].includes(id)) {
      const input = {provider:id, attest:a.attest==="on"};
      const plan = await api("import",{...input,preview:true},a.path);
      if (token!==serial || !confirm(`Replace the ${id} projection?
${plan.links} links · ${plan.added} added · ${plan.removed} removed · ${plan.skipped} skipped · ${plan.duplicates} duplicates
Artifact SHA-256 · ${plan.artifact}
Keep the previous JSON to restore it.`)) return;
      const result = await api("import",{...input,artifact:plan.artifact,generation:plan.generation},a.path);
      if (token !== serial) return;
      await render("tools");
      $("#results").innerHTML = note(
        result.links +
          " links imported · " +
          result.skipped +
          " skipped · " +
          result.removed +
          " removed",
        result.skipped ? "warn" : "",
      );
      $("#results").scrollIntoView();
    }
    if (id === "draft") {
      const paths = changedPaths(a.paths);
      if (!paths.length || paths.length > 100) throw Error("Enter 1 to 100 file paths.");
      const result = await api("change_review", {paths, manifest:a.manifest});
      if (token === serial && request === requestId) showEnterpriseDraft(result);
    }
    if (id==="finder") await findAnything(a.query);
    if (id === "files") await render("files", Object.fromEntries(Object.entries(a).filter(([,v]) => v.trim())));
    if (id === "catalog-filter") {
      const focused = document.activeElement?.name;
      await render("api", catalogFilters(f));
      if (page === "api") {
        const field = $("#catalog-filter")?.elements.namedItem(focused || "query");
        field?.focus({preventScroll: true});
      }
    }
    if (id === "filter") await render(page,page==="architecture" ? a.query : a,0,currentDetail);
    if (id==="jump-line") {
      const line = Number(a.line);
      const review = await api("file_review",{path:f.dataset.path,digest:f.dataset.digest,line});
      if (token===serial && dialog.open) showDetail(reviewPage(review,0,line));
    }
    if (id === "compare") {
      btn.textContent="Indexing committed snapshots…";
      const r = await api("compare",a);
      if (token === serial && JSON.stringify(Object.fromEntries(new FormData(f))) === JSON.stringify(a))
        $("#results").innerHTML = comparison(r);
    }
    if (id === "path") {
      const r = await api("find_path", a);
      if (token !== serial || request !== requestId) return;
      $("#pathResult").innerHTML = panel(
        r.path_found ? "Path found" : "No path found in this search",
        limited(r) +
          (r.path_found && !r.evidence.length
            ? "Same node"
            : graph(r.evidence,true)+edges(r.evidence)),
      );
      wireGraph($("#pathResult"));
    }
    if (id === "search") {
      const args = {
        query: a.query, mode: a.mode, folder: a.folder, masks: a.masks,
        scope:a.scope, owner:a.owner, language:a.language, service:a.service, role:a.role,
        match_case: a.match_case === "on", whole_words: f.elements.whole_words.checked,
      };
      const recent = searchHistory.get(key) || [];
      const signature = JSON.stringify(args);
      searchHistory.set(key, [args, ...recent.filter(entry => JSON.stringify(entry) !== signature)].slice(0, 10));
      saveSearches();
      updateSearchHistory(f);
      await showSearch(args, [null], false, request);
    }
  } catch (err) {
    if (request === requestId && (token === serial || ["filter","files","import","catalog-filter"].includes(id))) fail(err);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
};
render(preview?.initial).catch((err) =>
  key === "demo" ? fail(err) : select("demo").catch(fail),
);
