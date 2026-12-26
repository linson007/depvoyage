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
  <div class="panelbar"><strong>Order cancellation</strong><span>Select a node</span></div>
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

export function home({ esc }, toolCount, latest, comparison) {
  return `<main id="main">
  <div class="hero wrap">
    <div class="pitch">
      <h1>See what your code change <em>could break.</em></h1>
      <p>DepVoyage traces changes across repositories to affected callers, services and tests. Review the evidence in a local dashboard or bring it into your coding agent through MCP.</p>
      <div class="actions"><a class="cta" href="#setup">Get started ${arrow}</a><a class="secondary" href="dashboard.html">Try the live demo ${arrow}</a></div>
    </div>
    ${network}
  </div>
  <section class="wrap quick" id="setup" aria-labelledby="setup-title">
    <div>
      <h2 id="setup-title">Set up DepVoyage</h2>
      <p>Open your coding agent in a trusted repository and paste the prompt. DepVoyage indexes your code locally and requires no API key.</p>
      <div class="setup-links">
        <a href="setup.html">Read the setup prompt ${arrow}</a>
        <a href="docs.html#install-it-yourself">Install it yourself ${arrow}</a>
      </div>
    </div>
    <div class="terminal"><div class="terminalbar">Prompt for your coding agent</div><pre><code>Read https://linson007.github.io/depvoyage/setup.md and set up DepVoyage in this repository.</code></pre></div>
    <details class="setup-options">
      <summary>More setup options</summary>
      <div class="setup-links">
        <a href="docs.html#connect-a-coding-agent">Connect an agent ${arrow}</a>
        <a href="docs.html#run-a-first-review">Run your first review ${arrow}</a>
        <a href="docs.html#choose-what-to-index">Choose folders ${arrow}</a>
        <a href="docs.html#choose-an-active-worktree">Select a Git worktree ${arrow}</a>
        <a href="docs.html#select-a-workspace">Switch workspaces ${arrow}</a>
        <a href="docs.html#upgrade-depvoyage">Upgrade DepVoyage ${arrow}</a>
        <a href="readiness.html#compatibility-in-1x">Check 1.x compatibility ${arrow}</a>
      </div>
    </details>
  </section>
  <section class="wrap quick" id="dashboard" aria-labelledby="dashboard-title">
    <div>
      <h2 id="dashboard-title">Try it with sample code</h2>
      <p>Follow an order cancellation in the read-only Commerce demo. Start with any task, then switch to Enterprise to see how teams coordinate a release.</p>
      <a href="docs.html#open-the-local-dashboard">Open the dashboard on your code ${arrow}</a>
    </div>
    <div id="review">
      <a href="dashboard.html?view=files">${cube}<span>Review a file<small>Find callers and tests for orders/api.py</small></span>${arrow}</a>
      <a href="dashboard.html?view=api">${branch}<span>Browse APIs and events<small>Find handlers, outbound calls and topic subscribers</small></span>${arrow}</a>
      <a href="dashboard.html?view=impact">${branch}<span>Check a proposed change<small>Can a paid order be partially cancelled?</small></span>${arrow}</a>
      <a href="dashboard.html?view=traces">${wave}<span>Investigate a failed request<small>Review the evidence for a warehouse timeout</small></span>${arrow}</a>
    </div>
  </section>
  <section class="wrap home-section" id="teams" aria-labelledby="teams-title">
    <div class="section-heading">
      <h2 id="teams-title">Choose a deployment</h2>
      <a href="products.html">Compare Teams and Enterprise ${arrow}</a>
    </div>
    <div class="deployment-cards">
      <div>
        <h3>Teams</h3>
        <p>Review changes in local checkouts. Trace callers to source lines and find tests to run before merging.</p>
        <a href="dashboard.html?view=review">Try Team review ${arrow}</a>
        <a href="small-team.html#draft-a-team-review">Review your own code ${arrow}</a>
        <a href="vscode.html">Review in VS Code ${arrow}</a>
      </div>
      <div>
        <h3>Enterprise</h3>
        <p>Coordinate a release across service owners with a shared graph, migration evidence and pull request checks.</p>
        <a href="enterprise-dashboard.html">Try the release dashboard ${arrow}</a>
        <a href="review-portal.html">Try the migration review portal ${arrow}</a>
        <a href="enterprise.html">Set up a shared graph ${arrow}</a>
        <a href="enterprise.html#choose-pr-gate-checks">Choose PR gate checks ${arrow}</a>
      </div>
    </div>
  </section>
  <section class="wrap integrations" id="integrations" aria-labelledby="compare-title">
    <h2 id="compare-title">Add evidence from Graphify or Repowise</h2>
    <p>Switch sources to see how existing exports change the evidence for a partial cancellation in this five-repository example.</p>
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
          <span class="eyebrow">Partial cancellation plan</span>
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
  <section class="wrap home-section" aria-labelledby="guides-title">
    <div class="section-heading">
      <h2 id="guides-title">Documentation and reference</h2>
      <a href="walkthrough.html">Read the product walkthrough ${arrow}</a>
    </div>
    <ul class="resource-list">${[
      ["Agent context", "Find callers, trace a deployed revision and cite evidence.", "context.html"],
      ["Change review", "Check Git changes and API or event contracts before merging.", "context.html#review-a-change"],
      ["Incident analysis", "Trace failed requests and check evidence for a likely cause.", "investigation.html#automated-root-cause-analysis"],
      ["MCP tool reference", `Browse ${toolCount} tools, arguments and local profiles.`, "tools.html"],
      ["System architecture", "Follow source through indexing, storage and graph traversal.", "system.html"],
      ["Agent evaluation", "Review the Spring PetClinic results and their limits.", "shadow.html"],
    ].map(([title, body, url]) => `<li><a href="${url}"><strong>${title}</strong><small>${body}</small>${arrow}</a></li>`).join("")}</ul>
  </section>
  <div class="news"><div class="wrap"><strong>Latest update</strong><a href="changelog.html#${latest.id}">${esc(latest.label.replace(/^Unreleased · /, ""))} ${arrow}</a></div></div>
</main>`;
}

