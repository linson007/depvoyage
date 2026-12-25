/* Run from a checkout with Chrome and the site's dev dependencies installed. */
const { chromium } = require("playwright-core");
const { spawn, execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const assert = require("node:assert/strict");
const { once } = require("node:events");
const root = path.dirname(__dirname);
async function check() {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "depvoyage-web-"));
  const proc = spawn(
    process.env.PYTHON || "python3",
    ["-m", "depvoyage", "web", "--home", home, "--port", "0", "--no-browser"],
    { cwd: root, stdio: ["ignore", "pipe", "inherit"] },
  );
  const exit = once(proc, "exit");
  let browser;
  try {
    const data = await Promise.race([
      once(proc.stdout, "data"),
      exit.then(() => {
        throw Error("Dashboard closed");
      }),
    ]);
    const url = data[0].toString().split("\n")[1];
    assert.equal(
      (await fetch(new URL("/api", url), { method: "POST", body: "{}" }))
        .status,
      403,
    );
    browser = await chromium.launch({ channel: "chrome", headless: true });
    const page = await browser.newPage({
      viewport: { width: 1350, height: 890 },
    });
    page.setDefaultTimeout(7000);
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    const click = (s) => page.locator(s).first().click();
    const route = async (id) => {
      await click("nav [data-page=" + id + "]");
      await page.waitForSelector("h1");
    };
    await page.goto(url);
    await page.waitForSelector(".canvas");
    assert.equal(new URL(page.url()).hash, "");
    if (process.env.PREVIEW)
      await page.screenshot({ path: process.env.PREVIEW });
    await click("#guide");
    await page.getByText("Suggested questions").waitFor();
    await click("[data-filter]");
    await page.waitForSelector("#filter");
    await route("home");
    await click("[data-node]");
    await click("#close");
    await route("files");
    await page.fill('#files [name=query]', "api.py");
    await click("#files button");
    await page.waitForSelector('.file-row[data-file="orders/api.py"]');
    assert.equal(await page.locator(".file-row").count(), 1);
    await click(".file-row");
    await page.locator(".file-review pre").first().getByText(/cancel_order/).waitFor();
    await page.locator(".file-review").getByText("2 other services").waitFor();
    await page.locator(".file-review").getByText("2 teams").waitFor();
    if (process.env.FILE_PREVIEW) await page.screenshot({path:process.env.FILE_PREVIEW});
    assert.match(await page.locator(".file-review [data-copy]").first().getAttribute("data-copy"), /impact_summary --path=orders\/api.py/);
    await click('.file-review [data-file="warehouse/release.py"]');
    await page.locator(".file-review h2").getByText("warehouse/release.py").waitFor();
    await page.setViewportSize({width:390, height:840});
    assert(await page.evaluate(() => document.querySelector("dialog").scrollWidth <= document.querySelector("dialog").clientWidth));
    await click("#close");
    await page.setViewportSize({width:1350, height:890});
    await route("services");
    await click('[data-service="orders/"]');
    await page.waitForSelector(".service-map");
    assert.equal(await page.locator(".service-map [data-service]").count(), 2);
    await click('.service-map [data-service="shipping/"]');
    await page.waitForSelector('.service-map [data-service="orders/"]');
    await route("impact");
    await click("form button");
    await page.waitForSelector("#results .bad");
    await page.fill("#changed textarea", "orders/api.py\norders/api.py\nmissing.py");
    await click("#changed button");
    await page.locator("#results").getByText(/Missing from this index.*missing.py/).waitFor();
    await page.locator("#results").getByText("2 other services").waitFor();
    await route("api");
    await page.waitForSelector("details");
    await route("traces");
    await click("[data-trace]");
    await page.waitForSelector("#results .bad");
    await route("links");
    await page.fill("[name=node]", "topic:order.cancelled");
    await page.fill("[name=end]", "url:https://wms.example/release");
    await click("#path button");
    await page.waitForSelector("#pathResult details");
    await route("tools");
    await page.waitForSelector("#copy");
    await route("search");
    await page.fill("form input", "release");
    await click("form button");
    await page.waitForSelector("#results pre");
    await click("#results [data-file]");
    await page.waitForSelector(".file-review");
    await click("#close");
    await route("repos");
    const workspace = path.join(home, "depvoyage_testing");
    const repos = ["api", "batch", "consumer"];
    for (const repo of repos) {
      fs.mkdirSync(path.join(workspace, repo, ".git"), { recursive: true });
      fs.writeFileSync(path.join(workspace, repo, "main.py"), "pass");
    }
    const git = (...args) => execFileSync("git", ["-C", path.join(workspace, "api"),
      "-c", "user.name=Example", "-c", "user.email=example@example.org", "-c", "commit.gpgsign=false", ...args]);
    git("init", "-q");
    git("add", "main.py");
    git("commit", "-qm", "Initial checkout");
    git("worktree", "add", "-qb", "feature/orders", "../api-feature");
    fs.cpSync(path.join(root, "example"), path.join(workspace, "examples"), { recursive: true });
    fs.writeFileSync(path.join(workspace, "examples", "package.json"),
      JSON.stringify({dependencies: {"@shop/sdk": "^2.1.0"}}));
    // Exercise automatic process-pool parsing in a background dashboard job.
    for (let i = 0; i < 128; i++) {
      fs.writeFileSync(path.join(workspace, "examples", "fixture" + i + ".py"), "pass");
    }
    await page.fill("form input", workspace);
    await click("form button");
    await click("[data-refresh]");
    await page.waitForSelector(".canvas");
    await route("packages");
    await click('[data-package="npm:@shop/sdk"]');
    await page.getByText("^2.1.0", {exact:true}).first().waitFor();
    await route("freshness");
    await page.getByText("3 repositories", {exact:true}).waitFor();
    await route("repos");
    await page.locator('[data-repo="api"]:enabled').waitFor();
    assert.deepEqual(await page.locator(".checkouts b").allTextContents(), repos);
    fs.writeFileSync(path.join(workspace, "api", "extra.py"), "pass");
    fs.writeFileSync(path.join(workspace, "batch", "extra.py"), "pass");
    await click('[data-repo="api"]');
    await page.locator(".checkouts").getByText(/2 files/).waitFor();
    assert.equal(await page.locator(".checkouts").getByText(/1 file/).count(), 2);
    await click("[data-refresh]:not([data-repo])");
    await page.locator(".checkouts").getByText(/2 files/).nth(1).waitFor();
    await page.locator(".worktrees").getByText(/feature\/orders/).waitFor();
    await click('[data-tree="api-feature"]');
    await page.locator('[data-repo="api-feature"]:enabled').waitFor();
    assert.equal(await page.locator('[data-tree="api"]').count(), 1);
    assert.deepEqual(await page.locator(".checkouts b").allTextContents(), repos);
    await page.setViewportSize({ width: 390, height: 840 });
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    page.on("dialog", (d) => d.accept());
    await click("[data-remove]");
    await page.waitForSelector(".canvas");
    await page.setViewportSize({ width: 390, height: 840 });
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    assert.deepEqual(errors, []);
    console.log("Dashboard browser checks passed");
  } finally {
    if (browser) await browser.close();
    proc.kill();
    await exit;
    fs.rmSync(home, { recursive: true, force: true });
  }
}
check().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
