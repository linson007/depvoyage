/* Run from a checkout with Chrome and the site's dev dependencies installed. */
const { chromium } = require("playwright-core");
const { spawn } = require("node:child_process");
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
    await route("impact");
    await click("form button");
    await page.waitForSelector("#results .bad");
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
    await route("repos");
    await page.fill("form input", path.join(root, "example"));
    await click("form button");
    await click("[data-refresh]");
    await page.waitForSelector(".canvas");
    await route("repos");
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
