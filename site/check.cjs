const { chromium } = require("playwright-core"),
  fs = require("node:fs"),
  assert = require("node:assert/strict");
(async () => {
  const base = process.argv[2] || "http://127.0.0.1:8000/";
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage();
    const problems = [];
    page.on("pageerror", (e) => problems.push([page.url(), e.message.slice(0, 160)]));
    page.on("request", r => {
      if (new URL(r.url()).pathname.endsWith("/api") || r.method() !== "GET") problems.push(["unexpected API call", r.url()]);
    });
    page.on("response", (r) => {
      if (r.status() >= 400) problems.push([r.status(), r.url()]);
    });
    const pages = fs.readdirSync(__dirname + "/dist").filter((x) => x.endsWith(".html"));
    let diagrams = 0;
    for (let file of pages) {
      await page.setViewportSize({ width: 1350, height: 875 });
      await page.goto(base + file);
      await page.evaluate(() => document.fonts.ready);
      if (file.startsWith("commerce")) {
        assert.equal(await page.locator('meta[name="robots"]').getAttribute("content"), "noindex");
        const policy = await page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute("content");
        assert.match(policy, /connect-src 'none'/);
        if (file === "commerce-portal.html") assert.match(policy, /form-action 'none'/);
      } else {
        const canonical = file === "index.html" ? "" : file;
        assert.equal(await page.locator('link[rel="canonical"]').getAttribute("href"),
          "https://linson007.github.io/depvoyage/" + canonical);
        const description = await page.locator('meta[name="description"]').getAttribute("content");
        assert.ok(description.length > 40, file);
        assert.equal(await page.locator('meta[property="og:description"]').getAttribute("content"), description);
        assert.equal(await page.locator('meta[name="twitter:title"]').getAttribute("content"),
          await page.locator('meta[property="og:title"]').getAttribute("content"));
      }
      if (await page.locator(".diagram").count()) {
        await page
          .waitForFunction(
            () => [...document.querySelectorAll(".diagram")].every((el) => el.querySelector("svg")),
            null,
            { timeout: 15000 },
          )
          .catch(() => problems.push([file, "diagram"]));
        diagrams += await page.locator(".diagram svg").count();
        const invalid = await page
          .locator(".diagram")
          .evaluateAll((items) =>
            items.some((el) => el.innerText.includes("Syntax error") || !el.querySelector("svg g")),
          );
        if (invalid) problems.push([file, "missing nodes"]);
      }
      for (const width of [1350, 930, 380, 320]) {
        await page.setViewportSize({ width, height: 800 });
        const errors = await page.evaluate(() => {
          let errors = [];
          if (document.documentElement.scrollWidth > window.innerWidth + 1)
            errors.push("overflow " + document.documentElement.scrollWidth);
          if (document.querySelectorAll("h1").length !== 1) errors.push("h1");
          if ([...document.images].some((img) => !img.naturalWidth)) errors.push("image");
          if (
            [...document.querySelectorAll('a[href^="#"]')].some(
              (a) => !document.getElementById(a.hash.slice(1)),
            )
          )
            errors.push("anchor");
          return errors;
        });
        if (errors.length) problems.push([file, width, errors]);
      }
    }
    const sitemap = await page.request.get(base + "sitemap.xml");
    assert.ok(sitemap.ok());
    assert.match(await sitemap.text(), /\/products\.html<\/loc>/);
    for (const guide of ["vscode", "setup", "regressions"]) {
      assert.ok((await sitemap.text()).includes("/" + guide + ".html</loc>"));
    }
    assert.doesNotMatch(await sitemap.text(), /commerce[-.]|\/teams\.html/);
    assert.ok(!pages.includes("teams.html"));
    const robots = await page.request.get(base + "robots.txt");
    assert.match(await robots.text(), /^Sitemap: https:\/\/linson007\.github\.io\/depvoyage\/sitemap\.xml$/m);
    await page.goto(base);
    await page.locator(".hero .cta").click();
    await page.waitForURL("**/#setup");
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.locator("#setup .copy").click();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), await page.locator("#setup code").textContent());
    await page.goto(base);
    const update = page.locator(".news a");
    assert.doesNotMatch(await update.innerText(), /Unreleased/);
    await update.click();
    await page.waitForURL("**/changelog.html#*");
    const headingId = new URL(page.url()).hash.slice(1);
    assert.equal(await page.locator("h2").first().getAttribute("id"), headingId);
    await page.goBack();
    for (const url of ["context.html", "context.html#review-a-change", "shadow.html"]) {
      assert.equal(await page.locator(`.resource-list a[href="${url}"]`).count(), 1);
    }
    await page.click(".toggle");
    await page.keyboard.press("Tab");
    assert.ok(await page.locator('#primary a[href="docs.html"]').evaluate(el => el === document.activeElement));
    await page.keyboard.press("Escape");
    assert.equal(await page.locator(".toggle").getAttribute("aria-expanded"), "false");
    assert.ok(await page.locator(".toggle").evaluate(el => el === document.activeElement));
    await page.click(".toggle");
    await page.click('#primary a[href="products.html"]');
    await page.waitForURL("**/products.html");
    assert.equal(await page.locator(".deployments h1").innerText(), "Teams vs Enterprise");
    assert.equal(await page.title(), "Teams vs Enterprise · DepVoyage");
    assert.match(await page.locator('meta[name="description"]').getAttribute("content"), /shared release readiness/);
    for (const width of [1350, 380]) {
      await page.setViewportSize({ width, height: 800 });
      const readList = selector => page.locator(selector).evaluateAll(items =>
        items.map(item => [getComputedStyle(item).display, getComputedStyle(item).backgroundColor]));
      assert.deepEqual(await readList(".deployments article > ul:first-of-type > li"),
        [["flex", "rgb(255, 255, 255)"], ["flex", "rgb(239, 237, 255)"]]);
      assert.deepEqual(await readList("#enterprise-pilot-limits + ul > li"),
        Array.from({ length: 4 }, () => ["list-item", "rgba(0, 0, 0, 0)"]));
    }
    assert.match(await page.locator(".deployments h1 + p").innerText(), /both deployments are free and open source/i);
    assert.equal(await page.locator('.deployments a[href$="/LICENSE"]').count(), 1);
    assert.deepEqual(await page.locator(".deployments th").allTextContents(), ["Capability", "Teams", "Enterprise"]);
    for (const section of ["review-a-change-with-teams", "coordinate-a-release-with-enterprise"]) {
      await page.click(`.deployments a[href="#${section}"]`);
      await page.waitForURL(`**/products.html#${section}`);
      await page.locator("#" + section).waitFor();
    }
    await page.click('.deployments a[href="enterprise.html#start-the-shared-portal"]');
    await page.waitForURL("**/enterprise.html#start-the-shared-portal");
    await page.click(".search");
    await page.fill("dialog input", "teams vs enterprise");
    await page.locator('.results a[href="products.html#teams-vs-enterprise"]').click();
    await page.waitForURL("**/products.html#teams-vs-enterprise");
    await page.click(".toggle");
    await page.click('#primary a[href="dashboard.html"]');
    await page.waitForURL("**/dashboard.html");
    await checkDemo(page);
    await checkEnterprise(page, base);
    await page.goto(base);
    assert.equal(await page.locator(".hero .secondary").getAttribute("href"), "dashboard.html");
    for (const [view, title] of [["files", "Files"], ["api", "API & events"], ["impact", "Impact analysis"], ["traces", "Incidents"]]) {
      await page.click(`#review a[href="dashboard.html?view=${view}"]`);
      await page.waitForURL(`**/dashboard.html?view=${view}`);
      const frame = page.frameLocator(".demo-page iframe");
      assert.equal(await frame.locator("h1").innerText(), title);
      await page.goBack();
    }
    await page.click(".search");
    await page.fill("dialog input", "outbound calls");
    await page.locator('.results a[href="dashboard.html?view=api"]').waitFor();
    await page.locator('.results a[href="enterprise-dashboard.html?view=api"]').waitFor();
    assert.equal(await page.locator('.results a[href="review-portal.html?view=api"]').count(), 0);
    await page.locator('.results a[href="dashboard.html?view=api"]').click();
    await page.waitForURL("**/dashboard.html?view=api");
    await page.goto(base);
    await page.click('#dashboard a[href="docs.html#open-the-local-dashboard"]');
    await page.waitForURL("**/docs.html#open-the-local-dashboard");
    assert.equal(await page.title(), "DepVoyage");
    assert.equal(await page.locator("#open-the-local-dashboard ~ pre code").first().textContent().then((text) => text.trim()), "depvoyage web");
    assert.equal(await page.locator('article img[src="dashboard.png"]').count(), 1);
    await page.goto(base);
    assert.match(await page.locator("#setup code").textContent(), /depvoyage\/setup\.md/);
    const guide = await page.request.get(base + "setup.md");
    assert.equal(guide.status(), 200);
    assert.equal(await guide.text(), fs.readFileSync(__dirname + "/../setup.md", "utf8"));
    assert.match(await guide.text(), /depvoyage init --yes --client codex/);
    assert.match(await guide.text(), /--repos-only/);
    assert.match(await guide.text(), /depvoyage worktrees list/);
    const openSetupOptions = () => page.locator(".setup-options summary").click();
    await openSetupOptions();
    await page.click('#setup a[href="docs.html#choose-an-active-worktree"]');
    await page.waitForURL("**/docs.html#choose-an-active-worktree");
    assert.match(await page.locator("#choose-an-active-worktree ~ pre code").first().innerText(), /worktrees select api/);
    await page.goto(base);
    assert.match(await guide.text(), /depvoyage refresh --repo api/);
    assert.match(await guide.text(), /depvoyage workspaces list/);
    await openSetupOptions();
    await page.click('#setup a[href="docs.html#select-a-workspace"]');
    await page.waitForURL("**/docs.html#select-a-workspace");
    const examples = page.locator("#select-a-workspace ~ pre code");
    assert.ok((await examples.first().innerText()).includes("depvoyage refresh ~/projects/shop --repo api"));
    assert.match(await examples.nth(1).innerText(), /depvoyage refresh --workspace shop --repo api/);
    assert.match(await page.locator("#refresh-individual-repositories ~ pre code").first().innerText(), /--parallel 4/);
    await page.goto(base);
    await openSetupOptions();
    await page.click('#setup a[href="docs.html#run-a-first-review"]');
    await page.waitForURL("**/docs.html#run-a-first-review");
    assert.match(await page.locator("#run-a-first-review ~ pre code").first().innerText(), /review --staged/);
    await page.goto(base);
    await openSetupOptions();
    await page.click('#setup a[href="readiness.html#compatibility-in-1x"]');
    await page.waitForURL("**/readiness.html#compatibility-in-1x");
    await page.locator("#upgrade-and-rollback").waitFor();
    await page.goto(base);
    await openSetupOptions();
    await page.click('#setup a[href="docs.html#upgrade-depvoyage"]');
    await page.waitForURL("**/docs.html#upgrade-depvoyage");
    assert.match(await page.locator("#upgrade-depvoyage ~ pre code").first().innerText(), /depvoyage upgrade/);
    await page.goto(base);
    await openSetupOptions();
    await page.click('#setup a[href="docs.html#choose-what-to-index"]');
    await page.waitForURL("**/docs.html#choose-what-to-index");
    assert.match(await page.locator("#change-a-saved-selection ~ .table table").first().innerText(), /--reconfigure/);
    await page.goto(base);
    await page.click('#setup a[href="setup.html"]');
    await page.waitForURL("**/setup.html");
    assert.equal(await page.locator('article a[href="enterprise.html#check-cucumber-steps"]').count(), 1);
    for (const guide of ["vscode", "setup", "regressions"]) {
      assert.equal(await page.locator(`#directory a[href="${guide}.html"]`).count(), 1);
    }
    await page.goto(base);
    await page.click('.resource-list a[href="tools.html"]');
    await page.locator('article p a[href="#compact-mode"]').click();
    await page.waitForURL("**/tools.html#compact-mode");
    const build = await page.locator("footer .rev").getAttribute("href");
    const source = await page.locator(".byline a").getAttribute("href");
    assert.match(source, /\/blob\/[0-9a-f]{40}\/depvoyage\/graph\.py$/);
    assert.equal(source.split("/").at(-3), build.split("/").at(-1));
    assert.equal(await page.locator("#review-tools + p + p a").count(),8);
    const reviewArgs = await page.locator("#review_change + p + ul").innerText();
    assert.match(reviewArgs, /paths · array of strings · 1–100 items · each string · 1–512 characters/);
    assert.match(reviewArgs, /conditions · array of strings · up to 16 items · each string · 1–100 characters/);
    await page.locator('article p a[href="#impact_summary"]').click();
    await page.waitForURL("**/tools.html#impact_summary");
    assert.match(await page.locator("#impact_summary + p + ul").innerText(), /paths · array of strings · 1–100 items/);
    await page.goto(base);
    for (const target of ["products.html", "small-team.html#draft-a-team-review", "vscode.html",
      "enterprise.html#choose-pr-gate-checks", "review-portal.html", "dashboard.html?view=review"]) {
      await page.click(`#teams a[href="${target}"]`);
      await page.waitForURL(`**/${target}`);
      if (target.includes("#")) await page.locator("#" + target.split("#")[1]).waitFor();
      if (target === "vscode.html") {
        const extension = require("../editors/vscode/package.json");
        const guide = await page.locator("article").innerText();
        for (const command of extension.contributes.commands) assert.ok(guide.includes(command.title));
      }
      if (target.includes("?")) assert.equal(await page.frameLocator(".demo-page iframe").locator("h1").innerText(), "Team review");
      await page.goto(base);
    }
    await page.click('#teams a[href="enterprise.html"]');
    await page.waitForURL("**/enterprise.html");
    assert.equal(await page.locator("h1").textContent(), "One service graph for many teams");
    await page.goto(base);
    assert.equal((await page.innerText(".carrier")).trim(), "Shipping");
    if (process.env.DEMO_SHOTS) {
      const viewport = page.viewportSize();
      for (const width of [1280, 320]) {
        await page.setViewportSize({width, height:800});
        await page.locator(".network").screenshot({path:`/tmp/depvoyage-subscribers-${width}.png`});
      }
      await page.setViewportSize(viewport);
    }
    await page.click(".carrier");
    assert.match(await page.textContent(".caption"), /Shipping/);
    for (const [button, mode, count] of [
      ["#graphify", "native+repowise", 22],
      ["#repowise", "native", 17],
      ["#graphify", "native+graphify", 20],
      ["#repowise", "combined", 26],
    ]) {
      await page.click(button);
      const result = page.locator(".reports [data-mode]:visible");
      assert.equal(await result.getAttribute("data-mode"), mode);
      assert.equal(await result.locator("dd").nth(2).textContent(), String(count));
    }
    await page.click('.compare-links a[href="compare.html"]');
    await page.waitForURL("**/compare.html");
    assert.equal(await page.title(), "DepVoyage vs Graphify vs Repowise · DepVoyage");
    await page.locator('.compare-jumps a[href="#demo"]').click();
    await page.waitForURL("**/compare.html#demo");
    assert.equal(await page.locator("fieldset legend").textContent(), "Evidence sources");
    assert.equal(await page.locator('[data-result]:visible').getAttribute("data-result"), "combined");
    for (const [mode, hits, endpoints] of [
      ["graphify", 2, 0], ["repowise", 3, 0], ["native", 5, 3],
      ["native+graphify", 6, 4], ["native+repowise", 5, 3], ["combined", 6, 4],
    ]) {
      await page.click(`[data-input="${mode}"]`);
      const result = page.locator("[data-result]:visible");
      assert.equal(await result.getAttribute("data-result"), mode);
      assert.equal(await result.locator(".found").count(), hits);
      assert.equal(await result.locator(".lab-title strong").textContent(), `${hits}/6 links · ${endpoints} endpoints`);
      assert.match(await page.locator("#comparison-status").textContent(), new RegExp(`${hits} of 6 links, ${endpoints} endpoints`));
    }
    assert.deepEqual(await page.locator("#standalone td:nth-child(2)").allTextContents(), ["2/2", "3/4", "5/6"]);
    await page.click(".toggle");
    await page.click('#primary a[href="docs.html"]');
    await page.waitForURL("**/docs.html");
    const outline = page.locator(".compact-toc");
    await outline.locator("summary").click();
    await outline.locator('a[href="#connect-a-coding-agent"]').click();
    await page.waitForURL("**/docs.html#connect-a-coding-agent");
    assert.equal(await outline.getAttribute("open"), null);
    assert.ok(await page.locator("#connect-a-coding-agent").evaluate(el => {
      return el.getBoundingClientRect().top >= document.querySelector("header").getBoundingClientRect().bottom;
    }));
    await page.goto(base + "docs.html");
    await page.click(".sidebar button");
    await page.locator('#directory a[href="tools.html"]').click();
    await page.waitForLoadState("load");
    await page.waitForFunction(() => Boolean(document.querySelector(".search").onclick));
    await page.keyboard.press("/");
    assert.equal(await page.locator(".search-status").textContent(), "Popular destinations");
    assert.equal(await page.locator(".results a").count(), 5);
    await page.fill("dialog input", "release");
    assert.match(await page.locator(".search-status").textContent(), /^\d+ results$/);
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("End");
    assert.ok(await page.locator(".results a:last-child").evaluate(el => el === document.activeElement));
    await page.keyboard.press("Home");
    assert.ok(await page.locator(".results a:first-child").evaluate(el => el === document.activeElement));
    for (const [query, target] of [
      ["VS Code extension", "vscode.html#depvoyage-for-visual-studio-code"],
      ["compare saved reviews", "small-team.html#compare-saved-reviews"],
      ["--gate-on", "enterprise.html#choose-pr-gate-checks"],
      ["impact_summary --expected_generation", "tools.html#impact_summary"],
      ["--analysis_mode", "tools.html#review_change"],
      ["partial cancellation", "dashboard.html?view=impact"],
    ]) {
      await page.fill("dialog input", query);
      assert.equal(await page.locator(`.results a[href="${target}"]`).count(), 1);
    }
    await page.fill("dialog input", "--gate-o");
    assert.equal(await page.locator('.results a[href="enterprise.html#choose-pr-gate-checks"]').count(), 1);
    await page.fill("dialog input", "partial cancellation");
    assert.equal(await page.locator(".results a").first().getAttribute("href"), "dashboard.html?view=impact");
    await page.fill("dialog input", "impact_summary --expected_generation");
    assert.equal(await page.locator(".results a").first().getAttribute("href"), "tools.html#impact_summary");
    await page.locator(".close-search").click();
    assert.ok(await page.locator("dialog").isHidden());
    await page.keyboard.press("/");
    await page.fill("dialog input", "python_impact");
    await page.keyboard.press("Enter");
    await page.waitForURL("**/tools.html#python_impact", { timeout: 5000 });
    await page.waitForFunction(() => Boolean(document.querySelector(".search").onclick));
    await page.keyboard.press("/");
    await page.fill("dialog input", "locate_code");
    await page.keyboard.press("Enter");
    await page.waitForURL("**/tools.html#locate_code", { timeout: 5000 });
    await page.goto(base + "system.html");
    await page.waitForSelector(".diagram svg");
    await page.locator(".zoom").first().click({ timeout: 5000 });
    assert.equal(await page.locator(".zoom").first().getAttribute("aria-pressed"), "true");
    console.log(
      "pages",
      pages.length,
      "diagrams",
      diagrams,
      "problems",
      JSON.stringify(problems).slice(0, 1200),
    );
    assert.equal(problems.length, 0);
  } finally {
    await browser.close();
  }
})();

