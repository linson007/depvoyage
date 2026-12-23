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
    <button class="stepnode wms" data-caption="The warehouse guide allows only whole reservations. A partial release needs a policy change." aria-pressed="true">${cube} Warehouse</button>
    <button class="stepnode carrier" data-caption="Shipping calls the carrier. No matching guide confirms support for partial cancellations." aria-pressed="false">${cube} Carrier</button>
    <span class="state blocked">Policy constraint</span><span class="state unknown">Open question</span>
  </div>
  <div class="caption" aria-live="polite">The warehouse guide allows only whole reservations. A partial release needs a policy change.</div>
</section>`;

export function home({ repo, esc }, count, latest) {
  return `<main id="main">
  <div class="hero wrap">
    <div class="pitch">
      <div class="eyebrow"><span class="dot"></span> Open source · Developer preview</div>
      <h1>What breaks if<br>this <em>changes?</em></h1>
      <p>Trace a proposed change across repositories, services and external partners. Give your team and coding agents the evidence before they write code.</p>
      <div class="actions"><a class="cta" href="docs.html#quick-start">Get started ${arrow}</a><a class="secondary" href="walkthrough.html#follow-a-customer-request">See the walkthrough ${arrow}</a></div>
    </div>
    ${network}
  </div>
  <div class="news"><div class="wrap"><strong>Latest update</strong><a href="changelog.html#${latest.id}">${esc(latest.label)} ${arrow}</a></div></div>
  <section class="wrap quick">
    <div><div class="eyebrow">Quick start</div><h2>Try a real question.</h2><p>Run the fictional order example locally with Python 3.9 or later. A SQLite index keeps follow-up queries independent of the source checkouts.</p><a href="docs.html#install-from-this-checkout">Installation guide ${arrow}</a></div>
    <div class="terminal"><div class="terminalbar">Terminal</div><pre><code>git clone ${repo}.git
cd depvoyage
python3 -m depvoyage index example
python3 -m depvoyage query "partial order cancellation"</code></pre></div>
  </section>
  <section class="wrap paths"><h2>Explore DepVoyage</h2>
  <div class="cards">${[
    [
      branch,
      "Architecture",
      "Follow a source snapshot through indexing, evidence storage and graph traversal.",
      "system.html",
    ],
    [
      cube,
      "MCP tools",
      "Connect a coding agent to " + count + " read-only tools for impact analysis and investigation.",
      "tools.html",
    ],
    [
      wave,
      "Incident analysis",
      "Trace failed requests, spot resends and inspect the evidence for a likely cause.",
      "investigation.html#automated-root-cause-analysis",
    ],
  ]
    .map(
      ([svg, title, body, url]) =>
        `<a href="${url}"><span>${svg}</span><h3>${title} ${arrow}</h3><p>${body}</p></a>`,
    )
    .join("")}</div></section></main>`;
}

export function layout({ catalog, repo, rev, esc, groups }, page, landing) {
  const current = (url) => (page?.url === url ? 'aria-current="page"' : "");
  const link = (url, label) => `<a ${current(url)} href="${url}">${esc(label)}</a>`;
  const brand =
    '<a class="brand" href="index.html"><img src="mark.svg" width="33" height="33" alt="">DepVoyage</a>';
  const title = page ? esc(page.title) + " · DepVoyage" : "DepVoyage · Cross-repository change impact";
  const nav = groups
    .map(
      (name) =>
        `<section><h3>${name}</h3>${catalog
          .filter((item) => item.group === name)
          .map((item) => link(item.url, item.label))
          .join("")}</section>`,
    )
    .join("");
  const description = page
    ? esc(page.label) + " · DepVoyage documentation for developers and coding agents."
    : "Explore how business changes affect code, services and partner systems with a local dependency index and read-only MCP tools.";
  return `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title}</title><meta name="description" content="${description}">
<link rel="icon" href="mark.svg"><link rel="stylesheet" href="style.css">
<script defer src="search.js"></script>${page?.diagrams ? '<script defer src="mermaid.min.js"></script>' : ""}
<script defer src="app.js"></script></head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header><div class="wrap top">${brand}<nav id="primary" aria-label="Main">
${link("docs.html", "Docs")}${link("system.html", "Architecture")}${link("public-benchmark.html", "Benchmarks")}${link("changelog.html", "Updates")}
</nav><button class="search" aria-label="Search documentation">${lens}<span>Search</span><kbd>/</kbd></button>
<a class="github" href="${repo}">GitHub ${outward}</a>
<button class="toggle" aria-label="Main menu" aria-expanded="false" aria-controls="primary">${icon('<path d="M3 5h18M3 12h18M3 19h18"/>', 22)}</button></div></header>
${
  page
    ? `<main id="main" class="docs wrap">
<aside class="sidebar"><button aria-expanded="false" aria-controls="directory">Browse guides <span>+</span></button><nav id="directory" aria-label="Guides">${nav}</nav></aside>
<article><div class="byline"><span>${page.group}</span><a href="${repo}/blob/main/${page.file === "tools" ? "depvoyage/graph.py" : page.file}">View source ${outward}</a></div>${page.html}</article>
<aside class="toc">${page.headings.length ? "<h3>On this page</h3>" : ""}${page.headings.map(({ id, label }) => link("#" + id, label)).join("")}</aside>
</main>`
    : landing
}
<footer><div class="wrap">${brand}<a href="contributing.html">Contribute</a><a href="security.html">Security</a><a href="${repo}/blob/main/LICENSE">MIT license</a><a class="rev" href="${repo}/commit/${rev}">Build ${rev} ${outward}</a></div></footer>
<dialog aria-label="Search documentation"><form method="dialog"><input aria-label="Search" placeholder="Search guides, sections and tools…" type="search" autofocus><button>Close</button></form><div class="results"></div></dialog>
</body></html>`;
}
