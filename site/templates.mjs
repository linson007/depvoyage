const icon = (d, size = 18) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const arrow = icon('<path d="M4 12h15m-6-6 6 6-6 6"/>');
const outward = icon('<path d="M5 19 18 6M6 6h12v12"/>', 16);
const lens = icon('<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>', 18);
const branch = icon(
  '<circle cx="6" cy="5" r="2"/><circle cx="18" cy="5" r="2"/><circle cx="12" cy="19" r="2"/><path d="M6 7v2q0 3 3 3h6q3 0 3-3V7m-6 5v5"/>',
);
const cube = icon('<path d="m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10"/>');
const wave = icon('<path d="M2 12h4l4-9 4 18 4-9h4"/>');
const network = `<section class="network" aria-label="Interactive order cancellation example">
  <div class="panelbar"><span><i></i> CHANGE IMPACT</span><span>SELECT A NODE</span></div>
  <div class="map">
    <svg class="routes" viewBox="0 0 500 280" preserveAspectRatio="none" aria-hidden="true">
      <path d="M250 54V115M250 145V169Q250 184 235 184H145Q130 184 130 199V230M250 169Q250 184 265 184H355Q370 184 370 199V230"/>
      <path class="route-flow" d="M250 54V115M250 145V169Q250 184 235 184H145Q130 184 130 199V230M250 169Q250 184 265 184H355Q370 184 370 199V230"/>
      <circle cx="250" cy="177" r="4"/>
    </svg>
    <button class="stepnode api" data-caption="The order API publishes a cancellation event. Two subscribers act on it." aria-pressed="false">${cube} Orders API</button>
    <button class="stepnode event" data-caption="Both subscribers receive order.cancelled. A partial quantity changes what each must handle." aria-pressed="false">${wave} order.cancelled</button>
    <button class="stepnode wms" data-caption="The declared warehouse policy allows only whole reservations. A partial release needs a policy change." aria-pressed="true">${cube} Warehouse</button>
    <button class="stepnode carrier" data-caption="Shipping calls the carrier. No matching declaration confirms support for partial cancellations." aria-pressed="false">${cube} Shipping</button>
    <span class="state blocked">Policy constraint</span><span class="state unknown">Open question</span>
  </div>
  <div class="caption" aria-live="polite">The declared warehouse policy allows only whole reservations. A partial release needs a policy change.</div>
</section>`;

