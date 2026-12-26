/* Run from a checkout with Chrome and the site's dev dependencies installed. */
const { chromium } = require("playwright-core");
const { spawn, execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const assert = require("node:assert/strict");
const { once } = require("node:events");
const { pathToFileURL } = require("node:url");
const root = path.dirname(__dirname);
const python = process.env.PYTHON || "python3";

async function captureChangeReview(browser, home, graph, output) {
  const html = path.join(home, "change-review.html");
  execFileSync(python, ["-m", "depvoyage.dashboard", "--db", graph, "Allow partial order cancellation",
    "--conditions", "paid", "--conditions", "before_dispatch", html], {cwd: root});
  const page = await browser.newPage({viewport: {width: 1350, height: 890}});
  try {
    await page.goto(pathToFileURL(html).href);
    await page.selectOption("#mode", "native");
    await page.getByRole("button", {name: "Inspect policy"}).first().waitFor();
    await page.screenshot({path: output});
    await page.setViewportSize({width: 390, height: 840});
    assert(await page.evaluate(() => document.body.scrollWidth <= window.innerWidth));
  } finally {
    await page.close();
  }
}

async function check() {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "depvoyage-web-"));
  const graph = path.join(home, "graph.sqlite");
  execFileSync(python, ["-c", `
import sys
from pathlib import Path
from tests.test_governance import fixture
graph, state, plan = fixture(Path(sys.argv[1]).parent)
`, graph], {cwd:root});
  const proc = spawn(
    python,
    ["-m", "depvoyage", "web", "--home", home, "--graph", graph, "--review-state", path.join(home,"governance.sqlite"), "--port", "0", "--no-browser"],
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
    if (process.env.CHANGE_PREVIEW) await captureChangeReview(browser, home, graph, process.env.CHANGE_PREVIEW);
    const page = await browser.newPage({
      viewport: { width: 1350, height: 890 },
    });
    page.setDefaultTimeout(7000);
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    const click = (s) => page.locator(s).first().click();
    const route = async (id) => {
      if (await page.locator("#sections").isVisible()) await page.selectOption("#sections", id);
      else await click("nav [data-page=" + id + "]");
      await page.waitForSelector("h1");
    };
    await page.goto(url);
    await page.waitForSelector(".canvas");
    assert.equal(new URL(page.url()).hash, "");
    await page.selectOption("#project", "demo");
    await click("#guide");
    await page.getByText("Suggested questions").waitFor();
    async function captureDashboard(output, height) {
      if (!output) return;
      const viewport = page.viewportSize();
      await page.setViewportSize({...viewport, height});
      await page.screenshot({path:output});
      await page.setViewportSize(viewport);
    }
    await captureDashboard(process.env.PREVIEW, 1180);
    await page.selectOption(".map-choice select","orders");
    await click("[data-map=orders]");
    assert.equal(await page.inputValue("#filter [name=service]"),"orders");
    await route("home");
    await page.keyboard.press("Control+k");
    await page.fill("#finder input","cancelOrder");
    await click("#finder button");
    await click('#found [data-file="orders/api.py"]');
    await page.locator(".file-review").getByText("orders/CODEOWNERS:1").waitFor();
    await page.fill("#jump-line input","3");
    await click("#jump-line button");
    await page.locator(".file-review mark").getByText(/broker.publish/).waitFor();
    await click("#close");
    await click("[data-filter]");
    await page.waitForSelector("#filter");
    await route("home");
    await click("[data-node]");
    await click("#close");
    await route("health");
    await click('.tile[data-status="tests"]');
    await page.locator('.file-row[data-file="orders/tests/test_cancel.py"] .test-file').waitFor();
    assert.equal(await page.locator(".file-row").count(), 1);
    await click(".file-row");
    await page.locator(".file-review .test-details").getByText("Test file").waitFor();
    await click("#close");
    await route("health");
    await page.getByText("Review queue").first().waitFor();
    await click('[data-section="debt"]');
    await page.getByText(/Check functions/).waitFor();
    await route("symbols");
    await page.selectOption("#filter [name=tests]","exclude");
    await page.fill("#filter input","cancelOrder");
    await click("#filter button");
    await page.waitForSelector('[data-node="python:orders/api.py.cancel_order"]');
    await click('[data-node-impact="python:orders/api.py.cancel_order"]');
    await page.locator("dialog h2").getByText(/Impact/).waitFor();
    await click("#close");
    await click('[data-pick="orders/api.py"]');
    await click('[data-node="python:orders/api.py.cancel_order"]');
    await page.getByText("Callers & incoming links").waitFor();
    await click('dialog [data-file="orders/tests/test_cancel.py"]');
    await page.locator(".file-review h2").getByText("orders/tests/test_cancel.py").waitFor();
    await click("dialog [data-back]");
    await page.getByText("Callers & incoming links").waitFor();
    await click("#close");
    await route("architecture");
    await page.waitForSelector(".lanes");
    await captureDashboard(process.env.MAP_PREVIEW, 1080);
    await click('.lanes [data-unit="shipping/"]');
    await page.locator(".focus-unit strong").getByText("shipping").waitFor();
    await click(".focus-unit [data-folder]");
    await page.waitForSelector('.file-row[data-file="shipping/listener.py"]');
    await route("architecture");
    await page.setViewportSize({width:390, height:840});
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    await page.setViewportSize({width:1350, height:890});
    await click('[data-section="guide"]');
    await page.waitForSelector("[data-copy]");
    assert.match(await page.locator("[data-copy]").first().getAttribute("data-copy"), /order.cancelled/);
    await route("tools");
    await page.waitForSelector("[data-copy]");
    assert.match(await page.locator("[data-copy]").first().getAttribute("data-copy"), /--compact/);
    assert.match(await page.locator("#view").textContent(), /Compact mode offers 12 common tools/);
    assert.match(await page.locator("#view details").filter({hasText:"Compact tools"}).textContent(), /locate_code/);
    await route("files");
    assert.equal(await page.inputValue("#files [name=folder]"), "shipping/");
    await click('#view [data-page="files"]');
    await page.fill('#files [name=query]', "api.py");
    await click("#files button");
    await page.waitForSelector('.file-row[data-file="orders/api.py"]');
    assert.equal(await page.locator(".file-row").count(), 1);
    await click(".file-row");
    await page.locator(".file-review pre").first().getByText(/cancel_order/).waitFor();
    await page.locator(".file-review").getByText("2 other services").waitFor();
    await page.locator(".file-review").getByText("2 teams").waitFor();
    await page.locator('.file-review [data-file="orders/tests/test_cancel.py"]').first().waitFor();
    await page.getByText(/Suggested tests · 1/).waitFor();
    await captureDashboard(process.env.FILE_PREVIEW, 1060);
    assert.match(await page.locator(".file-review [data-copy*='impact_summary --path']").first().getAttribute("data-copy"), /impact_summary --path=orders\/api.py/);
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
    await click("#view [data-folder]");
    await page.waitForSelector('.file-row[data-file="shipping/listener.py"]');
    await click('[data-pick="shipping/listener.py"]');
    await click("[data-basket]");
    assert.equal(await page.inputValue("#review-paths"),"orders/api.py\nshipping/listener.py");
    await click("[data-clear-basket]");
    await route("review");
    await click(".review-file-picker summary");
    await page.getByLabel("File name or path").fill("listener.py");
    await click("#review-file-search button");
    await click('[data-add-path="shipping/listener.py"]');
    assert.equal(await page.getByLabel("Changed files", {exact:true}).inputValue(), "orders/api.py\nshipping/listener.py");
    await click('[data-add-path="shipping/listener.py"]');
    await page.locator("#review-file-status").getByText(/already in Changed files/).waitFor();
    await click(".review-file-picker summary");
    const paths = page.getByLabel("Changed files", {exact:true});
    const buildDraft = () => page.getByRole("button", {name:"Build review draft", exact:true}).click();
    await paths.fill("missing.py");
    await buildDraft();
    await page.locator("#draft-error").getByText(/No files matched this index/).waitFor();
    assert.equal(await page.locator("#saveReview").count(), 0);
    await paths.fill("orders/api.py");
    await buildDraft();
    const summary = page.getByRole("heading", {name:"Change review summary", exact:true});
    await summary.waitFor();
    assert.equal(await summary.evaluate(h => h === document.activeElement), true);
    await page.locator(".review-findings").getByText(/^shop\/shipping · CODEOWNERS/).waitFor();
    await page.locator(".review-findings").getByText("Subscribes to order.cancelled", {exact:true}).first().waitFor();
    assert.match(await page.locator(".review-guidance").innerText(), /working tree unchecked/);
    assert.match(await page.locator(".review-counts").innerText(), /Local citations/);
    if (process.env.REVIEW_SHOTS) await page.screenshot({path:"/tmp/depvoyage-team-review-desktop.png"});
    await click("#openReviewDraft");
    assert.equal(await page.locator("#markdown").evaluate(field => field === document.activeElement), true);
    assert.match(await page.inputValue("#markdown"), /warehouse\/release.py/);
    await click(".draft-choices summary");
    await page.locator(".draft-choices label").filter({hasText:"warehouse/release.py"}).first().click();
    await click("#applyDraft");
    assert.doesNotMatch(await page.inputValue("#markdown"), /warehouse\/release.py/);
    assert.match(await page.inputValue("#markdown"), /test_cancel/);
    assert.match(await page.innerText("#draft-omitted"), /1 item omitted/);
    await click("#undoDraft");
    assert.match(await page.inputValue("#markdown"), /warehouse\/release.py/);
    assert.ok(await page.isDisabled("#undoDraft"));
    assert.equal(await page.locator("[data-cite]:not(:checked)").count(), 0);
    await page.selectOption("#team-markdown [name=preset]","HTTP API");
    await click("#append-check");
    assert.match(await page.inputValue("#markdown"),/response compatibility/);
    for (const text of ["Earlier <img src=x>","Middle save"]) {
      await page.fill("#markdown",text);
      await click("#keep-draft");
    }
    await page.fill("#markdown", "A reviewed draft");
    await click("#keep-draft");
    await page.locator("#save-state").getByText("Saved in this browser.").waitFor();
    await click("#history > summary");
    await page.selectOption("[name=from-review]","2");
    await click("#diff-history");
    assert.match(await page.textContent("#history-diff"),/Earlier <img src=x>/);
    assert.match(await page.textContent("#history-diff"),/Citations/);
    assert.equal(await page.locator("#history-diff img").count(),0);
    await page.selectOption("[name=from-review]","0");
    await click("#diff-history");
    assert.match(await page.textContent("#history-diff"),/two different/);
    await click("#history > summary");
    const download = async (button) => {
      const [file] = await Promise.all([page.waitForEvent("download"), click(button)]);
      return fs.readFileSync(await file.path());
    };
    assert.equal((await download("#saveReview")).toString(), "A reviewed draft");
    await click("#openReviewDraft");
    await page.fill("#markdown", "Keep these unsaved edits");
    await paths.fill("missing.py");
    await page.locator("#previousReview").getByText(/File selection changed/).waitFor();
    await buildDraft();
    await page.locator("#draft-error").getByText(/No files matched this index/).waitFor();
    assert.equal(await paths.getAttribute("aria-invalid"), "true");
    assert.equal(await page.inputValue("#markdown"), "Keep these unsaved edits");
    await paths.fill("orders/api.py\nmissing.py");
    const failBuild = route => route.fulfill({status:503, json:{error:"Index temporarily unavailable"}});
    await page.route("**/api", failBuild, {times:1});
    await buildDraft();
    await page.locator("#draft-error").getByText("Index temporarily unavailable").waitFor();
    assert.equal(await page.inputValue("#markdown"), "Keep these unsaved edits");
    page.once("dialog", dialog => dialog.dismiss());
    await buildDraft();
    await page.locator("#draft-status").getByText("Kept the current draft.").waitFor();
    assert.equal(await page.inputValue("#markdown"), "Keep these unsaved edits");
    page.once("dialog", dialog => dialog.dismiss());
    await page.selectOption("#project", "shared");
    assert.equal(await page.inputValue("#project"), "demo");
    assert.equal(await page.inputValue("#markdown"), "Keep these unsaved edits");
    page.once("dialog", dialog => dialog.accept());
    await buildDraft();
    await page.locator(".review-coverage").getByText("missing.py", {exact:true}).waitFor();
    await page.setViewportSize({width:390, height:840});
    assert(await page.evaluate(() => document.body.scrollWidth <= document.body.clientWidth + 1));
    if (process.env.REVIEW_SHOTS) {
      await summary.scrollIntoViewIfNeeded();
      await page.screenshot({path:"/tmp/depvoyage-team-review-mobile.png"});
    }
    await click("#fixReviewPaths");
    assert.equal(await paths.evaluate(field => field === document.activeElement), true);
    await page.setViewportSize({width:1350, height:890});
    await page.selectOption("#project", "shared");
    await page.getByRole("heading", {name:"Organization", exact:true}).waitFor();
    await page.getByText("Release readiness · Policy 1").waitFor();
    assert.equal(await page.locator("progress").getAttribute("max"), "4");
    await page.getByRole("button", {name: "Enterprise review", exact: true}).first().click();
    await page.fill("#draft [name=paths]", "orders/api.py");
    await page.getByText("Active release · Policy 1").waitFor();
    await page.getByText("HOLD",{exact:true}).waitFor();
    await click("#onlyPending");
    assert.equal(await page.locator("[data-pending]:visible").count(),4);
    const policy = {environment:"prod", max_sync_age_seconds:3600, repositories:{orders:"1".repeat(40)}};
    await page.setInputFiles("#planFile", {name:"plan.json", mimeType:"application/json",
      buffer:Buffer.from(JSON.stringify(policy))});
    await click("#draft button");
    await page.waitForSelector(".migration");
    assert.equal(await page.locator(".migration").count(), 2);
    await click("#issuesOnly");
    assert.equal(await page.locator("[data-issue]:visible").count(), 3);
    await click("[data-issue]:visible summary");
    const first = page.locator(".migration").first();
    await first.locator("select").selectOption("Verified");
    await first.locator("input").fill("CI run 15");
    assert.match(await page.innerText("#progress"), /1 of 2/);
    const editor = page.locator("#markdown");
    await editor.fill("Handwritten notes");
    await page.fill("#draft [name=manifest]", "{}");
    await click("#draft button");
    await page.locator("#error").filter({hasText:/./}).waitFor();
    assert.equal(await editor.inputValue(), "Handwritten notes");
    assert.equal(await first.locator("input").inputValue(), "CI run 15");
    await page.fill("#draft [name=manifest]", JSON.stringify(policy));
    page.once("dialog", dialog => dialog.dismiss());
    await click("#draft button");
    await page.getByRole("button",{name:"Check coverage",exact:true}).waitFor();
    assert.equal(await editor.inputValue(),"Handwritten notes");
    assert.equal(await first.locator("input").inputValue(),"CI run 15");
    page.once("dialog", dialog => dialog.dismiss());
    await click("nav [data-page=home]");
    assert.equal(await first.locator("input").inputValue(),"CI run 15");
    const notes = await download("#saveNotes");
    await download("#saveReview");
    const previousEditor = await editor.elementHandle();
    await click("#draft button");
    await previousEditor.waitForElementState("hidden");
    await page.waitForSelector("#loadNotes");
    const restore = buffer => page.setInputFiles("#loadNotes", {name:"notes.json", mimeType:"application/json", buffer});
    await restore(notes);
    await page.getByText(/Notes restored/).waitFor();
    assert.equal(await first.locator("input").inputValue(), "CI run 15");
    await restore(Buffer.from(JSON.stringify({...JSON.parse(notes), snapshot:"other"})));
    await page.getByText(/Cannot restore/).waitFor();
    await page.setViewportSize({width:390,height:840});
    assert(await page.evaluate(() => document.body.scrollWidth <= document.body.clientWidth + 1));
    if (process.env.REVIEW_SHOTS) await page.screenshot({path:"/tmp/depvoyage-enterprise.png",fullPage:true});
    await page.setViewportSize({width:1350,height:890});
    await route("api");
    await page.getByLabel("Repository", {exact:true}).selectOption("@warehouse");
    await page.locator(".catalog-status").getByText("No matches", {exact:true}).waitFor();
    await click('[data-catalog-section="topics"]');
    await page.locator(".catalog-count").getByText("1 source", {exact:true}).waitFor();
    await route("impact");
    await page.getByRole("button", {name:"Check changed files"}).click();
    await page.getByLabel("Changed file paths").fill("orders/api.py");
    await page.getByRole("button", {name:"Analyze files"}).click();
    await page.locator("#results").getByText("1 indexed file checked", {exact:true}).waitFor();
    assert.equal(await page.getByRole("button", {name:/Compare committed changes/}).count(), 0);
    await page.selectOption("#project", "demo");
    await page.waitForSelector("#guide");
    await route("impact");
    const proposalMode = page.getByRole("button", {name:"Describe a change"});
    const filesMode = page.getByRole("button", {name:"Check changed files"});
    const proposalForm = page.locator("#impact-proposal");
    const fileForm = page.locator("#impact-files");
    const requirement = page.getByLabel("Business requirement");
    const impactPaths = page.getByLabel("Changed file paths");
    const results = page.locator("#results");
    assert.equal(await proposalMode.getAttribute("aria-pressed"), "true");
    assert.equal(await fileForm.isVisible(), false);
    if (process.env.IMPACT_PREVIEW) await page.screenshot({path: process.env.IMPACT_PREVIEW + "-entry.png", fullPage: true});
    await proposalForm.getByRole("button", {name:"Analyze proposal"}).click();
    await results.getByRole("heading", {name:"Proposal impact"}).waitFor();
    assert.equal(await results.locator("h2").evaluate(el => el === document.activeElement), true);
    await results.getByText("Blocked", {exact:true}).last().waitFor();
    await results.getByText("Needs confirmation", {exact:true}).waitFor();
    assert.equal(await fileForm.isVisible(), false);
    await results.getByText("Blocking policy · partners/rules.depvoyage.jsonl:2", {exact:true}).click();
    await results.locator(".impact-policy pre").getByText(/Fictional warehouse policy 42/).waitFor();
    if (process.env.IMPACT_PREVIEW) await page.screenshot({path: process.env.IMPACT_PREVIEW + "-proposal.png", fullPage: true});

    await results.getByRole("button", {name:"Edit proposal"}).click();
    assert.equal(await requirement.evaluate(el => el === document.activeElement), true);

    const removal = proposalForm.getByLabel("Proposed removal (optional)");
    await removal.fill("topic:order.cancelled");
    await proposalForm.getByRole("button", {name:"Analyze proposal"}).click();
    await results.locator(".removal-impact").getByText(/2 other services/).waitFor();
    await click('.removal-impact [data-file="shipping/listener.py"]');
    await page.locator(".file-review mark").first().waitFor();
    await click("#close");
    await removal.fill("topic:missing");
    await proposalForm.getByRole("button", {name:"Analyze proposal"}).click();
    await results.locator(".removal-impact").getByText(/no visible declaration/).waitFor();
    await removal.fill("");

    // A late proposal response must be ignored after switching to the file workflow.
    let releaseProposal;
    const holdProposal = new Promise(resolve => { releaseProposal = resolve; });
    const delay = async route => {
      if (route.request().postDataJSON().action === "plan_business_change") await holdProposal;
      await route.continue();
    };
    await page.route("**/api", delay);
    await requirement.fill("Unmapped proposal");
    assert.equal(await results.locator("h2").count(), 0);
    await proposalForm.getByRole("button", {name:"Analyze proposal"}).click();
    await page.getByRole("status").getByText("Analyzing impact…").waitFor();
    await filesMode.click();
    assert.equal(await filesMode.getAttribute("aria-pressed"), "true");
    assert.equal(await proposalForm.isVisible(), false);
    await impactPaths.fill("orders/api.py\norders/api.py\nmissing.py");
    await fileForm.getByRole("button", {name:"Analyze files"}).click();
    await results.getByText("Incomplete analysis", {exact:true}).waitFor();
    const late = page.waitForResponse(res => res.request().postDataJSON()?.action === "plan_business_change");
    releaseProposal();
    await (await late).finished();
    await page.unroute("**/api", delay);
    await results.getByText("missing.py", {exact:true}).waitFor();
    await results.getByText("1 indexed file checked", {exact:true}).waitFor();
    await results.getByText("2 other services · 2 downstream teams", {exact:true}).waitFor();
    await results.getByText("Suggested tests · 1", {exact:true}).waitFor();
    await results.getByRole("button", {name:"Edit changed files"}).click();
    assert.equal(await impactPaths.evaluate(el => el === document.activeElement), true);
    await impactPaths.fill("missing.py");
    await fileForm.getByRole("button", {name:"Analyze files"}).click();
    await results.getByText("No files matched", {exact:true}).waitFor();
    assert.equal(await results.getByRole("heading", {name:"Downstream impact"}).count(), 0);
    await impactPaths.fill(Array.from({length:101}, (_, i) => `missing-${i}.py`).join("\n"));
    await fileForm.getByRole("button", {name:"Analyze files"}).click();
    await page.locator("#impact-error").getByText(/Enter 1 to 100/).waitFor();
    await impactPaths.fill("orders/api.py");
    await proposalMode.click();
    assert.equal(await requirement.inputValue(), "Unmapped proposal");
    await proposalForm.getByRole("button", {name:"Analyze proposal"}).click();
    await results.getByText("No matching capability", {exact:true}).waitFor();
    await filesMode.click();
    assert.equal(await impactPaths.inputValue(), "orders/api.py");
    await page.setViewportSize({width:390,height:840});
    await fileForm.getByRole("button", {name:"Analyze files"}).click();
    await results.getByRole("heading", {name:"Downstream impact"}).waitFor();
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth), "file impact fits on mobile");
    if (process.env.IMPACT_PREVIEW) await page.screenshot({path: process.env.IMPACT_PREVIEW + "-files-mobile.png", fullPage: true});
    await page.setViewportSize({width:1350,height:890});
    await route("api");
    await page.locator("#catalog-title").getByText("Exposed APIs").waitFor();
    await click('.catalog-operation[data-method="POST"] summary');
    await click('.catalog-operation[open] [data-file="orders/api.py"]');
    await page.locator(".file-review mark").getByText(/@app.post/).waitFor();
    await click("#close");
    await click('[data-catalog-section="outbound"]');
    await page.locator(".catalog-operation summary").getByText("https://wms.example/release").waitFor();
    assert.equal(await page.locator('.catalog-operation summary').getByText("/v1/orders/cancel", {exact:true}).count(), 0);
    await page.locator('#catalog-filter [name=method]').selectOption("GET");
    await page.locator(".catalog-status").getByText("No matches", {exact:true}).waitFor();
    await click("[data-catalog-reset]");
    await click('[data-catalog-section="topics"]');
    const topic = page.locator(".catalog-operation").filter({hasText: "order.cancelled"});
    await topic.locator("summary").click();
    assert.deepEqual(await topic.locator(".catalog-evidence-role").allTextContents(), ["Publisher", "Consumer", "Consumer"]);
    await topic.locator('[data-file="warehouse/release.py"]').click();
    await page.locator(".file-review mark").getByText(/@broker.subscriber/).waitFor();
    await click("#close");
    if (process.env.API_PREVIEW) await page.screenshot({path: process.env.API_PREVIEW});
    await page.setViewportSize({width:390,height:840});
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    if (process.env.API_MOBILE_PREVIEW) await page.screenshot({path: process.env.API_MOBILE_PREVIEW});
    await page.locator('#catalog-filter [name=scope]').selectOption("@shipping");
    await page.locator(".catalog-count").getByText("1 source", {exact:true}).waitFor();
    await topic.locator("summary").click();
    assert.deepEqual(await topic.locator(".catalog-evidence [data-file]").allTextContents(), ["shipping/listener.py:1"]);
    await click("[data-catalog-reset]");
    await page.locator('#catalog-filter [name=role]').selectOption("Observed consumer");
    const observedTopic=page.locator(".catalog-operation").filter({hasText:"commerce/shipment.dispatched"});
    await observedTopic.locator("summary").click();
    assert.deepEqual(await observedTopic.locator(".catalog-evidence-role").allTextContents(), ["Observed consumer"]);
    await observedTopic.locator('[data-file="partners/rules.depvoyage.jsonl"]').click();
    await page.locator(".file-review mark").filter({hasText:/observed_consume/}).waitFor();
    assert.doesNotMatch(await page.locator(".file-review mark").innerText(), /observed_publish/);
    await click("#close");
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    await page.setViewportSize({width:1350,height:890});
    await route("traces");
    await page.getByText(/Investigate a recorded request using imported telemetry/).waitFor();
    const trace = page.getByRole("button", {name: /Inspect trace/});
    await trace.press("Enter");
    const diagnosis = page.getByRole("heading", {name: "Trace investigation"});
    await diagnosis.waitFor();
    assert(await diagnosis.evaluate(el => document.activeElement === el));
    assert.equal(await trace.getAttribute("aria-pressed"), "true");
    await page.getByRole("heading", {name: "Likely failure"}).waitFor();
    await page.getByText("warehouse · timeout", {exact: true}).waitFor();
    assert.match(await page.locator(".trace-finding").innerText(), /What to check next\s+Compare caller deadlines/);
    await page.getByText("Caller unverified", {exact: true}).waitFor();
    await page.getByText("POST https://wms.example/release", {exact: true}).waitFor();
    const events = page.locator(".trace-events li");
    assert.match(await events.nth(1).innerText(), /HTTP 504/);
    assert.match(await events.nth(2).innerText(), /Log.*timeout/s);
    assert.match(await events.nth(3).innerText(), /Kubernetes warning.*Nearby context.*BackOff/s);
    const times = await events.locator("time").evaluateAll(items => items.map(item => item.dateTime));
    assert.deepEqual(times, [...times].sort());
    if (process.env.INCIDENT_PREVIEW) {
      await captureDashboard(process.env.INCIDENT_PREVIEW + "-desktop.png", await page.evaluate(() => document.body.scrollHeight));
    }
    await page.setViewportSize({width: 390, height: 840});
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    const uncertainCaller = page.getByText("Caller unverified", {exact: true});
    await uncertainCaller.scrollIntoViewIfNeeded();
    assert(await uncertainCaller.evaluate(el => {
      const rect = el.getBoundingClientRect();
      return rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight;
    }));
    if (process.env.INCIDENT_PREVIEW) {
      await page.screenshot({path: process.env.INCIDENT_PREVIEW + "-caller-mobile.png"});
      await captureDashboard(process.env.INCIDENT_PREVIEW + "-mobile.png", await page.evaluate(() => document.body.scrollHeight));
    }
    await page.setViewportSize({width: 1350, height: 890});
    await click('#results [data-file="warehouse/release.py"]');
    await page.locator(".file-review mark").getByText(/requests.post/).waitFor();
    await click("#close");
    await route("links");
    await click('#view [data-page="links"]');
    await click('[data-node="topic:order.cancelled"]');
    await click('[data-endpoint="node"]');
    await page.fill("#filter input", "wms.example");
    await click("#filter button");
    await click('[data-node="url:https://wms.example/release"]');
    await click('[data-endpoint="end"]');
    assert.equal(await page.inputValue("[name=node]"), "topic:order.cancelled");
    assert.equal(await page.inputValue("[name=end]"), "url:https://wms.example/release");
    await click("#path button");
    await page.waitForSelector("#pathResult details");
    await page.selectOption("#path select", "backward");
    assert.equal(await page.locator("#pathResult details").count(), 0);
    await route("tools");
    await page.waitForSelector("#copy");
    await route("home");
    await page.locator("header").getByRole("button", {name: /^Code search/}).waitFor();
    await page.keyboard.press("Control+Shift+F");
    const query = page.locator("#search textarea");
    await query.waitFor();
    assert(await query.evaluate(el => document.activeElement === el));
    await query.fill("CANCEL_ORDER");
    await page.locator("#search [name=whole_words]").check();
    await page.fill("#search [name=folder]", "orders");
    await page.fill("#search [name=masks]", "*.py,!test_*.py");
    await query.press("Enter");
    await page.locator("#results mark").getByText("cancel_order", {exact:true}).waitFor();
    assert.equal(await page.locator("#results .search-file").count(), 1);
    await page.locator("#search [name=match_case]").check();
    await click("#search button");
    await page.getByText("No matches in retained source for this scope.").waitFor();
    await page.locator("#search [name=match_case]").uncheck();
    await query.fill('async def cancel_order(order_id):');
    await query.press("Shift+Enter");
    await query.press("Space");
    assert.match(await query.inputValue(), /:\n $/);
    await query.fill('async def cancel_order(order_id):\n    await');
    await click("#search button");
    await page.locator("#results mark").getByText("await", {exact:true}).waitFor();
    await click("#results [data-file]");
    await page.locator(".file-review mark").getByText(/cancel_order/).waitFor();
    await click("#close");
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await click('#results button[data-copy="orders/api.py:2"]');
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), "orders/api.py:2");
    await page.setViewportSize({width:390, height:840});
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    if (process.env.SEARCH_PREVIEW) await page.screenshot({path:process.env.SEARCH_PREVIEW + "-mobile.png", fullPage:true});
    await page.setViewportSize({width:1350, height:890});
    if (process.env.SEARCH_PREVIEW) await page.screenshot({path:process.env.SEARCH_PREVIEW + "-desktop.png"});
    const hasRe2 = execFileSync(python, ["-c", "import importlib.util; print(bool(importlib.util.find_spec('re2')))"], {cwd:root}).toString().trim() === "True";
    if (hasRe2) {
      await page.selectOption("#search [name=mode]", "regex");
      assert(await page.locator("#search [name=whole_words]").isDisabled());
      await query.fill("^async def cancel_.*");
      await click("#search button");
      await page.locator("#results mark").getByText(/async def cancel_order/).waitFor();
      await query.fill("[");
      await click("#search button");
      await page.locator("#error").getByText(/Invalid or unsupported RE2/).waitFor();
    } else {
      assert(await page.locator('#search option[value="regex"]').isDisabled());
      await page.locator("#search").getByText(/Install the regex extra/).waitFor();
    }
    await page.selectOption("#search [name=mode]", "keywords");
    assert(await page.locator("#search fieldset").isVisible());
    await page.selectOption("#search [name=language]", "Python");
    await page.check("#remember-search");
    await query.fill("release");
    await click("#search button");
    await page.locator("#results").getByRole("heading", {name:"Ranked results"}).waitFor();
    const recent = page.locator("#search [name=recent]");
    await recent.selectOption(await recent.locator("option").filter({hasText:"CANCEL_ORDER"}).last().getAttribute("value"));
    await page.locator("#results mark").getByText("cancel_order", {exact:true}).waitFor();
    await page.reload();
    await page.waitForSelector(".canvas");
    await route("search");
    await page.locator("#search [name=recent]").waitFor();
    assert(await page.isChecked("#remember-search"));
    await page.uncheck("#remember-search");
    assert.equal(await page.locator("#search [name=recent]").isVisible(),false);
    await route("repos");
    const workspace = path.join(home, "depvoyage_testing");
    const repos = ["api", "batch", "consumer"];
    const gitRepo = (repo, ...args) => execFileSync("git", ["-C", path.join(workspace, repo),
      "-c", "user.name=Example", "-c", "user.email=example@example.org", "-c", "commit.gpgsign=false", ...args]);
    for (const repo of repos) {
      fs.mkdirSync(path.join(workspace, repo), { recursive: true });
      fs.writeFileSync(path.join(workspace, repo, "main.py"), "pass");
      gitRepo(repo, "init", "-q");
      gitRepo(repo, "add", "main.py");
      gitRepo(repo, "commit", "-qm", "Initial checkout");
    }
    const git = (...args) => gitRepo("api", ...args);
    git("worktree", "add", "-qb", "feature/orders", "../api-feature");
    fs.writeFileSync(path.join(workspace, "api", "main.py"), '@app.get("/order")\ndef order(): pass\n');
    git("commit", "-qam", "Add route");
    fs.cpSync(path.join(root, "example"), path.join(workspace, "examples"), { recursive: true });
    fs.writeFileSync(path.join(workspace, "examples", "package.json"),
      JSON.stringify({dependencies: {"@shop/sdk": "^2.1.0"}}));
    fs.writeFileSync(path.join(workspace, "examples", "orders", "package.json"),
      JSON.stringify({dependencies: {"@shop/sdk": "3.0.0"}}));
    // Exercise automatic process-pool parsing in a background dashboard job.
    for (let i = 0; i < 128; i++) {
      fs.writeFileSync(path.join(workspace, "examples", "fixture" + i + ".py"), "pass");
    }
    fs.writeFileSync(path.join(workspace, "examples", "long.py"),
      Array.from({length:30}, (_, i) => "def helper_" + i + "(): pass").join("\n"));
    const observed = {kind: "span", environment: "staging", service: "api", at: 1790000000100000000,
      trace: "b".repeat(32), span: "1".repeat(16), error: false};
    const incomplete = {...observed, trace: "c".repeat(32), parent: "2".repeat(16), error: true};
    fs.writeFileSync(path.join(workspace, "examples", "requests.incident.jsonl"),
      [observed, incomplete].map(row => JSON.stringify(row)).join("\n") + "\n");
    page.once("dialog", async dialog=>{
      assert.match(dialog.message(), /supported files/);
      await dialog.accept();
    });
    await page.fill("form input", workspace);
    await click("form button");
    await click("[data-refresh]");
    await page.waitForSelector("[data-refresh]:enabled");
    await page.waitForSelector(".canvas");
    await route("traces");
    await page.getByRole("button", {name: new RegExp(observed.trace)}).click();
    await page.getByRole("heading", {name: "No failure recorded"}).waitFor();
    await page.getByRole("button", {name: new RegExp(incomplete.trace)}).click();
    await page.getByRole("heading", {name: "Diagnosis inconclusive"}).waitFor();
    await page.getByText("Some parent operations are missing from the trace.").waitFor();
    await route("search");
    await page.fill("#search textarea", "def helper_");
    await page.fill("#search [name=masks]", "long.py");
    await click("#search button");
    await page.getByText("25 matching lines in 1 file on this page").waitFor();
    await click('[data-search-page="next"]');
    await page.getByText("5 matching lines in 1 file on this page").waitFor();
    await page.locator('#results [data-file][data-line="26"]').waitFor();
    await click('[data-search-page="previous"]');
    await page.locator('#results [data-file][data-line="1"]').waitFor();
    await route("files");
    await page.fill("#files [name=query]", "long.py");
    await click("#files button");
    await click('.file-row[data-file="examples/long.py"]');
    for (const scheme of ["vscode","cursor"]) {
      const link = page.locator(`.file-review a[href^="${scheme}://file"]`).first();
      assert.match(await link.getAttribute("href"),/examples\/long\.py:1$/);
    }
    await click(".source-pages [data-line='25']");
    await page.locator(".file-review mark").getByText(/25 +def helper_24/).waitFor();
    await click(".source-pages [data-line='1']");
    await page.locator(".file-review mark").getByText(/1 +def helper_0/).waitFor();
    await click("[data-symbols]");
    await click('[data-offset="25"]');
    await page.waitForSelector('[data-offset="0"]');
    assert.equal(await page.locator('#view [data-file="examples/long.py"]').count(), 5);
    assert.equal(await page.locator('#view [data-file]').count(), 5);
    await route("health");
    await click('[data-section="changes"]');
    await page.getByText(/2 commits/).waitFor();
    await route("compare");
    await page.locator('#branches option[value="feature/orders"]').waitFor({state:"attached"});
    await page.fill("#compare [name=base]", "feature/orders");
    await click("#compare button");
    await page.locator("#compare button:enabled").waitFor();
    assert.equal(await page.locator("#error").textContent(), "");
    assert.match(await page.locator("#results").innerText(), /1 changed indexed file/);
    await click("#results [data-pinned]");
    await page.locator("dialog").getByText(/Commit /).waitFor();
    await click("#close");
    await click("#swap");
    assert.equal(await page.inputValue("#compare [name=head]"), "feature/orders");
    assert.equal(await page.innerText("#results"), "");
    await route("packages");
    await page.fill("#filter input", "sdk");
    await click("#filter button");
    const sdk = page.locator('[data-package="npm:@shop/sdk"]');
    await sdk.waitFor();
    for (const sample of [
      {lockfileVersion:3,packages:{"node_modules/@shop/sdk":{version:"3.0.1"}}},
      {bomFormat:"CycloneDX",components:[{name:"@shop/sdk",version:"3.0.1"}]},
      {id:"example",affected:[{package:{name:"@shop/sdk",ecosystem:"npm"}}]},
    ]) {
      await page.setInputFiles("#compare-inventory",{name:"sample.json",mimeType:"application/json",
        buffer:Buffer.from(JSON.stringify(sample))});
      await page.locator('[data-dependency="@shop/sdk"]').waitFor();
    }
    await page.selectOption("#filter [name=status]","multiple");
    await click("#filter button");
    await sdk.waitFor();
    assert.deepEqual(await sdk.locator(".badge").allTextContents(), ["3.0.0", "^2.1.0"]);
    await page.setViewportSize({width: 390, height: 840});
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    await page.setViewportSize({width: 1350, height: 890});
    await click('[data-package="npm:@shop/sdk"]');
    await page.getByText("^2.1.0", {exact:true}).first().waitFor();
    await click('[data-file="examples/package.json"]');
    await page.locator(".file-review h2").getByText("examples/package.json").waitFor();
    await click("#close");
    await click("[data-list]");
    await sdk.waitFor();
    assert.equal(await page.inputValue("#filter input"), "sdk");
    await route("freshness");
    await page.getByText("3 repositories", {exact:true}).waitFor();
    await page.getByText("Snapshot only", {exact:true}).waitFor();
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
    page.once("dialog", dialog => dialog.accept());
    await click('[data-tree="api-feature"]');
    await page.locator('[data-repo="api-feature"]:enabled').waitFor();
    assert.equal(await page.locator('[data-tree="api"]').count(), 1);
    assert.deepEqual(await page.locator(".checkouts b").allTextContents(), repos);
    fs.mkdirSync(path.join(workspace, "api-feature", "tests"));
    fs.writeFileSync(path.join(workspace, "api-feature", "main.py"),
      '@app.get("/active-api")\ndef order(): pass\n');
    fs.writeFileSync(path.join(workspace, "api-feature", "tests", "test_probe.py"),
      '@app.get("/test-only")\ndef probe(): pass\n');
    await click('[data-repo="api-feature"]');
    await page.locator('[data-repo="api-feature"]:enabled').waitFor();
    const active = path.join(workspace, "api-feature");
    execFileSync("git", ["-C", active, "add", "main.py"]);
    fs.appendFileSync(path.join(active, "main.py"), "# unstaged\n");
    fs.writeFileSync(path.join(active, "new file.py"), "pass\n");
    await route("files");
    await click('#view [data-page="files"]');
    await page.selectOption("#files [name=status]","changed");
    await click("#files button");
    await page.locator('.file-row[data-file="api-feature/main.py"]').waitFor();
    assert.equal(await page.locator('.file-row[data-file="api-feature/new file.py"]').count(),0);
    await route("review");
    await page.getByRole("heading", {name:"Local Changes", exact:true}).waitFor();
    const file = page.getByRole("checkbox", {name:/api-feature\/main.py.*Staged.*Unstaged/s});
    const untracked = page.getByRole("checkbox", {name:/api-feature\/new file.py.*Untracked.*Outside the current index/s});
    await file.check();
    await page.selectOption("#review-mode","compare");
    await buildDraft();
    await page.locator("#team-review-output").getByText("Before",{exact:true}).waitFor();
    await page.selectOption("#review-mode","");
    assert.equal(await page.locator('#review-git-files input[value^="api/"]').count(), 0);
    assert.equal(await page.locator("#review-paths").isVisible(), false);
    await untracked.check();
    await page.locator("#review-selection").getByText("2 files selected").waitFor();
    await click("#reloadChanges");
    await page.locator("#reloadChanges:enabled").waitFor();
    assert.equal(await file.isChecked(), true);
    assert.equal(await untracked.isChecked(), true);
    await page.setViewportSize({width:390, height:840});
    assert(await page.evaluate(() => document.body.scrollWidth <= document.body.clientWidth + 1));
    assert.ok((await file.boundingBox()).width < 24);
    if (process.env.REVIEW_SHOTS) await page.screenshot({path:"/tmp/depvoyage-local-changes-mobile.png"});
    await page.setViewportSize({width:1350, height:890});
    if (process.env.REVIEW_SHOTS) await page.screenshot({path:"/tmp/depvoyage-local-changes-desktop.png"});
    await buildDraft();
    await page.locator(".review-coverage").getByText("api-feature/new file.py", {exact:true}).waitFor();
    await click("#fixReviewPaths");
    assert.equal(await untracked.evaluate(box => box === document.activeElement), true);
    await untracked.uncheck();
    await page.locator("#previousReview").getByText(/File selection changed/).waitFor();
    await buildDraft();
    await page.locator(".review-coverage").getByText("modified", {exact:true}).waitFor();
    assert.match(await page.inputValue("#markdown"), /WARNING · modified/);
    assert.match(await page.innerText(".review-guidance"), /depvoyage review --explain/);
    await page.check("#snapshot-details");
    await click("#refresh-review");
    await page.locator("#refresh-review").waitFor({state:"detached"});
    assert.match(await page.inputValue("#markdown"), /feature\/orders/);
    assert.doesNotMatch(await page.inputValue("#markdown"), /WARNING · modified/);
    fs.writeFileSync(path.join(active, "main.py"), "def order(): pass\n");
    await buildDraft();
    await click("#refresh-review");
    await page.locator(".previous-contracts").getByText(/GET \/active-api/).waitFor();
    assert.match(await page.inputValue("#markdown"), /Previously indexed contracts/);
    assert.equal(await page.locator(".draft-choices label").filter({hasText:"GET /active-api"}).count(), 0);
    fs.writeFileSync(path.join(active, "main.py"), '@app.get("/active-api")\ndef order(): pass\n');
    await buildDraft();
    await click("#refresh-review");
    await page.locator(".previous-contracts").waitFor({state:"detached"});
    await route("api");
    await page.locator('#catalog-filter [name=scope]').selectOption({label: "api"});
    await page.locator(".catalog-operation summary").getByText("/active-api", {exact:true}).waitFor();
    assert.equal(await page.locator(".catalog-operation").count(), 1);
    assert.equal(await page.locator('#catalog-filter [name=scope]').inputValue(), "@api-feature");
    await page.getByLabel("Include test code").check();
    await page.locator(".catalog-operation summary").getByText("/test-only", {exact:true}).waitFor();
    await page.locator('.catalog-operation summary').filter({hasText:"/test-only"}).click();
    await page.locator(".catalog-operation[open] .badge").getByText("Test", {exact:true}).waitFor();
    await route("repos");
    await page.setViewportSize({ width: 390, height: 840 });
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    page.on("dialog", (d) => d.accept());
    await click("[data-remove]");
    await page.waitForSelector(".canvas");
    await page.setViewportSize({ width: 390, height: 840 });
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    // One Spring checkout. Name discovery works even in CI without optional grammars.
    await route("repos");
    const spring = path.join(home, "spring-shop");
    const java = path.join(spring, "src/test/java/shop");
    fs.mkdirSync(java, {recursive:true});
    execFileSync("git", ["-C", spring, "init", "-q"]);
    fs.writeFileSync(path.join(java, "OrderServiceIT.java"),
      "class OrderServiceIT {\n  @Test void placesOrder() {}\n}");
    fs.writeFileSync(path.join(java, "TestConfig.java"), "class TestConfig {}");
    await page.fill("#add input", spring);
    await click("#add button");
    await page.waitForSelector("[data-refresh]");
    await route("traces");
    await page.getByRole("heading", {name: "No request traces in this workspace"}).waitFor();
    await page.getByText(/add normalized .incident.jsonl telemetry/).waitFor();
    await route("health");
    await click('[data-status="test_support"]');
    await page.waitForSelector('.file-row[data-file$="TestConfig.java"]');
    assert.equal(await page.locator(".file-row").count(), 1);
    await page.selectOption("#files [name=status]", "tests");
    await click("#files button");
    await click('.file-row[data-file$="OrderServiceIT.java"]');
    await page.locator(".test-details .test-file").waitFor();
    if (execFileSync(process.env.PYTHON || "python3", ["-c",
      "import importlib.util as u; print(int(all(u.find_spec(m) for m in ('tree_sitter','tree_sitter_java'))))"
    ]).toString().trim() === "1") {
      await page.locator(".test-details").getByText("placesOrder() · line 2").click();
      await page.locator(".file-review pre").first().getByText(/2 +@Test void placesOrder/).waitFor();
    }
    assert(await page.evaluate(() => document.querySelector("dialog").scrollWidth <= document.querySelector("dialog").clientWidth));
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