async function checkDemo(page) {
  page.setDefaultTimeout(6000);
  const demo = page.frameLocator(".demo-page iframe");
  const click = selector => demo.locator(selector).first().click();
  const visited = new Set();
  const route = async id => {
    visited.add(id);
    const menu = demo.locator("#sections");
    await menu.waitFor({state:"attached"});
    if (await menu.isVisible()) await menu.selectOption(id);
    else await click(`nav [data-page="${id}"]`);
    assert.equal(await demo.locator("#error").textContent(), "");
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1), id);
  };
  // Every local view must be covered by the demo or have an explicit reason for exclusion.
  // The Enterprise demo adds hub freshness. Authentication and writes stay in check-portal.cjs.
  const localOnly = {
    repos: "Private workspace management",
    tools: "Local MCP configuration and provider imports",
    compare: "Requires local Git branches",
    packages: "The Commerce sample has no package manifests",
  };
  // The static nav exists before the iframe's deferred scripts populate the registry.
  await demo.locator("#review-order").waitFor({state:"attached"});
  const {local, visible} = await demo.locator("nav").evaluate(nav => ({
    local: Object.keys(pages),
    visible: [...nav.querySelectorAll("button")].map(button => button.dataset.page),
  }));
  assert.deepEqual([...visible, "freshness", ...Object.keys(localOnly)].sort(), local.sort(),
    "Add new dashboard views to the sample or explain why they are local-only");
  for (const width of [1280, 1024, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 720 });
    await route("home");
    assert.equal(await demo.getByLabel("Dashboard section").isVisible(), width <= 800);
    const bounds = await demo.locator(".canvas").boundingBox();
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/dv-home-${width}.png`});
    const topic = await demo.locator('[data-node="topic:order.cancelled"]').boundingBox();
    assert.ok(bounds.width > Math.min(width - 40, 500), "Dashboard fills available space");
    if (width > 600) assert.ok(bounds.y + bounds.height <= 720, "Map visible on laptop");
    else assert.ok(topic.width > 120 && topic.height > 48, "Readable mobile nodes");
  }
  for (const width of [1350, 320]) {
    await page.setViewportSize({width, height: 880});
    await route("home");
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/depvoyage-preview-${width}.png`});
    if (width > 800) {
      await click("#review-order");
      await demo.locator(".file-review").waitFor();
      await click("#close");
    }
    await click('[data-node="topic:order.cancelled"]');
    await click('dialog [data-file="orders/api.py"]');
    assert.match(await demo.locator(".file-review").innerText(), /2 other services/);
    await click("#close");
    await demo.locator("[name=project-type]").selectOption("Frontend");
    assert.match(await demo.locator("#project-advice").innerText(),/component usage/);
    assert.equal(await demo.locator("#project-advice [data-page]").getAttribute("data-page"),"api");
    await route("runtime");
    await click("#runtime-check button");
    await demo.locator("#results").getByText("unseen",{exact:true}).first().waitFor();
    assert.equal(await demo.locator("#history, #keep-draft").count(),0);
    await route("files");
    await demo.locator("#files [name=query]").fill("api.py");
    await click("#files button");
    assert.equal(await demo.locator(".file-row").count(), 1);
    await click(".file-row");
    await click('dialog [data-file="orders/tests/test_cancel.py"]');
    await click("[data-back]");
    await click("#close");
    await route("health");
    await click('.tile[data-status="tests"]');
    await demo.locator('.file-row[data-file="orders/tests/test_cancel.py"] .test-file').waitFor();
    assert.equal(await demo.locator(".file-row").count(), 1);
    await click(".file-row");
    await demo.locator(".file-review .test-details").getByText("Test file").waitFor();
    await click("#close");
    await route("health");
    await click('[data-section="debt"]');
    await route("symbols");
    await demo.locator("#filter [name=query]").fill("cancelOrder");
    await click("#filter button");
    await click('[data-node-impact="python:orders/api.py.cancel_order"]');
    await demo.locator("dialog h2").getByText(/Impact/).waitFor();
    await click("#close");
    await click('[data-node="python:orders/api.py.cancel_order"]');
    await click("#close");
    await route("architecture");
    await click('[data-section="architecture"]');
    await click('.lanes [data-unit="shipping/"]');
    assert.equal(await demo.locator(".focus-unit strong").innerText(), "shipping");
    await click(".focus-unit [data-folder]");
    await demo.locator('.file-row[data-file="shipping/listener.py"]').waitFor();
    await route("services");
    if (await demo.locator(".service-map").count()) await click("[data-list]");
    await click('[data-service="orders/"]');
    await demo.locator(".service-map").waitFor();
    await click("#view [data-folder]");
    await demo.locator('.file-row[data-file="orders/api.py"]').waitFor();
    await route("links");
    await demo.locator("#filter [name=relation]").selectOption("consumes");
    await click("#filter button");
    await demo.locator(".legend").getByText(/Showing 2 of 2/).waitFor();
    assert.equal(await demo.locator("[data-pick], [data-export-page], [data-refresh]").count(),0);
    await click('[data-zoom="0.75"]');
    await route("api");
    await demo.locator("#catalog-title").getByText("Exposed APIs").waitFor();
    await click('.catalog-operation[data-method="POST"] summary');
    await click('.catalog-operation[open] [data-file="orders/api.py"]');
    await demo.locator(".file-review mark").getByText(/@app.post/).waitFor();
    await click("#close");
    await click('[data-catalog-section="outbound"]');
    await demo.locator(".catalog-operation summary").getByText("https://wms.example/release").waitFor();
    assert.equal(await demo.locator(".catalog-operation").count(), 2);
    await demo.locator('#catalog-filter [name=unresolved]').check();
    await demo.locator(".catalog-status").getByText("No matches", {exact:true}).waitFor();
    await click("[data-catalog-reset]");
    await demo.locator(".catalog-operation").first().waitFor();
    await demo.locator('#catalog-filter [name=method]').selectOption("GET");
    await demo.locator(".catalog-status").getByText("No matches", {exact:true}).waitFor();
    await click("[data-catalog-reset]");
    await click('[data-catalog-section="topics"]');
    await demo.locator("#catalog-filter input[type=search]").fill("order.cancelled");
    await click("#catalog-filter button.primary");
    await demo.locator(".catalog-count").getByText("3 sources", {exact:true}).waitFor();
    await click(".catalog-operation summary");
    assert.deepEqual(await demo.locator(".catalog-evidence-role").allTextContents(), ["Publisher", "Consumer", "Consumer"]);
    await demo.locator('#catalog-filter [name=role]').selectOption("Consumer");
    await demo.locator(".catalog-count").getByText("2 sources", {exact:true}).waitFor();
    await demo.locator('#catalog-filter [name=scope]').selectOption("@warehouse");
    await demo.locator(".catalog-count").getByText("1 source", {exact:true}).waitFor();
    await click(".catalog-operation summary");
    await click('.catalog-operation [data-file="warehouse/release.py"]');
    await demo.locator(".file-review mark").getByText(/@broker.subscriber/).waitFor();
    await click("#close");
    await demo.getByLabel("Include test code").check();
    await demo.locator(".catalog-count").getByText("1 source", {exact:true}).waitFor();
    assert.equal(await demo.getByLabel("Include test code").isChecked(), true);
    await click("[data-catalog-reset]");
    await demo.locator('#catalog-filter [name=role]').selectOption("Observed publisher");
    const observedTopic=demo.locator(".catalog-operation").filter({hasText:"commerce/shipment.dispatched"});
    await observedTopic.locator("summary").click();
    assert.deepEqual(await observedTopic.locator(".catalog-evidence-role").allTextContents(), ["Observed publisher"]);
    await observedTopic.locator('[data-file="partners/rules.depvoyage.jsonl"]').click();
    await demo.locator(".file-review mark").filter({hasText:/observed_publish/}).waitFor();
    assert.doesNotMatch(await demo.locator(".file-review mark").innerText(), /observed_consume/);
    await click("#close");
    await click("[data-catalog-reset]");
    for (const [id, title] of [["rpc", "gRPC"], ["schemas", "Schemas"]]) {
      await click(`[data-catalog-section="${id}"]`);
      await demo.getByRole("heading", {name: title, exact:true}).waitFor();
      await demo.locator(".catalog-status").getByText("No matches", {exact:true}).waitFor();
    }
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1));
    await route("review");
    await demo.getByRole("button", {name:"Build review draft", exact:true}).click();
    const summary = demo.getByRole("heading", {name:"Change review summary", exact:true});
    await summary.waitFor();
    assert.equal(await summary.evaluate(h => h === document.activeElement), true);
    await demo.getByRole("heading", {name:"Who to involve", exact:true}).waitFor();
    await demo.locator(".review-findings").getByText(/^shop\/warehouse · CODEOWNERS/).waitFor();
    await demo.getByText(/Totals use the current index/).waitFor();
    assert.match(await demo.locator(".review-guidance").innerText(), /Commerce sample/);
    assert.deepEqual(await demo.locator("#team-review-output .review-counts strong").allTextContents(), ["2", "2", "1", "0"]);
    await demo.locator("#team-review-output").getByText(/Confirm before_dispatch, paid/).first().waitFor();
    const mapping = demo.locator("#team-review-output summary").filter({hasText:"Check capability mapping · topic:order.cancelled"});
    await mapping.click();
    await demo.locator("#team-review-output pre").getByText(/capability:REPLACE_ME/).first().waitFor();
    await mapping.click();
    // Saved reviews contain private evidence. Editor links depend on local paths and handlers.
    assert.equal(await demo.locator('#history, a[href^="cursor:"], a[href^="vscode:"]').count(),0);
    // Regeneration and undo require a private editable draft.
    assert.equal(await demo.locator("#applyDraft, #undoDraft").count(), 0);
    // Prior contracts require a private refresh. Commerce represents a single snapshot.
    assert.equal(await demo.locator(".previous-contracts").count(), 0);
    // The sample offers precomputed file sets. Live Git status and indexed-file search require a private workspace.
    assert.equal(await demo.locator("#saveReview, #markdown, #review-git-files, #review-file-search, #loadNotes, #draft [name=manifest]").count(), 0);
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1));
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/depvoyage-review-${width}.png`});
    await demo.getByRole("button", {name:"Preview draft", exact:true}).click();
    await demo.locator("#team-markdown pre").getByText(/Team change review/).waitFor();
    await click('#results [data-file="warehouse/release.py"]');
    await demo.locator(".file-review mark").first().waitFor();
    await click("dialog [data-draft-path]");
    await demo.locator("#team-review-output > .panel > p").getByText("warehouse", {exact:true}).waitFor();
    const paths = demo.getByLabel("Sample changed files", {exact:true});
    assert.equal(await paths.inputValue(), "warehouse/release.py");
    assert.ok(await demo.locator(".review-scope").evaluate(el => el.open));
    await paths.selectOption({label:"orders/api.py + shipping/listener.py"});
    await demo.locator("#previousReview").getByText(/File selection changed/).waitFor();
    await click("#draft button");
    await demo.locator("#team-review-output").getByText("orders, shipping", {exact:true}).waitFor();
    await route("impact");
    const proposal = demo.locator("#impact-proposal");
    const files = demo.locator("#impact-files");
    assert.equal(await files.isVisible(), false);
    await proposal.getByRole("button", {name:"Analyze proposal"}).click();
    await demo.locator("#results").getByText("Blocked", {exact:true}).last().waitFor();
    await demo.getByText("Blocking policy · partners/rules.depvoyage.jsonl:2", {exact:true}).click();
    await demo.locator(".impact-policy pre").getByText(/Fictional warehouse policy 42/).waitFor();
    await click(".impact-policy [data-file]");
    await demo.locator(".file-review h2").getByText("partners/rules.depvoyage.jsonl").waitFor();
    await click("#close");
    await demo.getByLabel("Order conditions").selectOption("paid");
    assert.equal(await demo.locator("#results h2").count(), 0);
    await proposal.getByRole("button", {name:"Analyze proposal"}).click();
    await demo.locator("#results").getByText("Needs confirmation", {exact:true}).first().waitFor();
    assert.equal(await demo.locator("#results .bad").count(), 0);
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1), "proposal impact");
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/depvoyage-proposal-${width}.png`});
    const removal = proposal.getByLabel("Proposed removal (optional)");
    await removal.selectOption("topic:order.cancelled");
    await proposal.getByRole("button", {name:"Analyze proposal"}).click();
    await demo.locator(".removal-impact").getByText(/2 other services/).waitFor();
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1), "removal impact");
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/depvoyage-removal-${width}.png`});
    await click('.removal-impact [data-file="shipping/listener.py"]');
    await demo.locator(".file-review mark").first().waitFor();
    await click("#close");
    await removal.selectOption("route:POST /v1/orders/cancel");
    await proposal.getByRole("button", {name:"Analyze proposal"}).click();
    await demo.locator(".removal-impact").getByText(/no visible consumers/).waitFor();
    await removal.selectOption("");
    await demo.locator("#impact-requirement").selectOption("Audit cancellation endpoint");
    await proposal.getByRole("button", {name:"Analyze proposal"}).click();
    await demo.getByText("Review a suggested route mapping").first().click();
    assert.match(await demo.locator("#results details pre").first().innerText(), /implements/);
    await demo.getByRole("button", {name:"Check changed files"}).click();
    assert.equal(await proposal.isVisible(), false);
    assert.equal(await demo.locator("#results h2").count(), 0);
    assert.equal(await files.locator("textarea, input").count(), 0);
    await demo.getByLabel("Sample changed files").selectOption({label:"orders/api.py + shipping/listener.py"});
    await files.getByRole("button", {name:"Analyze files"}).click();
    assert.match(await demo.locator("#results").innerText(), /Changed services .*orders, shipping/);
    await demo.locator("#results").getByText(/1 other service/).waitFor();
    await demo.locator('#results .impact-citations [data-file="warehouse/release.py"]').click();
    await demo.locator(".file-review mark").getByText(/@broker.subscriber/).waitFor();
    await click("#close");
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1), "file impact");
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/depvoyage-file-impact-${width}.png`});
    await demo.getByRole("button", {name:"Describe a change"}).click();
    assert.equal(await demo.getByLabel("Order conditions").inputValue(), "paid");
    await route("traces");
    await demo.getByText(/order cancellation hit a warehouse timeout in staging/).waitFor();
    await demo.locator("#trace-filter").fill("staging");
    await demo.getByRole("button", {name: /Inspect trace/}).click();
    await demo.locator(".trace-finding").getByText("Deployment unknown").waitFor();
    await demo.getByRole("heading", {name: "Likely failure"}).waitFor();
    await demo.getByRole("heading", {name: "Recorded evidence"}).waitFor();
    await demo.getByRole("heading", {name: "Possible callers in source"}).waitFor();
    await demo.getByText("Caller unverified", {exact: true}).waitFor();
    await demo.getByText("POST https://wms.example/release", {exact: true}).waitFor();
    assert.match(await demo.locator(".trace-events").innerText(), /HTTP 504.*Nearby context/s);
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1), "trace results");
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/depvoyage-incidents-${width}.png`});
    await click('#results [data-file="warehouse/release.py"]');
    assert.match(await demo.locator(".file-review mark").innerText(), /requests.post/);
    await click("#close");
    await route("search");
    // Regular expressions use the optional local RE2 engine. The public demo has no server.
    assert.equal(await demo.locator('#search [name=mode] option[value="regex"]').count(), 0);
    await demo.locator("#search [name=language]").selectOption("Python");
    await demo.locator("#search textarea").fill("CANCEL_ORDER");
    await demo.locator("#search [name=whole_words]").check();
    await demo.locator("#search [name=folder]").fill("orders");
    await demo.locator("#search [name=masks]").fill("*.py,!test_*.py");
    await click("#search button");
    await demo.locator("#results mark").getByText("cancel_order", {exact:true}).waitFor();
    assert.equal(await demo.locator("#results .search-file").count(), 1);
    await demo.locator("#search [name=match_case]").check();
    await click("#search button");
    await demo.getByText("No matches in retained source for this scope.").waitFor();
    await demo.locator("#search [name=match_case]").uncheck();
    await demo.locator("#search textarea").fill('async def cancel_order(order_id):\n    await');
    await click("#search button");
    await demo.locator("#results mark").getByText("await", {exact:true}).waitFor();
    assert.ok(await demo.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1), "search results");
    assert.equal(await demo.locator("#results [data-copy]").getAttribute("data-copy"), "orders/api.py:2");
    if (process.env.DEMO_SHOTS) await page.screenshot({path: `/tmp/depvoyage-search-${width}.png`});
    await click("#results [data-file]");
    await demo.locator(".file-review mark").getByText(/cancel_order/).waitFor();
    await click("#close");
    await demo.locator("#search [name=mode]").selectOption("keywords");
    await demo.locator("#search textarea").fill("cancel_order");
    await click("#search button");
    await demo.getByRole("heading", {name:"Ranked results"}).waitFor();
    await demo.locator("#results mark").first().waitFor();
    const recent = demo.locator("#search [name=recent]");
    await recent.selectOption(await recent.locator("option").filter({hasText:"CANCEL_ORDER"}).last().getAttribute("value"));
    await demo.locator("#results mark").getByText("cancel_order", {exact:true}).waitFor();
  }
  assert.deepEqual([...visited].sort(), visible.sort(), "Exercise every public dashboard view");
  page.setDefaultTimeout(30000);
}

async function checkEnterprise(page, base) {
  page.setDefaultTimeout(6000);
  const frame = page.frameLocator(".demo-page iframe");
  const click = selector => frame.locator(selector).first().click();
  const fits = async () => assert.ok(await frame.locator("body").evaluate(b => b.scrollWidth <= b.clientWidth + 1));
  for (const width of [1280, 320]) {
    await page.setViewportSize({width, height:850});
    await page.goto(base);
    await page.click('#teams a[href="enterprise-dashboard.html"]');
    await frame.getByRole("heading", {name:"Organization", exact:true}).waitFor();
    assert.equal(await frame.locator("progress").getAttribute("value"), "2");
    assert.match(await frame.locator("#view").innerText(), /Deployment · staging/);
    await fits();
    await click('.metrics [data-page="freshness"]');
    await frame.getByText("Hub synchronization").waitFor();
    await page.waitForURL("**/enterprise-dashboard.html?view=freshness");
    assert.match(await page.title(), /Commerce demo/);
    assert.match(await frame.locator("#view").innerText(), /Waiting for 333/);
    await fits();
    await click('[data-page="services"]:visible');
    await frame.locator('[data-service="orders/"]').waitFor();
    await page.goto(base + "enterprise-dashboard.html?view=api");
    await frame.getByRole("heading", {name:"Exposed APIs", exact:true}).waitFor();
    await click('[data-catalog-section="topics"]');
    await frame.locator(".catalog-count").getByText("3 sources", {exact:true}).waitFor();
    await fits();
    await page.goto(base + "enterprise-dashboard.html?view=review");
    await click("#onlyPending");
    assert.equal(await frame.locator('[data-pending]:visible').count(), 2);
    await click("#draft button");
    await frame.getByText("Repository coverage", {exact:true}).waitFor();
    await click("#issuesOnly");
    assert.equal(await frame.locator('[data-issue]:visible').count(), 1);
    await click('[data-issue="true"] summary');
    assert.match(await frame.locator("[data-issue=true]").innerText(), /Indexed · aaa/);
    assert.equal(await frame.locator('input[type=file], #saveNotes, #saveReview, .migration').count(), 0);
    await fits();
    await page.click('.demo-bar a[href="review-portal.html"]');
    await frame.locator("#screen > input").fill("blocked");
    assert.equal(await frame.locator("#screen section").count(), 1);
    await click("#screen details summary");
    assert.match(await frame.locator("#screen").innerText(), /Partial reservations/);
    assert.equal(await frame.locator('#login, #logout, input[type=password], #screen form').count(), 0);
    await fits();
    await click("#timeline");
    await page.waitForURL("**/review-portal.html?view=timeline");
    await page.reload();
    const filter = frame.getByRole("textbox", { name: "Filter by artifact, repository or reference" });
    await filter.fill("no-such-commerce-artifact");
    await frame.getByText("No visible matches.").waitFor();
    await filter.clear();
    const time = frame.locator("input[type=datetime-local]");
    await time.fill("2026-09-21T16:00");
    await frame.getByText("No visible matches.").waitFor();
    await time.fill("2026-09-21T14:13");
    assert.equal(await frame.locator("#screen .panel").count(), 4);
    await fits();
    await click("#impact");
    await click("#screen form button");
    await click('#screen button:has-text("warehouse/release.py")');
    await frame.locator("dialog[open]").waitFor();
    await click("#close");
    await click("#search");
    await frame.locator("#screen input").fill("cancel_order");
    await click("#screen form button");
    await click('#screen button:has-text("orders/api.py")');
    assert.match(await frame.locator("dialog pre").innerText(), /cancel_order/);
    await click("#close");
    await click("#registry");
    await frame.locator("#screen details").first().waitFor();
    await page.click('.demo-bar a[href="dashboard.html"]');
    await frame.locator("#review-order").waitFor({state:"attached"});
  }
  page.setDefaultTimeout(30000);
}
