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
        return {...review, source: source && {...source, untrusted_lines: source.untrusted_lines.slice(start)}};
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
      case "search_code": {
        const results = [];
        for (const {file, source} of Object.values(data.reviews)) {
          const lines = source?.untrusted_lines || [];
          const index = lines.findIndex(matches);
          if (index >= 0 || matches(file.path))
            results.push({...file, start: 1, line: index + 1 || 1, body: lines.join("\n")});
        }
        return {matches: results};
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
      const select = choices("paths", "Sample change", data.changes.map(c => [c.paths.join("\n"), c.paths.join(" + ")]));
      select.value = "orders/api.py";
      document.querySelector("#draft textarea").replaceWith(select);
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
    if (id === "search") {
      document.querySelector("#search select").remove();
      document.querySelector("#view > p").textContent = "Find text in sample source and paths. Try cancel_order or warehouse.";
    }
    if (id === "architecture" && document.querySelector('[data-section="guide"][aria-pressed="true"]'))
      document.querySelector("#filter").remove();
    if (id === "health") document.querySelector('[data-section="changes"]').remove();
    if (id === "traces" || id === "impact" || id === "search") {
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