export function home({ esc }, counts, latest, comparison) {
  return `<main id="main">
  <div class="hero wrap">
    <div class="pitch">
      <div class="eyebrow"><span class="dot"></span> Your AI agent understands your code.</div>
      <h1>Does it know what your change <em>could break?</em></h1>
      <p>Trace a change across repositories to the source line and team that depend on it. To check partner rules, add a reviewed mapping and policy declaration.</p>
      <div class="actions"><a class="cta" href="docs.html#quick-start">Get started ${arrow}</a><a class="secondary" href="dashboard.html">Explore demos ${arrow}</a></div>
    </div>
    ${network}
  </div>
  <section class="wrap quick" id="setup">
    <div>
      <div class="eyebrow">Quick start</div>
      <h2>Set it up in one line.</h2>
      <p>Paste this into your coding agent inside your repository. Index locally and ask what a change could break. No API key required.</p>
      <div class="setup-links">
        <a href="setup.html">Read the setup prompt ${arrow}</a>
        <a href="docs.html#install-it-yourself">Install it yourself ${arrow}</a>
        <a href="docs.html#connect-a-coding-agent">Connect your AI assistants ${arrow}</a>
        <a href="docs.html#run-a-first-review">Review your first change ${arrow}</a>
        <a href="docs.html#choose-what-to-index">Choose folders ${arrow}</a>
        <a href="docs.html#choose-an-active-worktree">Select a Git worktree ${arrow}</a>
        <a href="docs.html#upgrade-depvoyage">Upgrade DepVoyage ${arrow}</a>
        <a href="readiness.html#compatibility-in-1x">1.x compatibility ${arrow}</a>
      </div>
    </div>
    <div class="terminal"><div class="terminalbar">Agent prompt</div><pre><code>Read https://linson007.github.io/depvoyage/setup.md and set up DepVoyage in this repository.</code></pre></div>
  </section>
  <div class="news"><div class="wrap"><strong>Latest update</strong><a href="changelog.html#${latest.id}">${esc(latest.label.replace(/^Unreleased · /, ""))} ${arrow}</a></div></div>
  <section class="wrap quick" id="dashboard" aria-labelledby="dashboard-title">
    <div>
      <div class="eyebrow">Interactive dashboard</div>
      <h2 id="dashboard-title">Follow an order cancellation.</h2>
      <p>Follow a change from code review to release. Switch between three read-only demos without signing in or installing DepVoyage.</p>
      <a href="dashboard.html">Open Teams dashboard ${arrow}</a>
      <a href="enterprise-dashboard.html">Check release readiness ${arrow}</a>
      <a href="review-portal.html">Inspect migration history ${arrow}</a>
      <a href="docs.html#open-the-local-dashboard">Run locally on your code ${arrow}</a>
    </div>
    <div id="review">
      <a href="dashboard.html?view=files">${cube}<span>Review a file<small>Find callers and tests for orders/api.py</small></span>${arrow}</a>
      <a href="dashboard.html?view=api">${branch}<span>Browse APIs and events<small>Find handlers, outbound calls and topic subscribers</small></span>${arrow}</a>
      <a href="dashboard.html?view=impact">${branch}<span>Check a proposed change<small>Can a paid order be partially cancelled?</small></span>${arrow}</a>
      <a href="dashboard.html?view=traces">${wave}<span>Investigate a failed request<small>Review the evidence for a warehouse timeout</small></span>${arrow}</a>
    </div>
  </section>
  <section class="wrap quick" id="teams" aria-labelledby="teams-title">
    <div>
      <div class="eyebrow">DepVoyage Teams</div>
      <h2 id="teams-title">Who calls the code you changed?</h2>
      <p>Compare Git edits with HEAD, follow callers to source lines and check suggested tests. Save drafts privately to compare reviews before sharing Markdown.</p>
      <a href="dashboard.html?view=review">Try Team review ${arrow}</a>
      <a href="small-team.html#draft-a-team-review">Review your own code ${arrow}</a>
      <a href="vscode.html">Review in VS Code ${arrow}</a>
    </div>
    <div>
      <div class="eyebrow">DepVoyage Enterprise</div>
      <h2>How much of the release plan has been reviewed?</h2>
      <p>Compare published commits with the declared release scope. Collect migration evidence in a self-hosted pilot and check the plan in protected CI.</p>
      <a href="enterprise-dashboard.html">Try Enterprise dashboard ${arrow}</a>
      <a href="review-portal.html">Explore review portal ${arrow}</a>
      <a href="enterprise.html">Set up a shared graph ${arrow}</a>
      <a href="enterprise.html#choose-pr-gate-checks">Choose PR gate checks ${arrow}</a>
    </div>
    <div class="compare-products">
      <strong>Both deployments are free and open source under the MIT license.</strong>
      <a href="products.html">Compare Teams vs Enterprise ${arrow}</a>
    </div>
  </section>
  <section class="wrap integrations" id="integrations" aria-labelledby="compare-title">
    <div class="eyebrow">Already using Graphify or Repowise?</div>
    <h2 id="compare-title">You’ve mapped your code. Now map the consequences.</h2>
    <p>Can a customer cancel one item after payment? Use exports from either tool or both. Toggle each source to see what it reveals about the warehouse and carrier in this five-repository demo.</p>
    <div class="compare">
      <fieldset class="inputs source-group"><legend class="visually-hidden">Evidence sources</legend>
        <div class="source"><span class="fixed">Always on</span><strong>DepVoyage</strong><p>Follows the order event to shipping and warehouse code, then checks the declared partner policy and team ownership.</p></div>
        <label class="source"><input id="graphify" type="checkbox" checked><strong>Graphify</strong><p>Its code graph links the shipping listener to <code>lookup()</code>. That call reveals a carrier check.</p></label>
        <label class="source"><input id="repowise" type="checkbox" checked><strong>Repowise</strong><p>Its contracts confirm the API handler, event subscriber and HTTP calls. Matching links keep both citations.</p></label>
      </fieldset>
      <div class="reports" aria-live="polite" aria-atomic="true">
        ${Object.entries(comparison)
          .map(
            ([mode, r]) => `<div data-mode="${mode}" ${mode === "combined" ? "" : "hidden"}>
          <span class="eyebrow">Change plan · ${mode.replaceAll("+", " + ")}</span>
          <h3>Blocked by warehouse policy</h3>
          <p>The WMS only accepts whole reservations. Ask Warehouse integrations to review partial releases.</p>
          <dl>${[
            ["Files", r.files],
            ["Relationships", r.relationships],
            ["Citations", r.citations],
            ["Open questions", r.unknowns],
          ]
            .map(([label, n]) => `<div><dt>${label}</dt><dd>${n}</dd></div>`)
            .join("")}</dl>
          <p>${r.carrier_check ? "The plan reaches <code>/cancel</code>, <code>/status</code> and <code>/check</code>." : "The plan reaches <code>/cancel</code> and <code>/status</code> but misses <code>/check</code>."} Carrier support for partial cancellation is unconfirmed.</p>
          <p class="breakdown">Citations · ${r.citations - r.graphify - r.repowise} native · ${r.graphify} Graphify · ${r.repowise} Repowise</p>
        </div>`,
          )
          .join("")}
      </div>
    </div>
    <div class="compare-links"><a href="compare.html">Compare all six configurations ${arrow}</a><a href="providers.html#use-existing-exports">Connect your exports ${arrow}</a><a href="providers.html#how-the-plan-is-built">Trace the evidence ${arrow}</a></div>
    <small>Recorded without the optional TypeScript compiler. Enabling it also resolves the shipping call. The blocker comes from a reviewed rule in this example.</small>
  </section>
  <section class="wrap paths"><h2>Explore DepVoyage</h2>
  <div class="cards">${[
    [cube, "DepVoyage Teams", "Start with one checkout, then add callers across repositories.", "small-team.html"],
    [branch, "Workspace selection", "Choose a saved index and refresh individual repositories.", "docs.html#select-a-workspace"],
    [lens, "MCP profiles", `Choose ${counts.review} focused review tools or ${counts.compact} compact tools for local use.`, "tools.html#compact-mode"],
    [
      branch,
      "Architecture",
      "Follow a source snapshot through indexing, evidence storage and graph traversal.",
      "system.html",
    ],
    [
      cube,
      "MCP tools",
      `Explore all ${counts.full} read-only MCP tools, their arguments and limits.`,
      "tools.html",
    ],
    [
      wave,
      "Incident analysis",
      "Trace failed requests, spot resends and inspect the evidence for a likely cause.",
      "investigation.html#automated-root-cause-analysis",
    ],
    [
      lens,
      "Agent context",
      "Find a handler, trace its callers and read the source at the deployed commit.",
      "context.html",
    ],
    [
      icon('<path d="M5 3h14v18H5zM8 8h8M8 12h4M10 16l2 2 4-4"/>'),
      "Change review",
      "Compare two revisions and check API and event contracts before merging.",
      "context.html#review-a-change",
    ],
    [
      icon('<path d="M3 3v18h18M8 17v-5m5 5V6m5 11V9"/>'),
      "Agent evaluation",
      "Compare file accuracy and token use in the Spring PetClinic trials.",
      "shadow.html",
    ],
  ]
    .map(
      ([svg, title, body, url]) =>
        `<a href="${url}"><span>${svg}</span><h3>${title} ${arrow}</h3><p>${body}</p></a>`,
    )
    .join("")}</div></section></main>`;
}

