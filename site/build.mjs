import { compare } from "./compare.mjs";
import { execFileSync } from "node:child_process";
import { copyFileSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { posix as path } from "node:path";
import { Marked } from "marked";
import GithubSlugger from "github-slugger";
import { home, layout } from "./templates.mjs";

process.chdir(import.meta.dirname);
const repo = "https://github.com/linson007/depvoyage";
const siteUrl = "https://linson007.github.io/depvoyage/";
const read = (file) => readFileSync("../" + file, "utf8");
const git = (...args) => execFileSync("git", args, { cwd: "..", encoding: "utf8" }).trim();
const rev = git("rev-parse", "--short", "HEAD");
const sourceRef = git("rev-parse", "HEAD");
const files = new Set(git("ls-files").split("\n"));
const [tools, compact, reviewTools] = JSON.parse(
  execFileSync(
    "python3",
    ["-c", "import json; from depvoyage.graph import TOOLS, COMPACT, REVIEW_TOOLS; print(json.dumps([TOOLS, sorted(COMPACT),sorted(REVIEW_TOOLS)]))"],
    { cwd: ".." },
  ),
);
const groups = {
  "Get started": {
    "README.md": "Overview & setup",
    "architecture/README.md": "Product walkthrough",
    PRODUCTS: "Teams vs Enterprise",
    SMALL_TEAM: "DepVoyage Teams",
    "editors/vscode/README.md": "VS Code extension",
    "setup.md": "Agent setup prompt",
    CONTEXT: "Agent context",
    tools: "MCP reference",
    "CHANGELOG.md": "Project updates",
  },
  "Understand the system": {
    SYSTEM: "System design",
    COMPILER: "Compiler analysis",
    SLICES: "Dependency slices",
    DISCOVERY: "Semantic search",
    PROVIDERS: "Graphify & Repowise",
    INVESTIGATION: "Change & incident reviews",
  },
  "Deploy & operate": {
    "GATEWAY.md": "Shared gateway",
    ENTERPRISE: "DepVoyage Enterprise",
    IDENTITY: "Identity & access",
    OPERATIONS: "Operations",
    READINESS: "Production readiness",
    "SECURITY.md": "Security",
  },
  Evaluate: {
    USER_WORKFLOWS: "Usability review (historical)",
    ENTERPRISE_REVIEW: "Enterprise review (historical)",
    ACCURACY: "Accuracy & limits",
    SHADOW: "Agent evaluation",
    PUBLIC_BENCHMARK: "Public benchmarks",
    EVALUATION: "Cross-repository study",
    TEAM: "Team load tests",
  },
  Project: { ROADMAP: "Roadmap", "CONTRIBUTING.md": "Contributing" },
  "Engineering appendix": { REGRESSIONS: "Compiler regressions" },
};
const pages = new Map();
function register(group, key, label) {
  const file = key.includes(".") || key === "tools" ? key : "architecture/" + key + ".md";
  const base =
    { "README.md": "docs", "architecture/README.md": "walkthrough", "editors/vscode/README.md": "vscode" }[file] ??
    path.basename(file, ".md").toLowerCase().replaceAll("_", "-");
  if (!/^[a-z0-9-]+$/.test(base) || base === "index" || [...pages.values()].some((p) => p.base === base))
    throw new Error("Invalid or duplicate page name " + file);
  pages.set(file, { file, label, group, base, url: base + ".html", headings: [] });
}
for (const [group, items] of Object.entries(groups))
  for (const [key, label] of Object.entries(items)) register(group, key, label);
Object.assign(pages.get("architecture/PRODUCTS.md"), {
  description: "Compare local change review in DepVoyage Teams with shared release readiness, migration tracking and governance in Enterprise.",
});
pages.get("README.md").description = "Install or upgrade DepVoyage, connect a coding agent, and review changes with the local dashboard, CLI and MCP tools.";
for (const file of files) {
  if (/^architecture\/[^/]+\.md$/.test(file) && !pages.has(file))
    register("Understand the system", file, read(file).split("\n")[0].replace(/^# /, ""));
}

rmSync("dist", { recursive: true, force: true });
mkdirSync("dist");
const copy = (file, name) => copyFileSync(file, "dist/" + name);
copy("../setup.md", "setup.md");
for (const name of ["style.css", "app.js", "mark.svg"]) copy(name, name);
for (const font of ["manrope", "newsreader"]) {
  const folder = "node_modules/@fontsource-variable/" + font + "/";
  copy(folder + "LICENSE", font + "-license.txt");
  copy(folder + "files/" + font + "-latin-wght-normal.woff2", font + ".woff2");
}
copy("node_modules/@fontsource-variable/newsreader/files/newsreader-latin-wght-italic.woff2", "italic.woff2");
copy("node_modules/mermaid/dist/mermaid.min.js", "mermaid.min.js");
copy("node_modules/mermaid/THIRD_PARTY_NOTICES", "mermaid-notices.txt");
copy("node_modules/mermaid/LICENSE", "mermaid-license.txt");

const esc = (s) =>
  s.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const catalog = [...pages.values()];
const search = [];
// These combinations are checked by the handlers after schema validation.
const argumentNotes = {
  impact_summary: "Choose exactly one of node, nodes, path, paths or service. File detail requires nodes grouped by service.",
  review_change: "Supply paths, a requirement or both. Conditions and removal previews require a requirement.",
  plan_business_change: "Use field and new_type together or request a removal. Both operations need a mode that includes native facts.",
};
function describeField(spec) {
  const number = value => value.toLocaleString("en-US");
  const details = [spec.items ? "array of " + spec.items.type + "s" : spec.type];
  if (spec.enum) details.push(spec.enum.join(", "));
  for (const [min, max, unit] of [
    [spec.minimum, spec.maximum, ""],
    [spec.minLength, spec.maxLength, " characters"],
    [spec.minItems, spec.maxItems, " items"],
  ]) {
    if (max != null)
      details.push((min == null ? "up to " + number(max) : number(min) + "–" + number(max)) + unit);
  }
  if (spec.items) details.push("each " + describeField(spec.items));
  return details.join(" · ");
}

function render(page) {
  const slugger = new GithubSlugger();
  let section;
  const md = new Marked({
    walkTokens(token) {
      if (!["link", "image"].includes(token.type)) return;
      if (token.href.startsWith("https://linson007.github.io/depvoyage/")) {
        const local = token.href.slice("https://linson007.github.io/depvoyage/".length);
        token.href = local.startsWith("#") ? "index.html" + local : local || "index.html";
        return;
      }
      if (/^(https?:|mailto:|#)/.test(token.href)) return;
      const [relative, hash] = token.href.split("#");
      const name = path.normalize(path.join(path.dirname(page.file), decodeURIComponent(relative)));
      let href = pages.get(name)?.url;
      if (name === "architecture") href = "walkthrough.html";
      if (!href && /^architecture\/[\w.-]+\.(png|jpg|webp)$/.test(name) && files.has(name)) {
        href = path.basename(name);
        copy("../" + name, href);
      }
      if (!href) {
        const kind = files.has(name) ? "blob" : "tree";
        href = repo + "/" + kind + "/main/" + name;
      }
      token.href = href + (hash ? "#" + hash : "");
    },
    renderer: {
      heading({ tokens, depth, text }) {
        const label = text
          .replaceAll(/[`*_]/g, (m) => (m === "_" ? "_" : ""))
          .replaceAll(/\[([^\]]+)\]\([^)]+\)/g, "$1");
        const id = slugger.slug(label);
        if (depth === 1) page.title = label;
        if (depth === 2) page.headings.push({ id, label });
        section = [label, page.label, page.url + "#" + id, ""];
        search.push(section);
        return (
          "<h" + depth + ' id="' + esc(id) + '">' + this.parser.parseInline(tokens) + "</h" + depth + ">\n"
        );
      },
      code({ text, lang }) {
        if (lang === "mermaid") {
          page.diagrams = true;
          return '<div class="diagram"><pre class="mermaid">' + esc(text) + "</pre></div>";
        }
        if (section && ["sh", "bash", "shell"].includes(lang)) {
          const flags = text.match(/--[a-z][\w-]*/g) ?? [];
          section[3] += " " + [...new Set(flags)].join(" ");
        }
        return "<pre><code>" + esc(text) + "</code></pre>";
      },
      html({ text }) {
        return /^\s*<\/?(?:details|summary)>/.test(text) ? text : esc(text);
      },
    },
  });
  if (page.file === "tools") {
    page.title = "MCP tool reference";
    search.push([page.title, "Tools", page.url]);
    page.headings.push({id:"review-tools", label:"Review tools"});
    search.push(["Review tools",page.title,"tools.html#review-tools"]);
    page.headings.push({ id: "compact-mode", label: "Compact mode" });
    search.push(["Compact mode", page.title, "tools.html#compact-mode"]);
    const compactLinks = compact.map((name) => `<a href="#${name}"><code>${name}</code></a>`);
    const rows = [...tools].sort((a, b) => a.name.localeCompare(b.name)).map((tool) => {
      const { name, description, inputSchema: schema } = tool;
      page.headings.push({ id: name, label: name });
      search.push([name, description, "tools.html#" + name, Object.keys(schema.properties).join(" ")]);
      const fields = Object.entries(schema.properties)
        .map(
          ([field, spec]) =>
            "<li><code>" +
            esc(field) +
            "</code> · " +
            esc(describeField(spec)) +
            (schema.required.includes(field) ? " · required" : " · optional") +
            "</li>",
        )
        .join("");
      const detail = esc([description, argumentNotes[name]].filter(Boolean).join(" "));
      return `<h2 id="${name}" class="tool-name"><code>${name}</code></h2><p>${detail}</p>${
        fields ? `<ul>${fields}</ul>` : "<p>No arguments required.</p>"
      }`;
    });
    return (
      `<h1>MCP tool reference</h1><p>Find arguments and limits for all ${tools.length} read-only tools. Use Search to find a tool or an argument such as <code>expected_generation</code>. <a href="docs.html#connect-a-coding-agent">Connect a coding agent</a> to get started.</p>
      <p>Choose the <a href="#review-tools">focused review profile</a> or <a href="#compact-mode">compact profile</a> for local use. Omit both profile flags for the full registry.</p>` +
      `<p>For tools with <code>offset</code> or <code>after</code>, pass the first response’s
      <code>snapshot_info.generation</code> as <code>expected_generation</code> on later pages.
      Restart from the first page if the snapshot changes.</p>` +
      `<h2 id="review-tools">Review tools</h2>
      <p>Preview the ${reviewTools.length}-tool local profile with <code>depvoyage connect --workspace shop --review-tools --print</code>.
      Start with <code>index_status</code> and supply paths or a mapped requirement to <code>review_change</code>.
      Only this profile lets <code>get_evidence</code> read a retained search hit when no fact excerpt exists.
      Supply the returned path, line and digest.
      This profile retains the same workspace permissions.</p>
      <p>${reviewTools.map(name=>`<a href="#${name}"><code>${name}</code></a>`).join(" · ")}</p>
      <h2 id="compact-mode">Compact mode</h2>
      <p>Run
      <code>depvoyage serve --workspace shop --compact</code> with your workspace name.
      Use <code>depvoyage connect --workspace shop --compact --print</code> to preview the configuration.
      The local stdio server exposes only these ${compact.length} tools. It retains access to the selected index.
      Use <a href="gateway.html">gateway grants</a> to restrict access.</p>
      <p>${compactLinks.join(" · ")}</p>
      <p><a href="context.html#review-changed-files-with-an-agent">Review changed files with an agent</a>
      or check the <a href="context.html#proposal-limits">limits of proposal simulations</a>.</p>` +
      rows.join("")
    );
  }
  const html = md.parse(read(page.file));
  if (!page.title) throw new Error("Missing title for " + page.file);
  return html.replaceAll("<table>", '<div class="table"><table>').replaceAll("</table>", "</table></div>");
}
for (const page of catalog) page.html = render(page);
const common = { catalog, repo, rev, sourceRef, esc, groups: Object.keys(groups), siteUrl };
const output = new Map();
for (const page of catalog) {
  const deploymentsPage = page.base === "products"
    ? `<main id="main" class="deployments wrap"><article id="depvoyage-team-or-enterprise">${page.html}</article></main>`
    : undefined;
  output.set(page.url, layout(common, page, deploymentsPage));
}
// Reuse the shipped dashboard UI with read-only data from the built-in sample.
const demo = execFileSync("python3", ["-m", "scripts.dashboard_demo"], { cwd: "..", encoding: "utf8" });
writeFileSync("dist/commerce.js", "window.commerceData=" + demo + ";");
for (const name of ["web.css", "web.tasks.js", "web.review.js", "web.js"]) copy("../depvoyage/" + name, name);
for (const name of ["preview.css", "preview.js"]) copy(name, name);
const workspace = read("depvoyage/web.html")
  .replace("<head>", `<head><meta name="robots" content="noindex"><meta http-equiv="Content-Security-Policy" content="connect-src 'none'">`)
  .replace('src="/web.tasks.js"', `src="web.tasks.js?v=${rev}"`)
  .replace('src="/web.review.js"', `src="web.review.js?v=${rev}"`)
  .replace('href="/web.css"', `href="web.css?v=${rev}"`)
  .replace('<script defer src="/web.js"></script>', `<link rel="stylesheet" href="preview.css?v=${rev}">
    <script defer src="commerce.js?v=${rev}"></script>
    <script defer src="preview.js?v=${rev}"></script>
    <script defer src="web.js?v=${rev}"></script>`);
output.set("commerce.html", workspace);
output.set("commerce-enterprise.html", workspace.replace("<body>", "<body data-enterprise>"));
copy("../depvoyage/web.portal.js", "web.portal.js");
copy("portal-preview.js", "portal-preview.js");
const portal = read("depvoyage/web.portal.html")
  .replace("<head>", `<head><meta name="robots" content="noindex"><meta http-equiv="Content-Security-Policy" content="connect-src 'none'; form-action 'none'">`)
  .replace('href="/review/style.css"', `href="web.css?v=${rev}"`)
  .replace('<script defer src="/review/app.js"></script>', `<script defer src="commerce.js?v=${rev}"></script>
    <script defer src="portal-preview.js?v=${rev}"></script>
    <script defer src="web.portal.js?v=${rev}"></script>`)
  .replace(/<header>.*<\/header>/, "")
  .replace(/<form id="login"[\s\S]*?<\/form>/, "");
if (portal.includes("password") || portal.includes("/review/")) throw Error("Unexpected live portal markup");
output.set("commerce-portal.html", portal);
const demos = [
  ["dashboard.html", "Teams", "Teams dashboard", "commerce.html", "docs.html#open-the-local-dashboard"],
  ["enterprise-dashboard.html", "Enterprise", "Enterprise dashboard", "commerce-enterprise.html", "enterprise.html#track-consumer-migrations"],
  ["review-portal.html", "Review portal", "Enterprise review portal", "commerce-portal.html", "enterprise.html#start-the-shared-portal"],
];
for (const [url, label, title, frame, guide] of demos) {
  const tabs = demos.map(([path, name]) =>
    `<a href="${path}"${path === url ? ' aria-current="page"' : ""}>${name}</a>`).join("");
  search.push([title, "Interactive dashboard · Commerce demo", url]);
  if (url !== "review-portal.html")
    search.push(["API & events", "Exposed APIs, outbound calls and message topics · " + title, url + "?view=api"]);
  output.set(url, layout(common, {url, title, description: `Explore the ${title} with synthetic data from the read-only Commerce sample.`}, `
    <main id="main" class="demo-page">
      <div class="demo-bar"><h1>Commerce demo<span class="visually-hidden"> · ${title}</span></h1>
        <nav aria-label="Switch demo">${tabs}</nav>
        <p>Read-only sample</p>
        <a href="${guide}">Setup guide →</a>
      </div>
      <noscript><p>The interactive sample requires JavaScript. <a href="${guide}">Read the setup guide</a>.</p></noscript>
      <iframe width="100%" height="720" src="${frame}?v=${rev}" title="${title}"></iframe>
    </main>`));
}

const plans = JSON.parse(read("benchmarks/provider_example.json"));
const comparison = {
  url: "compare.html",
  title: "DepVoyage vs Graphify vs Repowise",
  description: "Compare standalone checks and combined change analysis in an interactive five-repository benchmark.",
};
search.push(
  ["Review a partial cancellation", "Impact analysis · Commerce demo", "dashboard.html?view=impact"],
  [comparison.title, "Compare", comparison.url],
  ["Compare evidence for partial cancellation", "Compare", "compare.html#demo"],
  ["Provider benchmarks", "Compare", "compare.html#benchmarks"],
  ["Investigate a warehouse timeout", "Incidents · Commerce demo", "dashboard.html?view=traces"],
  ["Try Team review", "Change review · Commerce demo", "dashboard.html?view=review"],
);
output.set(comparison.url, layout(common, comparison,
  compare(common, JSON.parse(read("benchmarks/comparison.json")), plans)));
output.set(
  "index.html",
  layout(
    common,
    null,
    home(
      common,
      tools.length,
      pages.get("CHANGELOG.md").headings[0],
      plans,
    ),
  ),
);
const suggested = [
  ["Install DepVoyage", "Quick start", "docs.html#install-it-yourself"],
  ["Connect a coding agent", "Quick start", "docs.html#connect-a-coding-agent"],
  ["Review a partial cancellation", "Commerce demo", "dashboard.html?view=impact"],
  ["MCP tool reference", "Reference", "tools.html"],
  ["Teams vs Enterprise", "Deployments", "products.html"],
];
writeFileSync("dist/search.js", "window.siteSearch=" + JSON.stringify({ entries: search, suggested }) + ";");
const publicUrls = [...output.keys()]
  .filter(url => !url.startsWith("commerce"))
  .map(url => `  <url><loc>${siteUrl}${url === "index.html" ? "" : url}</loc></url>`);
writeFileSync("dist/sitemap.xml", `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${publicUrls.join("\n")}
</urlset>
`);
writeFileSync("dist/robots.txt", `User-agent: *\nSitemap: ${siteUrl}sitemap.xml\n`);
for (const [url, html] of output) {
  for (const [, ref] of html.matchAll(/(?:href|src)="([^"]+)"/g)) {
    if (/^(https?:|mailto:)/.test(ref)) continue;
    const [targetUrl, anchor] = ref.split("#");
    const [file] = targetUrl.split("?");
    const target = output.get(file || url);
    if (
      (!target && !readdirSync("dist").includes(file)) ||
      (anchor && !target?.includes('id="' + decodeURIComponent(anchor) + '"'))
    )
      throw new Error(url + " contains a broken link to " + ref);
  }
  writeFileSync("dist/" + url, html);
}
console.log(
  "Checked " + output.size + " pages, " + search.length + " search entries and " + tools.length + " tools.",
);
