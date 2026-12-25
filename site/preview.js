// Read-only adapter for the bundled Commerce workspace. No dashboard server is involved.
window.commercePreview = (() => {
  const data = window.commerceData;
  const pages = ["home", "health", "symbols", "architecture", "files", "services",
    "links", "review", "impact", "api", "traces", "search"];
  const enterprise = document.body.hasAttribute("data-enterprise");
  if (enterprise) pages.push("freshness");
  const narrow = matchMedia("(max-width: 600px)");
  const host = location.protocol === "file:" ? window : window.parent;
  const requested = new URLSearchParams(host.location.search).get("view");
  const initial = pages.includes(requested) ? requested : "home";
  const includes = (text, query = "") => text.toLowerCase().includes(query.trim().toLowerCase());

  function glob(mask, path) {
    const pattern = Array.from(mask), text = Array.from(path);
    let i = 0, j = 0, star = -1, retry = 0;
    while (i < text.length) {
      if (pattern[j] === "*") {
        star = j++;
        retry = i;
      } else if (pattern[j] === "?" || pattern[j] === text[i]) {
        i++;
        j++;
      } else if (star >= 0) {
        j = star + 1;
        i = ++retry;
      } else return false;
    }
    return pattern.slice(j).every(char => char === "*");
  }

  function findInFiles({query, match_case, whole_words, folder, masks, after}) {
    const maskList = masks.split(",").map(mask => mask.trim()).filter(Boolean);
    if (maskList.length > 32 || maskList.includes("!")) {
      throw Error("Use up to 32 comma-separated file masks. Add a pattern after !.");
    }
    const includes = maskList.filter(mask => !mask.startsWith("!"));
    const excludes = maskList.filter(mask => mask.startsWith("!")).map(mask => mask.slice(1));
    const directory = folder.trim().replace(/(.)\/+$/, "$1");
    if (directory && directory !== "." && directory.split("/").some(part => ["", ".", ".."].includes(part))) {
      throw Error("Use a folder relative to the workspace root, such as orders or orders/tests.");
    }
    const literal = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const word = "[\\p{L}\\p{N}_]";
    const pattern = new RegExp(whole_words ? `(?<!${word})${literal}(?!${word})` : literal, match_case ? "gu" : "giu");
    const files = [];
    let size = 0;
    for (const [path, source] of Object.entries(data.sources)) {
      if (after && path < after[0]) continue;
      if (directory && directory !== "." && !path.startsWith(directory + "/")) continue;
      const matchesMask = mask => glob(mask, mask.includes("/") ? path : path.split("/").at(-1));
      if (includes.length && !includes.some(matchesMask) || excludes.some(matchesMask)) continue;
      const lines = source.split("\n"), hits = new Map();
      let line = 0, offset = 0;
      for (const match of source.matchAll(pattern)) {
        while (offset + lines[line].length < match.index) offset += lines[line++].length + 1;
        if (after && path === after[0] && line < after[1]) continue;
        if (!hits.has(line)) hits.set(line, []);
        hits.get(line).push([match.index - offset, match[0].length]);
      }
      for (const [line, spans] of hits) {
        if (size === 25) {
          const previous = files.at(-1);
          return {files, after:[previous.path, previous.matches.at(-1).line]};
        }
        if (files.at(-1)?.path !== path) files.push({path, digest:data.reviews[path].file.digest, matches:[]});
        const [first, last] = [Math.max(0, line - 2), Math.min(lines.length, line + 7)];
        const rows = lines.slice(first, last).map((text, i) => ({line:first + i + 1, text, spans:[]}));
        let endLine = line;
        for (const [start, length] of spans) {
          let i = line, column = start, remaining = length;
          while (remaining > 0 && i < last) {
            const text = lines[i], end = Math.min(text.length, column + remaining);
            if (column < end || column === text.length) {
              rows[i - first].spans.push([Array.from(text.slice(0, column)).length, Array.from(text.slice(0, end)).length]);
            }
            remaining -= end - column + 1;
            endLine = Math.max(endLine, i++);
            column = 0;
          }
        }
        files.at(-1).matches.push({line:line + 1, count:spans.length, clipped:false,
          lines:rows.slice(0, endLine - first + 3)});
        size++;
      }
    }
    return {files, after:null};
  }

  function run(action, args = {}, value) {
    const matches = (text) => includes(text, args.query);
    switch (action) {
      case "summary": return {...data.summary, enterprise, governance: enterprise};
      case "freshness": return data.release.freshness;
      case "governance_status": return data.release.policy;
      case "links":
        return data.links.filter(e => includes([e.source, e.relation, e.target, e.path].join(" "), value));
      case "api": {
        const {kind = "exposed", method = "", scope = null, tests = false, offset = 0} = args;
        const {sections, methods, scopes, scope_label, page_size, citations} = data.api;
        const tokens = (args.query || "").toLowerCase().trim().split(/\s+/).filter(Boolean);
        const items = [];
        for (const item of sections[kind]) {
          if (method && item.method !== method) continue;
          const evidence = item.evidence.filter(e =>
            (scope === null || e.scope === scope) && (tests || !e.test) &&
            tokens.every(t => `${item.method} ${item.name} ${e.search}`.toLowerCase().includes(t)));
          if (evidence.length) items.push({...item, total: evidence.length, evidence: evidence.slice(0, citations)});
        }
        return {methods, scopes, scope_label, items: items.slice(offset, offset + page_size),
          total: items.length, next_offset: offset + page_size < items.length ? offset + page_size : null};
      }
      case "expand_node": return data.nodes[args.node];
      case "list_symbols": return {items: data.symbols.filter(s => matches(s.name) && (!args.path || args.path === s.path))};
      case "list_files": {
        const files = data.files.filter(f => matches(f.path) &&
          (!args.folder || (args.folder === "." ? !f.path.includes("/") :
            f.path.startsWith(args.folder.replace(/\/$/, "") + "/"))) &&
          (args.status !== "tests" || f.test) && (args.status !== "test_support" || f.test_support) &&
          (args.status !== "errors" || f.error) && (args.status !== "unresolved" || f.unresolved));
        return {files, total: files.length};
      }
      case "file_review": {
        const review = data.reviews[args.path];
        if (!review) throw Error("Choose an indexed Commerce file.");
        const source = review.source;
        const start = Number.isInteger(args.line) && args.line > 0 ? args.line - 1 : 0;
        if (args.digest && args.digest !== review.file.digest) throw Error("Choose the current Commerce file.");
        return {...review, source: source && {...source, line:start + 1,
          untrusted_lines: data.sources[args.path].split("\n").slice(start, start + 25).map(line => line.slice(0, 400))}};
      }
      case "list_services": {
        const services = data.services.filter(s => matches(s.service + " " + s.root));
        return {services, total: services.length, unowned: services.filter(s => !s.owners.length).length};
      }
      case "service_map": return data.maps[args.root];
      case "workspace_report": {
        const report = data.reports[args.section];
        const items = report.items.filter(i => matches(i.root == null ? i.path : i.root + " " + i.name));
        if (args.query) items.sort((a,b) => Number(b.root === args.query) - Number(a.root === args.query));
        return {...report, items, total: items.length};
      }
      case "diagnose_incident":
        return data.incidents[data.summary.traces.findIndex(t =>
          t.trace === args.trace && t.environment === args.environment)];
      case "plan_business_change": {
        const conditions = Array.isArray(args.conditions) ? args.conditions : [];
        const plan = data.plans.find(plan => plan.conditions.join() === conditions.join());
        if (!plan) throw Error("Choose a sample order condition.");
        return plan;
      }
      case "change_review":
      case "impact_summary": {
        const paths = Array.isArray(args.paths) ? args.paths : [];
        const change = data.changes.find(change => change.paths.join("\n") === paths.join("\n"));
        if (!change) throw Error("Choose a sample Commerce change.");
        return change[action === "impact_summary" ? "result" : enterprise ? "enterprise" : "draft"];
      }
      case "find_in_files": return findInFiles(args);
      case "search_code": {
        const terms = [...new Set(args.query.toLowerCase().match(/[\p{L}\p{N}]+/gu))];
        if (!terms.length) throw Error("Include searchable words");
        const results = [];
        for (const [path, source] of Object.entries(data.sources)) {
          const lines = source.split("\n");
          const text = (path + "\n" + source).toLowerCase();
          const coverage = terms.filter(term => text.includes(term)).length;
          if (!coverage) continue;
          const exact = lines.findIndex(matches);
          const index = exact >= 0 ? exact : Math.max(0, lines.findIndex(line => terms.some(term => includes(line, term))));
          const start = Math.max(0, index - 2);
          results.push({path, digest:data.reviews[path].file.digest, start:start + 1,
            line:index + 1, body:lines.slice(start, index + 3).join("\n"),
            score:coverage + Number(text.includes(args.query.trim().toLowerCase()))});
        }
        results.sort((a, b) => b.score - a.score);
        return {matches:results.slice(0, args.limit), truncated:results.length > args.limit};
      }
      default: throw Error("Run depvoyage web locally for this operation.");
    }
  }

  function choices(name, label, pairs) {
    const select = document.createElement("select");
    select.name = name;
    select.setAttribute("aria-label", label);
    for (const [value, text] of pairs) select.add(new Option(text, value));
    select.onchange = () => document.querySelector("#results").replaceChildren();
    return select;
  }

  let menu;
  function prepare(id) {
    if (!menu) {
      const buttons = [...document.querySelectorAll("nav button")];
      menu = choices("view", "Dashboard section", buttons.map(b => [b.dataset.page, b.textContent]));
      menu.id = "sections";
      menu.onchange = () => buttons[menu.selectedIndex].click();
      document.querySelector("aside").prepend(menu);
    }
    menu.value = id;
    const url = new URL(host.location.href);
    if (id === "home") url.searchParams.delete("view");
    else url.searchParams.set("view", id);
    host.history.replaceState(host.history.state, "", url);
    const title = `${menu.selectedOptions[0].textContent} · ${enterprise ? "Enterprise" : "Teams"} Commerce demo`;
    document.title = host.document.title = title;
    narrow.onchange = id === "home" ? () => document.querySelector("nav [data-page=home]").click() : null;
    window.scrollTo(0, 0);
    if (id === "home" && !enterprise) {
      const title = document.querySelector("#view > .row");
      title.append(document.querySelector("#view .notice [data-page=impact]"));
      document.querySelector("#view .notice").remove();
      document.querySelector("#view > p").textContent = "Select a node to see how Orders connects to Shipping and Warehouse.";
      title.querySelector("button").className = "primary";
      const review = document.createElement("button");
      review.id = "review-order";
      review.dataset.file = "orders/api.py";
      review.textContent = "Review orders/api.py";
      title.querySelector("h1").after(review);
    }
    if (id === "review") {
      const field = document.querySelector("#draft textarea");
      const select = choices("paths", enterprise ? "Sample change" : "Sample changed files",
        data.changes.map(c => [c.paths.join("\n"), c.paths.join(" + ")]));
      select.value = "orders/api.py";
      if (!enterprise) {
        select.id = field.id;
        select.required = true;
        select.setAttribute("aria-describedby", field.getAttribute("aria-describedby"));
        select.removeAttribute("aria-label");
        select.onchange = null;
      }
      field.replaceWith(select);
    }
    if (id === "impact") {
      const form = document.querySelector("#impact");
      const requirement = form.querySelector("[name=requirement]");
      requirement.value = data.plans[0].requirement;
      requirement.readOnly = true;
      form.querySelector("[name=conditions]").replaceWith(choices("conditions", "Order conditions",
        data.plans.map(p => [p.conditions.join(","), p.conditions.join(", ").replaceAll("_", " ") || "No conditions"])));
      document.querySelector("#changed").previousElementSibling.textContent = "Choose a sample change to see owners, downstream services and suggested tests.";
      document.querySelector("#changed textarea").replaceWith(choices("paths", "Changed files",
        data.changes.map(c => [c.paths.join("\n"), c.paths.join(" + ")])
          .sort(([a], [b]) => Number(b.startsWith("orders/api.py")) - Number(a.startsWith("orders/api.py")))));
      document.querySelector("#view > p").textContent = "Change the order conditions to check which partner rules apply.";
    }
    if (id === "architecture" && document.querySelector('[data-section="guide"][aria-pressed="true"]'))
      document.querySelector("#filter").remove();
    if (id === "health") document.querySelector('[data-section="changes"]').remove();
    if (id === "impact" || id === "search") {
      const results = document.querySelector("#results");
      const observer = new MutationObserver(() => {
        if (results.childElementCount) results.scrollIntoView({block:"nearest"});
      });
      observer.observe(results, {childList:true});
    }
  }

  document.querySelector("header").hidden = true;
  document.querySelector("aside .brand").remove();
  document.querySelector("aside .bottom").textContent = "Synthetic Commerce data · Read-only";
  document.querySelector("aside label").remove();
  document.querySelector("#project").hidden = true;
  return {pages, run, prepare, initial, narrow};
})();
