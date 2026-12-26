"use strict";

// Review forms, draft editing and migration evidence for the shared dashboard UI.
function draftForm() {
  if (!info.enterprise) {
    const local = !preview && key in info.repos;
    const paths = `<label for="review-paths">${preview ? "Sample changed files" : local ? "Additional paths" : "Changed files"}</label>
      <textarea id="review-paths" name="paths" rows="2" spellcheck="false"
        aria-describedby="${preview ? "draft-error" : "draft-hint draft-error"}">${key === "demo" ? "orders/api.py" : ""}</textarea>
      ${preview ? "" : '<p id="draft-hint">Paste workspace-relative paths, one per line, or find indexed files below.</p>'}`;
    const fields = local ? `<div class="review-git-header row">
        <p id="review-selection" role="status"></p><button id="reloadChanges" type="button">Reload Git status</button>
      </div><label>Search all changes <input type="search" id="review-filter" placeholder="Repository, path or Git code"></label>
      <label>Review mode <select id="review-mode"><option value="">Indexed draft</option>
        <option value="before">Before change · HEAD</option><option value="proposed">Proposed change · working files</option>
        <option value="compare">Compare changes · HEAD to working files</option></select></label>
      <label><input type="checkbox" id="snapshot-details"> Include indexed branches, commits and file digests in Markdown</label>
      <p id="review-git-status" role="status"></p><div id="review-git-files"></div><div id="review-git-pages" class="row"></div>
      <details id="review-extra-paths"><summary>Add paths manually</summary>${paths}</details>` : paths;
    return panel(local ? "Local Changes" : "Choose changed files", (local ?
      "<p>Select files from your active Git checkouts. Compare working edits directly or refresh before building an indexed draft.</p>" : "") +
      "<p>DepVoyage builds the draft from indexed dependencies, owners and test candidates without an LLM.</p>" +
      form("draft", fields, "Build review draft") + '<p id="draft-error" role="alert"></p>' +
      (preview ? "" : `<details class="review-file-picker">
        <summary>Find indexed files</summary>
        ${form("review-file-search", '<label>File name or path <input type="search" name="query" required></label>', "Find files")}
        <p id="review-file-status" role="status"></p><ul id="review-file-matches"></ul>
      </details>`) + '<p id="draft-status" role="status"></p>') + historyPanel();
  }

  const fields = `<label>${preview ? "Commerce sample" : "Indexed paths · one per line"}
    <textarea name="paths" rows="2" required placeholder="orders/api.py">${key === "demo" ? "orders/api.py" : ""}</textarea></label>` +
    (preview ? "<p>Using the sample staging release and its expected revisions.</p>" : `<label>Expected revisions · JSON
      <textarea name="manifest" required rows="5" spellcheck="false"
        placeholder='{"environment":"","max_sync_age_seconds":3600,"repositories":{"orders":"…"}}'></textarea></label>
      <label>Load a release plan <input type="file" id="planFile" accept=".json"></label>
      <p>Paste or load an independent release plan. The report includes every repository on this host.</p>`);
  return panel("Check a release plan", form("draft", fields, "Check coverage") + '<p id="release-status" role="status"></p>',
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
  const values = () => rows.map(([s, input]) => [s.value, input.value]);
  let baseline = JSON.stringify(values());
  status.hasEdits = () => JSON.stringify(values()) !== baseline;
  const update = () => {
    const verified = rows.filter(([s, input]) => s.value === "Verified" && input.value.trim()).length;
    $("#progress").textContent = verified + " of " + rows.length + " verified with evidence";
  };
  update();
  for (const pair of rows) for (const field of pair) field.oninput = () => {
    status.textContent = status.hasEdits() ? "Unsaved notes" : "";
    update();
  };
  $("#saveNotes").onclick = () => {
    const notes = values();
    download("migration-notes.json", JSON.stringify({snapshot, notes}));
    baseline = JSON.stringify(notes);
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
      baseline = JSON.stringify(values());
      status.textContent = "Notes restored. Verify each reference before relying on it.";
    } catch {
      status.textContent = "Cannot restore notes. Choose a valid file for this change and snapshot.";
    }
  };
}

function showEnterpriseDraft({report, markdown, choices}) {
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
  if (!preview) wireDraftEditor(markdown, choices);
  if (p) $("#issuesOnly").onchange = e => {
    for (const row of document.querySelectorAll('[data-issue="false"]')) row.hidden = e.target.checked;
  };
  if (track) wireTracker(report);
  $(".review-counts").scrollIntoView({block:"nearest"});
}

