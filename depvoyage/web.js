"use strict";
const $ = (s) => document.querySelector(s),
  view = $("#view"),
  project = $("#project"),
  dialog = $("dialog");
if (location.hash) {
  const [token, initial] = location.hash.slice(1).split(":");
  sessionStorage.token = token;
  if (initial) localStorage.project = initial;
  history.replaceState(null, "", "/");
}
let key = localStorage.project || "demo",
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
  files: ["Files", "M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h6"],
  services: ["Services", "M3 3h7v7H3zM14 14h7v7h-7zM6 10v7h8M14 6h6v4"],
  packages: ["Packages", "M3 6l9-4 9 4v12l-9 4-9-4zM3 6l9 5 9-5M12 11v11"],
  links: [
    "Dependency graph",
    "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4H6v4m6-4h6v4",
  ],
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
  .map(
    ([id, [title]]) =>
      (id === "home"
        ? "<small>EXPLORE</small>"
        : id === "repos"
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
const label = (k) =>
  k === "demo" ? "Commerce demo" : k === "shared" ? "Shared graph" : info.repos[k]?.split("/").pop();
async function api(action, args = {}, value = "", repo = key) {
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
function edges(items) {
  return (
    items
      .slice(0, 200)
      .map(
        (e) =>
          `<details><summary>${esc(e.source)}　${badge(e.relation)}　${esc(e.target)}</summary><p>${esc(e.path)}:${esc(e.line)}</p>${e.body ? "<pre>" + esc(e.body) + "</pre>" : raw(e)}</details>`,
      )
      .join("") || empty()
  );
}
function graph(items, large = false) {
  const core = items.filter((e) =>
    /^(handles|consumes|publishes|calls_)/.test(e.relation),
  );
  const selected = (!large && core.length ? core : items).slice(
    0,
    large ? 20 : 10,
  );
  if (!selected.length) return empty();
  const nodes = new Map(),
    lines = [];
  function add(id) {
    if (!nodes.has(id)) nodes.set(id, { id, rank: 0 });
    return nodes.get(id);
  }
  for (const e of selected) {
    let a = add(e.source),
      b = add(e.target);
    if (["handles", "consumes", "mentions"].includes(e.relation))
      [a, b] = [b, a];
    lines.push([a, b, e.relation]);
  }
  for (let i = 0; i < 5; i++)
    for (const [a, b] of lines)
      if (a !== b) b.rank = Math.min(5, Math.max(b.rank, a.rank + 1));
  const columns = [
    ...new Set(Array.from(nodes.values(), (n) => n.rank)),
  ].sort();
  const groups = columns.map((col) =>
    [...nodes.values()].filter((n) => n.rank === col),
  );
  const w = columns.length * 186,
    h = Math.max(290, ...groups.map((g) => g.length * 96));
  groups.forEach((g, i) =>
    g.forEach((n, j) => {
      n.x = 93 + i * 186;
      n.y = ((j + 0.5) * h) / g.length;
    }),
  );
  const links = lines
    .map(([a, b, rel]) => {
      const x = (a.x + b.x) / 2;
      const sign = Math.sign(b.x - a.x);
      const dx = sign ? sign * 75 : 0,
        dy = sign ? 0 : Math.sign(b.y - a.y) * 30;
      return `<path d="M${a.x + dx} ${a.y + dy} C${x} ${a.y + dy} ${x} ${b.y - dy} ${b.x - dx} ${b.y - dy}" marker-end="url(#arrow)" stroke="#93a5c6" stroke-width="2" fill="none"><title>${esc(rel)}</title></path>`;
    })
    .join("");
  const boxes = [...nodes.values()]
    .map(({ id, x, y }) => {
      const type = id.split(":")[0],
        color =
          {
            topic: "#c88420",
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
  return `<div class="canvas ${large ? "large" : ""}"><svg viewBox="0 0 ${w} ${h}" aria-label="Dependency map"><defs><marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#8294b6"/></marker></defs>${links + boxes}</svg><div class="controls"><button data-zoom="1.3" aria-label="Zoom out">−</button> <button data-zoom="0">Fit</button> <button data-zoom="0.75" aria-label="Zoom in">+</button></div></div><div class="legend"><span><i class="blue"></i>Routes</span><span><i class="violet"></i>Code & other</span><span><i class="gold"></i>Topics</span><span><i></i>URLs</span> · ${selected.length} links shown</div>`;
}
function wireGraph() {
  const svg = $(".canvas svg");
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
  document.querySelectorAll("[data-zoom]").forEach(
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
  if (key === "shared") return panel("Shared graph", jump("freshness", "Check synchronization") + jump("services", "Explore services"));
  const hidden = localStorage["guide:" + key] === "done";
  const steps = hidden
    ? ""
    : '<ol><li>' +
      (key === "demo"
        ? jump("repos", "Add a local workspace") + " or run <code>depvoyage init</code> in your project."
        : jump("repos", "Refresh after edits") + " or keep <code>depvoyage refresh --watch</code> running in your project.") +
      "</li>" +
      "<li>Check Index health below for skipped files and parser errors.</li>" +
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
    `<details><summary>Skipped inputs · ${total.toLocaleString()} unsupported ${total === 1 ? "file" : "files"}</summary>` +
    (total
      ? formats
        ? `<p>Unsupported files by extension</p><div class="skip-counts">${rows(formats)}</div>`
        : "<p>Run a full workspace refresh to see counts by extension.</p>"
      : "") +
    (Object.keys(folders).length
      ? `<p>Skipped folders (contents excluded from file counts)</p>${rows(folders)}`
      : "") +
    "</details>"
  );
}

function overview(items) {
  const s = info.status.native,
    c = info.counts;
  const metrics = [
    ["files", "Indexed files", s.files],
    ["links", "Relationships", Object.values(c).reduce((a, b) => a + b, 0)],
    ["api", "HTTP routes", (c.handles || 0) + (c.defines_operation || 0)],
    [
      "traces",
      "Traces",
      info.traces.length > 100 ? "100+" : info.traces.length,
    ],
  ];
  const cards = metrics
    .map(
      ([id, title, n]) =>
        `<button class="tile" data-page="${id}">${title}<strong>${n.toLocaleString()}</strong><span>${icon(id)}</span></button>`,
    )
    .join("");
  const health = [
    ["Parse errors", s.parse_errors, "errors"],
    ["Unresolved targets", s.unresolved_targets, "unresolved"],
    ["Source search", s.source_search ? "Enabled" : "Disabled"],
  ]
    .map(
      ([l, n, status]) => status
        ? `<button class="list row" data-status="${status}">${l} ${badge(n, n ? "bad" : "good")}</button>`
        : `<div class="list row">${l} ${badge(n)}</div>`,
    )
    .join("");
  return (
    (key === "demo"
      ? '<div class="notice row">Explore a sample order cancellation across three services.' +
        jump("impact", "Try impact analysis") +
        "</div>"
      : "") +
    setupGuide() +
    '<div class="metrics">' +
    cards +
    '</div><div class="grid">' +
    panel("Dependency map", graph(items), jump("links", "Explore graph")) +
    panel(
      "Index health",
      health +
        "<p>Last indexed</p><b>" +
        esc(new Date(s.last_completed_refresh).toLocaleString()) +
        "</b><p>" +
        esc(info.coverage) +
        "</p>" +
        (s.skipped ? skippedInputs(s.skipped) : ""),
    ) +
    "</div>" +
    panel(
      "Indexed folders",
      info.folders
        .slice(0, 100)
        .map(
          (f) =>
            `<button class="list row" data-folder="${esc(f.folder)}"><b>${esc(f.folder)}</b><span>${f.files} files　${badge(f.errors ? f.errors + " errors" : "Parsed", f.errors ? "bad" : "good")}　→</span></button>`,
        )
        .join("") || empty(),
      info.folders.length > 100 ? "First 100" : "",
    )
  );
}
const watching = new Map();

function jobControls(id, job) {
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
        else if (page === "repos" || (page === "home" && key === id)) await render(page);
        break;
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
            `<div class="list"><div class="row"><div><b>${esc(label(id))}</b><p>${esc(path)}</p></div><div><button data-open="${id}">Open</button> <button data-refresh="${id}">Reindex all</button> <button data-remove="${id}">Remove</button></div></div>${checkoutList(id)}</div>`,
        )
        .join("") ||
        "<p>Start with the commerce demo or add your first local folder above.</p>",
    ) +
    panel(
      "Setup guide",
      "<p>1. Add a folder, then check Index health for parser errors.</p><p>2. Select a node on the graph to see the source of a connection.</p><p>3. Reindex after edits. The dashboard reads the latest saved index for each query.</p><p>For Java, Kotlin, JavaScript, TypeScript, Go and YAML, run these commands in the DepVoyage checkout. Stop the old server first, then reindex your project.</p><pre>python3.13 -m venv .venv\n.venv/bin/python -m pip install -r requirements/languages.txt\n.venv/bin/python -m depvoyage.web</pre>",
    )
  );
}
function tools() {
  return (
    ["Graphify", "RepoWise"]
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
            (key === "demo" || key === "shared"
              ? "<p>Add a workspace to connect exports.</p>"
              : form(
                  provider,
                  '<label><input type="checkbox" name="attest" required> I verified this export matches these indexed files.</label>' +
                    prompt(
                      "path",
                      provider === "graphify"
                        ? "Path to graph.json"
                        : "Path to contracts.json",
                    ),
                  "Import export",
                )),
        );
      })
      .join("") +
    panel(
      "MCP server",
      "<p>Copy this configuration into your coding agent. The stdio server starts when the agent connects. This grants read access to the whole selected index.</p>" +
        raw({ mcpServers: { depvoyage: info.mcp } }) +
        '<button id="copy">Copy configuration</button>',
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

function filesPage(data, filters, offset) {
  const options = [["all", "All files"], ["errors", "Parse errors"], ["unresolved", "Unresolved calls"]];
  const controls = form("files",
    prompt("query", "Filter paths", filters.query, false) +
    prompt("folder", "Folder · use . for root", filters.folder, false) +
    '<select name="status" aria-label="Coverage">' +
    options.map(([k, v]) => `<option value="${k}" ${filters.status === k ? "selected" : ""}>${v}</option>`).join("") +
    "</select>", "Filter");
  const rows = data.files.map((f) =>
    `<button class="list row file-row" data-file="${esc(f.path)}" data-digest="${esc(f.digest)}">
      <span><b>${esc(f.path)}</b><small>${esc(f.service)} · ${esc(f.owners.join(", ") || "No owner recorded")}</small></span>
      <span>${f.error ? badge("Parse error", "bad") : ""} ${f.unresolved ? badge(f.unresolved + " unresolved", "warn") : ""}
      ${badge(f.source_available ? "Source" : "Metadata only")} →</span></button>`
  ).join("");
  return panel("Indexed files", controls + (rows || "<p>No matching indexed files.</p>") +
    pager(offset, data.next_offset, 25), badge(data.total + " matches") + jump("files", "Reset"));
}

function impactBody(r) {
  const links = (facts) => facts.map((e) =>
    fileButton(e, e.path + ":" + e.line + " · " + e.relation, e.line)).join(" ");
  const issues = [
    ...r.search_incomplete.map((s) => s.replaceAll("_", " ")),
    r.parse_errors.in_scope && r.parse_errors.in_scope + " parse errors in reached services",
    r.unresolved_calls.total && r.unresolved_calls.total + " unresolved calls across the index",
  ].filter(Boolean);
  const groups = r.groups.map((g) =>
    `<div class="list"><b>${esc(g.service)}</b> · ${esc(g.owners.join(", ") || "No owner recorded")}<br>${links(g.evidence)}</div>`
  ).join("");
  return `${badge(r.totals.own_service_files + " local files")} ${badge(r.totals.services + " other services")} ${badge(r.totals.teams + " teams")}
    ${issues.length ? note(issues.join(" · "), "warn") : ""}
    <p>Visible candidates only. Missing links can hide dependencies.</p>
    ${links(r.own_service_evidence)}
    ${groups || "<p>No other services found on this page.</p>"}`;
}

function reviewPage(data, offset, line) {
  const {file: f, impact: r, source, history} = data;
  const mcp = JSON.stringify({name: "impact_summary", arguments: {path: f.path, limit: 10, offset}});
  const step = (pos, text) => `<button data-file="${esc(f.path)}" data-digest="${esc(f.digest)}" data-line="${line}" data-start="${pos}">${text}</button>`;
  const commits = history.commits.map((c) =>
    `<p><code>${esc(c.commit.slice(0, 10))}</code> · ${esc(c.committed_at.slice(0, 10))} ${esc(c.untrusted_subject)}</p>`
  ).join("");
  return `<div class="file-review"><h2>${esc(f.path)}</h2>
    <p>${esc(f.service)} · ${esc(f.owners.join(", ") || "No owner recorded")}</p>
    ${f.error ? note(f.error, "bad") : ""}
    <h3>Change impact</h3>
    ${impactBody(r)}
    <div class="row">${offset ? step(offset - 10, "← Previous") : ""}${r.next_offset != null ? step(r.next_offset, "Next →") : ""}</div>
    <h3>Indexed source preview</h3>
    ${source ? "<pre>" + source.untrusted_lines.map((s, i) => String(i + line).padStart(4) + "  " + esc(s)).join("\n") + "</pre>" +
      (source.clipped ? "<p>Long lines clipped at 400 characters.</p>" : "") :
      "<p>Source was not retained for this file.</p>"}
    <details><summary>Recent commits · ${history.commits.length}</summary>
      ${commits || "<p>No history in this snapshot. Use a Git snapshot to include commit history.</p>"}</details>
    <h3>Repeat this analysis</h3>
    <div class="row"><button data-copy="${esc(data.cli)}">Copy CLI command</button>
    <button data-copy="${esc(mcp)}">Copy MCP call parameters</button></div>
    ${more(r)}</div>`;
}

function catalogPage(data, query, offset) {
  const items = data.services.map((s) =>
    `<button class="list row" data-service="${esc(s.root)}">
      <span><b>${esc(s.service)}</b><br>${esc(s.root || "Project root")} · ${s.files} files</span>
      <span>${esc(s.owners.join(", ")) || badge("No owner", "warn")} →</span></button>`
  ).join("");
  return panel("Service catalog", form("filter", prompt("query", "Filter services", query, false), "Filter") +
    (items || empty()) + pager(offset, data.next_offset, 50),
    badge(data.total + " services") + badge(data.unowned + " unowned", data.unowned ? "warn" : "good"));
}

function mapPage(data, offset) {
  const r = data.impact;
  const lane = (title, peers) => `<div><h3>${title} · ${peers.length}</h3>` +
    (peers.map((s) => `<button class="list" data-service="${esc(s.root)}"><b>${esc(s.service)}</b><br>${esc(s.contract)}</button>`).join("") || "<p>No direct links found</p>") + "</div>";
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
    ${esc(g.owners.join(", ")) || badge("No owner", "warn")}
    <p>${g.files} files · ${g.hops} graph steps · ${esc(g.relations.join(", "))}</p>` +
    g.evidence.map((f) => fileButton(f, f.path + ":" + f.line, f.line)).join(" ") + "</div>"
  ).join("");
  const local = r.own_service_evidence.map((f) =>
    fileButton(f, f.path + ":" + f.line + " · " + f.relation, f.line)
  ).join(" ");
  return panel("Service dependencies", map + "<p>Arrows point from caller to provider. Select a service to explore its connections.</p>", jump("services", "Catalog")) +
    panel("Impact coverage", (issues.length ? note(issues.join(" · "), "warn") : "") +
      (local ? `<p>Within this service · ${r.totals.own_service_files} files</p>${local}` : "") +
      `<p>${r.totals.services} other services · ${r.totals.teams} teams · ${r.totals.files} external files</p>` +
      (rows || "<p>No dependent services found. Missing links can hide dependencies.</p>") +
      pager(offset, r.next_offset, 50) + more(r),
      badge(r.complete ? "Traversal finished" : "Partial traversal", r.complete ? "" : "warn"));
}

function packagesPage(data, query, offset) {
  if (data.usage) {
    const versions = Object.entries(data.services_by_version).map(([v, n]) =>
      `<div class="list row"><b>${esc(v)}</b>${badge(n + (n === 1 ? " service" : " services"))}</div>`).join("");
    const rows = data.usage.map((u) =>
      `<button class="list row" data-filter="${esc(u.path)}"><span><b>${esc(u.service)}</b> · ${esc(u.owners.join(", ") || "No owner")}<br>${esc(u.path)}:${u.line}</span>${badge(u.version || "Unspecified")}</button>`).join("");
    return panel(data.package, versions + "<p>" + esc(data.scope) + "</p>", jump("packages", "Inventory")) +
      panel("Declarations", rows + pager(offset, data.next_offset, 50), badge(data.total));
  }
  return panel("Package inventory", form("filter", prompt("query", "Filter packages", query, false), "Filter") +
    (data.packages.map((pkg) => `<button class="list row" data-package="${esc(pkg)}">${esc(pkg)}<span>Versions →</span></button>`).join("") ||
      "<p>No matching package declarations. Include dependency manifests in the index.</p>") +
    pager(offset, data.next_offset, 50));
}

function freshnessPage(data) {
  const time = (stamp) => stamp ? esc(new Date(stamp).toLocaleString()) : "Unavailable";
  const hub = data.mode === "hub";
  const rows = data.repositories.map((r) =>
    `<div class="list"><div class="row"><b>${esc(r.name)}</b>${badge(r.status, r.status === "indexed" ? "good" : "bad")}</div>
      <p>${hub ? "Published" : "Indexed"} ${time(r.published)} · ${esc(r.revision || (hub ? "No applied revision" : "Working tree"))}</p>
      ${r.target ? "<p>Waiting for " + esc(r.target) + "</p>" : ""}
      ${r.error ? note(r.error, "warn") : ""}</div>`).join("");
  const gaps = data.repositories.filter((r) => r.status !== "indexed").length;
  return panel(hub ? "Hub synchronization" : "Index status",
    (hub ? `<p>Environment · ${esc(data.environment || "Latest publications")} · Sequence ${esc(data.sequence)}</p>
      <p>Last successful sync · ${time(data.synced)}</p>` : "") +
    `<p>Last graph update · ${time(data.refreshed)}</p>` +
    (key === "shared" ? "<p>Read-only snapshot. Reload to see the latest local sync.</p>" :
      "<p>To inspect a synchronized graph, start the dashboard with <code>depvoyage web --graph /path/to/graph.sqlite</code>.</p>"),
    '<button data-page="freshness">Reload status</button>') +
    panel("Repository freshness", rows || "<p>No repository records in this index.</p>",
      badge(data.repositories.length + " repositories") + badge(gaps + " need attention", gaps ? "bad" : "good"));
}

let currentFilter = "", currentDetail = false;
async function render(id = "home", filter = "", offset = 0, detail = false) {
  currentFilter = filter;
  currentDetail = detail;
  const token = ++serial;
  page = id;
  $("#error").textContent = "";
  dialog.close();
  view.textContent = "Reading index…";
  const data = await api("summary", { workspaces: id === "repos" });
  if (serial !== token) return;
  info = data;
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
    files: "Select a file to check its owner, source and dependent services.",
    services: "Explore service ownership, direct links and downstream impact.",
    packages: "Compare declared dependency versions across services.",
    freshness: "Check publication times, pending revisions and stale repositories.",
    home: "Explore your services, dependencies and index health.",
    links:
      "Drag to pan, zoom with + and −, or select a node to inspect its connections.",
    api: "Inspect HTTP calls, endpoints, schemas, RPCs and message topics.",
    search: "Search the indexed source using ranked keywords or exact text.",
    impact:
      "Describe a change to find affected teams, files and external systems.",
    traces: "Select an indexed trace to inspect the failure and its callers.",
    repos: "Each workspace shares one index across its repositories.",
    tools: "Connect local exports and coding agents.",
  };
  let body = "";
  if (["home", "links", "api"].includes(id)) {
    const items = await api(id === "api" ? "api" : "links", {}, filter);
    if (serial !== token) return;
    body =
      id === "home"
        ? overview(items)
        : panel(
            id === "api" ? "API catalog" : "Find connections",
            form(
              "filter",
              prompt(
                "query",
                "Filter by node, path or relation",
                filter,
                false,
              ),
              "Filter",
            ) +
              (id === "links" ? graph(items, true) : "") +
              (items.length > 200
                ? note("Showing 200 results. Filter to narrow the list.")
                : "") +
              edges(items),
          );
  }
  if (id === "links")
    body =
      panel(
        "Trace a path",
        form(
          "path",
          prompt("node", "Start node ID") +
            prompt("end", "End node ID") +
            '<select name="direction" aria-label="Direction"><option>both</option><option>forward</option><option>backward</option></select>',
          "Find path",
        ),
      ) +
      '<div id="pathResult"></div>' +
      body;
  if (id === "files") {
    const filters = filter || {};
    body = filesPage(await api("list_files", {...filters, offset, limit: 25}), filters, offset);
  }
  if (id === "services") {
    body = detail
      ? mapPage(await api("service_map", { root: filter, offset }), offset)
      : catalogPage(await api("list_services", { ...(filter ? {query: filter} : {}), offset }), filter, offset);
  }
  if (id === "packages") {
    const data = detail
      ? await api("package_usage", { package: filter, offset })
      : await api("inventory", { query: filter, offset });
    body = packagesPage(data, filter, offset);
  }
  if (id === "freshness") body = freshnessPage(await api("freshness"));
  if (serial !== token) return;
  if (id === "repos") body = workspaces();
  if (id === "tools") body = tools();
  if (id === "search")
    body = panel(
      "Search code",
      form(
        "search",
        prompt("query", "Search code, symbols or file paths") +
          '<select aria-label="Search strategy" name="strategy"><option value="bm25">Keywords</option><option value="literal">Exact text</option></select>',
        "Search",
      ),
    );
  if (id === "impact")
    body = panel(
      "Proposed change",
      form(
        "impact",
        prompt(
          "requirement",
          "What do you want to change?",
          demo ? "Allow partial order cancellation" : "",
        ) +
          prompt(
            "conditions",
            "Conditions, comma separated",
            demo ? "paid, before_dispatch" : "",
            false,
          ),
        "Analyze impact",
      ), jump("files", "Review a specific file"),
    );
  if (id === "impact") {
    body += panel("Changed files",
      "<p>Paste up to 100 workspace-relative paths, one per line. This checks the indexed snapshot.</p>" +
      form("changed", '<textarea name="paths" aria-label="Changed file paths" rows="3" required placeholder="orders/api.py"></textarea>', "Check files"));
  }
  if (id === "traces")
    body = panel(
      "Recent traces",
      info.traces
        .slice(0, 100)
        .map(
          (t, i) =>
            `<button class="list row" data-trace="${i}">${badge(t.environment)} <code>${esc(t.trace)}</code> ${t.records} records →</button>`,
        )
        .join("") ||
        "<p>No indexed traces. Add normalized .incident.jsonl files under your repository folder and reindex.</p>",
    );
  view.innerHTML =
    '<div class="row"><h1>' +
    pages[id][0] +
    "</h1>" +
    (!demo && key !== "shared" && id === "home"
      ? '<button data-refresh="' + key + '">Reindex</button>'
      : "") +
    "</div><p>" +
    descriptions[id] +
    "</p>" +
    (info.status.native.parse_errors
      ? note("Partial index. Check parser errors below.", "warn") +
        more(info.status.native.error_samples)
      : "") +
    body +
    '<div id="results"></div>';
  followJobs();
  wireGraph();
  if (id === "search") $("form input").focus();
}
function fail(err) {
  $("#error").textContent = err.message;
  $("#error").scrollIntoView();
}
async function select(k) {
  key = k;
  localStorage.project = k;
  await render();
}
project.onchange = () => select(project.value).catch(fail);
document.onkeydown = (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === "k") {
    e.preventDefault();
    render("search").catch(fail);
  }
  if (e.key === "Enter" && e.target.matches("[data-node]"))
    e.target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
};
let lastPaths;
async function checkFiles(paths, offset = 0) {
  const token = serial;
  const r = await api("impact_summary", {paths, offset, limit: 10});
  if (token !== serial) return;
  lastPaths = paths;
  const step = (pos, label) => `<button data-changed="${pos}">${label}</button>`;
  $("#results").innerHTML = panel("File impact",
    (r.unknown_paths.length ? note("Missing from this index or outside scope · " + r.unknown_paths.join(", "), "warn") : "") +
    `<p>Changed services · ${esc(r.changed_services.join(", ") || "None found")}</p>
    <p>Owners · ${esc(r.changed_owners.join(", ") || "None recorded")}</p>
    ${impactBody(r)}
    <div class="row">${offset ? step(offset - 10, "← Previous") : ""}${r.next_offset != null ? step(r.next_offset, "Next →") : ""}</div>` +
    more(r));
  $("#results").scrollIntoView();
}
document.onclick = async (e) => {
  const b = e.target.closest("button,[data-node]");
  if (!b) return;
  const d = b.dataset,
    token = serial;
  try {
    if (b.id === "guide") {
      const name = "guide:" + key;
      localStorage[name] = localStorage[name] === "done" ? "" : "done";
      await render();
    }
    if (d.page) await render(d.page);
    if ("changed" in d) await checkFiles(lastPaths, Number(d.changed));
    if ("folder" in d) await render("files", {folder: d.folder});
    if ("status" in d) await render("files", {status: d.status});
    if ("file" in d) {
      const line = Number(d.line || 1), offset = Number(d.start || 0);
      const review = await api("file_review", {path: d.file, line, offset, digest: d.digest || null});
      if (token !== serial) return;
      $("#detail").innerHTML = reviewPage(review, offset, line);
      if (!dialog.open) dialog.showModal();
      dialog.scrollTop = 0;
    }
    if ("service" in d) await render("services", d.service, 0, true);
    if ("package" in d) await render("packages", d.package, 0, true);
    if ("offset" in d) await render(page, currentFilter, Number(d.offset), currentDetail);
    if ("filter" in d) await render("links", d.filter);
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
    if (d.refresh) {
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
    if (d.node) {
      const r = await api("expand_node", { node: d.node });
      if (token !== serial) return;
      $("#detail").innerHTML =
        "<h2>" +
        esc(d.node) +
        "</h2>" +
        limited(r) +
        edges(r.evidence) +
        '<button data-filter="' +
        esc(d.node) +
        '">Focus graph</button> <button data-copy="' +
        esc(d.node) +
        '">Copy node ID</button>';
      dialog.showModal();
    }
    if (d.trace) {
      const { trace, environment } = info.traces[d.trace],
        r = await api("diagnose_incident", { trace, environment });
      if (token !== serial) return;
      $("#results").innerHTML = panel(
        "Trace timeline",
        limited(r) +
          r.evidence
            .map(
              (f, i) =>
                '<div class="list">' +
                badge(f.service) +
                " " +
                esc(f.kind) +
                " · " +
                esc(f.signal || f.http_status || "") +
                (r.candidates.includes(i)
                  ? badge("Candidate failure", "bad")
                  : "") +
                "<p>" +
                esc(f.url) +
                "</p></div>",
            )
            .join("") +
          r.reconciliation
            .flatMap((a) => a.callers)
            .map((f) => "<p>Caller · " + esc(f.path) + ":" + f.line + "</p>")
            .join("") +
          more(r),
        badge(r.analysis.status),
      );
    }
  } catch (err) {
    if (d.file && dialog.open) dialog.close();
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
    token = serial,
    a = Object.fromEntries(new FormData(f)),
    btn = f.querySelector("button"),
    old = btn.textContent;
  btn.disabled = true;
  btn.textContent = id === "add" ? "Indexing…" : "Working…";
  $("#error").textContent = "";
  $("#results").innerHTML = "";
  try {
    if (id === "add") {
      const r = await api("start_add", {repos_only: a.scope === "git"}, a.path);
      await watchJob(r.key, token);
    }
    if (["graphify", "repowise"].includes(id)) {
      const result = await api(
        "import",
        { provider: id, attest: a.attest === "on" },
        a.path,
      );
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
    if (id === "changed") {
      const paths = [...new Set(a.paths.split(/\r?\n/).filter((p) => p.trim()))];
      if (!paths.length || paths.length > 100) throw Error("Enter 1 to 100 file paths.");
      await checkFiles(paths);
    }
    if (id === "files") await render("files", Object.fromEntries(Object.entries(a).filter(([,v]) => v.trim())));
    if (id === "filter") await render(page, a.query);
    if (id === "path") {
      const r = await api("find_path", a);
      if (token !== serial) return;
      $("#pathResult").innerHTML = panel(
        r.path_found ? "Path found" : "No path found in this search",
        limited(r) +
          (r.path_found && !r.evidence.length
            ? "Same node"
            : edges(r.evidence)),
      );
    }
    if (id === "search") {
      const r = await api("search_code", { ...a, limit: 25 });
      if (token !== serial) return;
      $("#results").innerHTML = panel(
        "Search results",
        limited(r) +
          (r.matches
            .map(
              (m) =>
                '<div class="list"><b>' +
                esc(m.path) +
                ":" +
                m.line +
                "</b> " + fileButton(m, "Review impact", m.line) + "<pre>" +
                esc(m.body) +
                "</pre></div>",
            )
            .join("") || empty()),
      );
    }
    if (id === "impact") {
      const r = await api("plan_business_change", {
        ...a,
        conditions: a.conditions
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      if (token !== serial) return;
      $("#results").innerHTML = panel(
        "Change review",
        limited(r) +
          (r.affected_files.length
            ? "<p>" + esc(r.affected_files.join(" · ")) + "</p>"
            : empty()) +
          r.owners.map((o) => badge(o.owner)).join(" ") +
          r.actions
            .map((s) => '<div class="list">' + esc(s) + "</div>")
            .join("") +
          edges(r.evidence) +
          more(r),
        badge(
          r.assessment.replaceAll("_", " "),
          r.blockers.length ? "bad" : "",
        ),
      );
    }
  } catch (err) {
    fail(err);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
};
render().catch((err) =>
  key === "demo" ? fail(err) : select("demo").catch(fail),
);
