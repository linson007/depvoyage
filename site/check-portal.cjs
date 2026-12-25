/* Run with the identity extra. All requests stay inside the synthetic ASGI fixture. */
const {chromium} = require("playwright-core");
const {spawn} = require("node:child_process");
const {createInterface} = require("node:readline");
const {once} = require("node:events");
const assert = require("node:assert/strict");
const fs = require("node:fs");
async function check() {
  const proc = spawn(process.env.PYTHON || "python3", ["-m", "scripts.portal_demo"], {
    cwd:require("node:path").dirname(__dirname),stdio:["pipe","pipe","inherit"]
  });
  const exit = once(proc,"exit");
  const lines = createInterface({input:proc.stdout})[Symbol.asyncIterator]();
  const read = async () => JSON.parse((await lines.next()).value);
  let browser;
  try {
    const tokens = await read();
    browser = await chromium.launch({channel:"chrome",headless:true});
    const page = await browser.newPage({viewport:{width:1250,height:850}});
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    page.setDefaultTimeout(6000);
    await page.route("**/*",async route => {
      const r = route.request(), url = new URL(r.url());
      if (url.origin !== "https://graph.example") return route.abort();
      proc.stdin.write(JSON.stringify({headers:{...r.headers(),host:url.host},path:url.pathname,
        method:r.method(),body:r.postData() || ""})+"\n");
      const response=await read();
      await route.fulfill({...response,body:Buffer.from(response.body,"base64")});
    });
    await page.goto("https://graph.example/review");
    const login = async name => {
      await page.fill("#token",tokens[name]);
      await page.click("#login button");
      await page.waitForSelector("#screen h2");
      assert.equal(await page.inputValue("#token"),"");
    };
    await login("shipping");
    assert.equal(await page.locator("#screen h2").count(),1);
    await page.selectOption("#screen select","verified");
    await page.fill("#screen form input","Validated in build 7");
    await page.click("#screen form button");
    await page.getByText(/Migration history · verified/).waitFor();
    await page.click("#timeline");
    await page.getByText(/dispatch-v2/).waitFor();
    await page.fill("input[type=datetime-local]","2026-01-01T02:00");
    await page.getByText("No visible matches.").waitFor();
    await page.fill("input[type=datetime-local]","2026-01-01T01:30");
    await page.getByText(/dispatch-v2/).waitFor();
    await page.click("#logout");
    await login("lead");
    assert.equal(await page.locator("#screen h2").count(),4);
    assert.equal(await page.locator("#screen select").count(),0);
    await page.getByText(/Migration history · verified/).click();
    await page.getByText("Validated in build 7").waitFor();
    if (process.env.REVIEW_SHOTS) await page.screenshot({path:"/tmp/depvoyage-portal.png"});
    await page.click("#impact");
    await page.click("#screen form button");
    await page.locator("button").filter({hasText:"warehouse/release.py"}).first().click();
    await page.locator("dialog pre").getByText(/release/).waitFor();
    await page.click("#close");
    const download = async text => {
      const [d] = await Promise.all([page.waitForEvent("download"),page.getByText(text).click()]);
      return fs.readFileSync(await d.path(),"utf8");
    };
    assert.match(await download("Export scoped draft"),/warehouse\/release.py/);
    await page.click("#logout");
    await page.setViewportSize({width:360,height:800});
    await login("orders");
    assert.doesNotMatch(await page.innerText("body"),/shipping|warehouse/);
    const baseline=JSON.parse(await download("Download scoped baseline"));
    assert.deepEqual(Object.keys(baseline.repositories),["orders"]);
    assert(await page.evaluate(()=>document.body.scrollWidth<=document.body.clientWidth+1));
    if (process.env.REVIEW_SHOTS) await page.screenshot({path:"/tmp/depvoyage-portal-mobile.png"});
    await page.click("#search");
    await page.fill("#screen input","cancel");
    await page.click("#screen form button");
    await page.locator("#screen section button").first().click();
    await page.waitForSelector("dialog pre");
    await page.click("#close");
    await page.click("#logout");
    assert.equal(await page.locator("#screen *").count(),0);
    assert.deepEqual(errors,[]);
    console.log("Shared portal browser checks passed");
  } finally {
    if (browser) await browser.close();
    proc.stdin.end();
    await exit;
  }
}
check().catch(e=>{console.error(e);process.exitCode=1;});