export function layout({ catalog, repo, rev, esc, groups, siteUrl }, page, customContent) {
  const current = (url) => (page?.url === url ? 'aria-current="page"' : "");
  const link = (url, label) => `<a ${current(url)} href="${url}">${esc(label)}</a>`;
  const brand =
    '<a class="brand" href="index.html"><img src="mark.svg" width="33" height="33" alt="">DepVoyage</a>';
  const title = esc(page
    ? page.title === "DepVoyage" ? page.title : page.title + " · DepVoyage"
    : "DepVoyage · Know what breaks before you build");
  const nav = groups
    .map(
      (name) =>
        `<section><h3>${name}</h3>${catalog
          .filter((item) => item.group === name)
          .map((item) => link(item.url, item.label))
          .join("")}</section>`,
    )
    .join("");
  const description = esc(page
    ? page.description ?? page.label + " · DepVoyage documentation for developers and coding agents."
    : "Help AI coding agents trace changes and investigate failures across repositories and partner APIs through MCP. Works with Graphify and Repowise.");
  const canonical = siteUrl + (page?.url ?? "");
  return `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title}</title><meta name="description" content="${description}">
<link rel="canonical" href="${canonical}">
<meta property="og:type" content="website"><meta property="og:site_name" content="DepVoyage">
<meta property="og:url" content="${canonical}"><meta property="og:title" content="${title}">
<meta property="og:description" content="${description}">
<meta name="twitter:card" content="summary"><meta name="twitter:title" content="${title}">
<meta name="twitter:description" content="${description}">
<link rel="icon" href="mark.svg"><link rel="stylesheet" href="style.css?v=${rev}">
<script defer src="search.js?v=${rev}"></script>${page?.diagrams ? '<script defer src="mermaid.min.js"></script>' : ""}
<script defer src="app.js?v=${rev}"></script></head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header><div class="wrap top">${brand}<nav id="primary" aria-label="Main">
${link("walkthrough.html", "Docs")}${link("products.html", "Deployments")}${link("dashboard.html", "Demos")}${link("compare.html", "Compare")}${link("providers.html", "Integrations")}${link("system.html", "Architecture")}${link("public-benchmark.html", "Benchmarks")}${link("changelog.html", "Updates")}
</nav><button class="search" aria-label="Search documentation">${lens}<span>Search</span><kbd>/</kbd></button>
<a class="github" href="${repo}">GitHub ${outward}</a>
<button class="toggle" aria-label="Main menu" aria-expanded="false" aria-controls="primary">${icon('<path d="M3 5h18M3 12h18M3 19h18"/>', 22)}</button></div></header>
${
  page && !customContent
    ? `<main id="main" class="docs wrap">
<aside class="sidebar"><button aria-expanded="false" aria-controls="directory">Browse guides <span>+</span></button><nav id="directory" aria-label="Guides">${nav}</nav></aside>
<article><div class="byline"><span>${page.group}</span><a href="${repo}/blob/main/${page.file === "tools" ? "depvoyage/graph.py" : page.file}">View source ${outward}</a></div>${page.html}</article>
<aside class="toc">${page.headings.length ? "<h3>On this page</h3>" : ""}${page.headings.map(({ id, label }) => link("#" + id, label)).join("")}</aside>
</main>`
    : customContent
}
<footer><div class="wrap">${brand}<a href="contributing.html">Contribute</a><a href="security.html">Security</a><a href="${repo}/blob/main/LICENSE">MIT license</a><a class="rev" href="${repo}/commit/${rev}">Build ${rev} ${outward}</a></div></footer>
<dialog aria-label="Search documentation"><form method="dialog"><input aria-label="Search" placeholder="Search guides, tools and arguments…" type="search" autofocus><button>Close</button></form><p class="search-status" role="status"></p><div class="results"></div></dialog>
</body></html>`;
}