export function layout({ catalog, repo, rev, sourceRef, esc, groups, siteUrl }, page, customContent) {
  const current = (url) => (page?.url === url ? 'aria-current="page"' : "");
  const link = (url, label) => `<a ${current(url)} href="${url}">${esc(label)}</a>`;
  const onGuide = page?.group && page.url !== "products.html";
  const onDemo = ["dashboard.html", "enterprise-dashboard.html", "review-portal.html"].includes(page?.url);
  const primaryLink = (url, label, active) =>
    `<a ${current(url)}${active ? ' class="section-current"' : ""} href="${url}">${esc(label)}</a>`;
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
  const anchors = (page?.headings ?? []).map(({ id, label }) => link("#" + id, label)).join("");
  const guide = page?.html?.replace("</h1>", `</h1>${anchors
    ? `<details class="compact-toc"><summary>On this page</summary><nav aria-label="On this page">${anchors}</nav></details>`
    : ""}`);
  const description = esc(page
    ? page.description ?? page.label + " · DepVoyage documentation for developers and coding agents."
    : "Trace changes across repositories to affected callers, services and tests with the DepVoyage dashboard or your coding agent through MCP.");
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
<header><div class="wrap top">${brand}
<button class="toggle" aria-label="Main menu" aria-expanded="false" aria-controls="primary">${icon('<path d="M3 5h18M3 12h18M3 19h18"/>', 22)}</button>
<nav id="primary" aria-label="Main">
${primaryLink("docs.html", "Docs", onGuide)}${primaryLink("dashboard.html", "Demos", onDemo)}${link("products.html", "Deployments")}${link("compare.html", "Compare tools")}${link(repo, "GitHub")}
</nav><button class="search" aria-label="Search documentation" aria-keyshortcuts="/">${lens}<span>Search</span><kbd aria-hidden="true">/</kbd></button>
</div></header>
${
  page && !customContent
    ? `<main id="main" class="docs wrap">
<aside class="sidebar"><button aria-expanded="false" aria-controls="directory">Browse guides</button><nav id="directory" aria-label="Guides">${nav}</nav></aside>
<article><div class="byline"><span>${page.group}</span><a href="${repo}/blob/${sourceRef}/${page.file === "tools" ? "depvoyage/graph.py" : page.file}">View source ${outward}</a></div>${guide}</article>
<aside class="toc">${anchors ? `<nav aria-label="On this page"><h3>On this page</h3>${anchors}</nav>` : ""}</aside>
</main>`
    : customContent
}
<footer><div class="wrap">${brand}<a href="changelog.html">Updates</a><a href="public-benchmark.html">Benchmarks</a><a href="contributing.html">Contribute</a><a href="security.html">Security</a><a href="${repo}/blob/${sourceRef}/LICENSE">MIT license</a><a class="rev" href="${repo}/commit/${sourceRef}">Build ${rev} ${outward}</a></div></footer>
<dialog aria-label="Search documentation"><form method="dialog"><input aria-label="Search" placeholder="Search guides, tools and arguments…" type="search" autofocus><button type="button" class="close-search">Close</button></form><p class="search-status" role="status"></p><div class="results"></div></dialog>
</body></html>`;
}