function wireDraftEditor(markdown, entries = []) {
  const lines = markdown.split("\n");
  const citations = entries.map(({line, kind}) =>
    `<label><input type="checkbox" data-cite="${line}" checked> ${kind === "test" ? "Test" : "Source"} · ${esc(lines[line].slice(2))}</label>`);
  const editor = $("#markdown");
  if (citations.length) {
    editor.insertAdjacentHTML("beforebegin", `<details class="draft-choices">
      <summary>Choose citations and tests</summary>${citations.join("")}
      <button id="applyDraft">Regenerate from selection</button>
      <button id="undoDraft" disabled>Undo regeneration</button>
      <p role="status" id="draft-omitted"></p></details>`);
    let previous = markdown, saved, omissions = new Set();
    const restore = $("#undoDraft"), feedback = $("#draft-omitted");
    const boxes = [...document.querySelectorAll("[data-cite]")];
    restore.onclick = () => {
      if (editor.value !== previous && !confirm("Replace manual edits with the previous draft?")) return;
      editor.value = saved.value;
      previous = saved.previous;
      omissions = saved.omissions;
      for (const box of boxes) box.checked = !omissions.has(Number(box.dataset.cite));
      restore.disabled = true;
      feedback.textContent = "Previous draft restored.";
    };
    $("#applyDraft").onclick = () => {
      if (editor.value !== previous && !confirm("Replace manual edits with the selected evidence?")) return;
      const omitted = new Set(boxes.filter(box => !box.checked).map(box => Number(box.dataset.cite)));
      saved = {value:editor.value, previous, omissions};
      omissions = omitted;
      restore.disabled = false;
      feedback.textContent = counted(omitted.size, "item") + " omitted. Check the revised draft.";
      previous = lines.filter((line,i) => !omitted.has(i)).join("\n") +
        (omitted.size ? "\n\nSome citations or test suggestions were omitted by the reviewer." : "");
      editor.value = previous;
    };
  }
  if ($("#copy-review")) {
    const presets = {
      ...projectAdvice,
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

function previousContracts(r) {
  if (!r.removed_contracts?.length) return "";
  return `<section class="notice warn previous-contracts"><h3>Check previous callers</h3>
    <p>These contracts disappeared from the selected files. Check for moves before assuming a removal.
    Previous callers are excluded from current totals unless still linked.</p>
    ${r.removed_contracts.map(item => `<div class="list"><strong>${esc(item.target)}</strong>
      <p>Previously in <code>${esc(item.path)}:${item.line}</code> · ${esc(item.indexed_at)}</p>
      ${item.callers.length ? `<ul>${item.callers.map(site =>
        `<li>${esc(site.service)} · <code>${esc(site.path)}:${site.line}</code> · ${owners(site)}</li>`).join("")}</ul>` :
        "<p>No linked caller was recorded. Check the earlier revision.</p>"}</div>`).join("")}
    ${r.analysis.warnings.includes("prior_evidence_truncated") ? "<p>Previous evidence is truncated.</p>" : ""}</section>`;
}

function showTeamDraft({report, markdown, choices}) {
  const r = report.impact;
  const known = report.paths.filter(path => !r.unknown_paths.includes(path));
  const gapLabels = {
    depth_limit: "The dependency search reached its depth limit.",
    edge_limit: "The dependency search reached its link limit.",
    stale_repository: "A repository snapshot is stale. Check Hub & freshness.",
    parse_errors: "Some files in the affected services could not be parsed.",
    other_parse_errors: outsideErrors(r),
    compiler_gaps: compilerWarning(r),
    unresolved_calls: counted(r.unresolved_calls.total, "call") + " could not be linked across the index.",
    missing_owners: "Some affected services have no recorded owner.",
    more_services: "Showing up to 200 affected services. Use Impact analysis for the rest.",
  };
  const gaps = report.gaps.filter(gap => !["unknown_start","working_tree_changed","removed_contract","prior_evidence_truncated"].includes(gap)).map(gap => gapLabels[gap] || gap.replaceAll("_", " "));
  const compiler = compilerWarning(r);
  if (compiler && !report.gaps.includes("compiler_gaps")) gaps.push(compiler);
  const unknown = r.unknown_paths.length ? `<p>Missing from this index and omitted from the analysis</p>
    <ul>${r.unknown_paths.map(path => `<li><code>${esc(path)}</code></li>`).join("")}</ul>
    <button type="button" class="link" id="fixReviewPaths">Edit changed files</button>` : "";
  const snapshot = report.snapshot;
  const stale = snapshot?.files.filter(f=>f.state!=="unchanged") || [];
  if (stale.length) gaps.unshift("The index differs from the working tree or could not be verified. Citations refer to indexed content.");
  const metrics = [[report.summary?.services ?? r.totals.services, "Other services"], [r.own_service_evidence.length,"Local citations"],
    [r.tests?.candidates.length || 0,"Suggested tests"], [report.gaps.length,"Review flags"]];
  const source = report.analysis_mode ? "Selected Git files · other files use the saved index" : preview ? "Commerce sample · fixed snapshot" :
    !snapshot ? "Indexed files · working tree unchecked" : stale.length ? "Working files differ or could not be checked" :
    snapshot.files.length ? "Selected files match the index at draft time" : "No working files verified";
  const next = stale.length ? "Before reindexing, compare your Git edits with HEAD using depvoyage review --explain." :
    unknown ? "Check the missing paths and workspace selection before relying on this review." :
    r.removed_contracts?.length ? "Check previous callers against the earlier revision." :
    gaps.length ? "Resolve the coverage issues below before sharing." :
    r.groups.length ? "Verify the cited callers with their owners, then run the relevant tests." :
    r.own_service_evidence.length ? "Check the local citations below and confirm other repositories are in scope." :
    "Confirm repository coverage and look for unlinked callers before drawing conclusions.";
  const coverage = unknown || gaps.length ? `<section class="notice warn review-coverage">
    <h3>Check coverage before sharing</h3>${unknown}
    ${stale.map(f=>`<p>${badge(f.state,"bad")} ${fileButton(f,f.path)}</p>`).join("")}
    ${stale.length ? '<button id="refresh-review" type="button">Reindex and rebuild draft</button>' : ""}
    ${gaps.length ? `<ul>${gaps.map(gap => `<li>${esc(gap)}</li>`).join("")}</ul>` : ""}</section>` : "";
  const links = evidence => evidence.map(e => `<li>${citation(e)} <small>${
    e.relation === "consumes" && e.target.startsWith("topic:") ? "Subscribes to " + esc(e.target.slice(6)) :
      esc(e.relation.replaceAll("_", " "))}</small></li>`).join("");
  const groups = r.groups.map(g => `<div class="list"><strong>${esc(g.service)}</strong>
    <small>${owners(g)}</small>${sampling(g.citations)}
    <details><summary>Dependency chain · ${g.hops} hops</summary>${g.evidence.map(e=>`<p>${esc(e.chain.join(" → "))} · ${esc(e.relation)} · ${esc(e.quality)}</p>`).join("")}</details>
    ${g.evidence.length ? `<ul>${links(g.evidence)}</ul>` : ""}</div>`).join("");
  const actions = `<div class="review-actions">
    <button id="openReviewDraft" type="button" class="${preview ? "primary" : ""}">${preview ? "Preview draft" : "Edit draft"}</button>
    ${preview ? "" : '<button id="saveReview" type="button" class="primary">Download Markdown</button> <button id="copy-review" type="button">Copy Markdown</button>'}</div>`;
  $("#results").innerHTML = `<div id="team-review-output">${panel("Change review summary", `
    <p><strong>${esc(r.changed_services.join(", ") || "Unknown service")}</strong> · ${esc(r.changed_owners.join(", ") || "No owner recorded")}
    · ${counted(known.length, "indexed file")}</p>
    <div class="review-counts">${metrics.map(([n,label]) => `<div><strong>${n}</strong>${label}</div>`).join("")}</div>
    <div class="review-guidance"><strong>${source}</strong><p>${next}</p></div>
    ${reviewExtras(report)}
    <p id="previousReview" class="notice warn" hidden></p>${coverage}${previousContracts(r)}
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
    <details class="review-scope" ${r.groups.length ? "" : "open"}><summary>Reviewed files and same-service evidence</summary>
    ${sampling(r.own_citations)}<ul>${known.map(path => `<li>${report.analysis_mode ? esc(path) : fileButton({path}, path)}</li>`).join("")}${links(r.own_service_evidence)}</ul>
    </details><p>${report.analysis_mode ? "Verify Git citations on the selected side. Other files come from the saved index." : "Totals use the current index. Compare revisions to check for removed contracts."}</p>`, actions)}
    <details id="team-markdown" class="panel"><summary>Markdown draft</summary>
    ${preview ? `<pre>${esc(markdown)}</pre>` : `<p>Check citations and remove private details before sharing.</p>
    <textarea id="markdown" aria-label="Markdown draft" rows="12"></textarea>`}</details></div>`;
  if (!preview) wireDraftEditor(markdown, choices);
  if (!preview) saveDraft({generation:r.analysis.generation, paths:report.paths,mode:report.analysis_mode || "indexed",services:r.groups.map(g=>g.service)});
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

function editedReview() {
  const editor = $("#markdown");
  return (editor && editor.value !== editor.defaultValue) || $("#notesStatus")?.hasEdits?.();
}

function allowReplacement() {
  if (!editedReview()) return true;
  const target = info.enterprise ? "Enterprise review" : "Team review";
  return confirm("Discard unsaved " + target + " edits? Cancel to keep your work and download it first.");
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
  const selection = () => JSON.stringify([paths(), $("#snapshot-details")?.checked,$("#review-mode")?.value]);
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
  if ($("#review-mode")) $("#review-mode").onchange=changed;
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
      const result = await api("change_review", {paths: files,analysis_mode:$("#review-mode")?.value, provenance:$("#snapshot-details")?.checked});
      if (!current()) return;
      if (!result.report.analysis_mode && !result.report.removed_contracts?.length && result.report.impact.unknown_paths.length === result.report.paths.length) {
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
  const filter=$("#review-filter");
  let pending=false, delay;
  filter.oninput=()=>{clearTimeout(delay); delay=setTimeout(()=>reload.disabled ? pending=true : load(),180);};
  const load = async (offset = 0) => {
    if (reload.disabled) return;
    const restoreFocus = pages.contains(document.activeElement);
    reload.disabled = true;
    status.textContent = "Reading Git status…";
    try {
      const {repositories, total, next_offset, previous_offset} = await api("local_changes", {offset,check:true,query:filter.value.trim()});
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
      const shown=listed;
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
      if (pending && files.isConnected) {pending=false; load();}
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
