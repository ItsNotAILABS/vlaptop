// Real loopback browser smoke. Requires Node >=18, Playwright, and Chromium.
// A fresh Fleet and temporary credentials are used; no external network calls.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");

(async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "vlaptop-portal-"));
  const admin = "fixture-" + "a".repeat(40);
  const mockServer = [
    "import sys",
    "from pathlib import Path",
    "from vlaptop.fleet import Fleet",
    "from vlaptop.governed import server",
    "f=Fleet(sys.argv[1],sys.argv[2])",
    "s=server(f,0,portal=Path('vlaptop/portal.html').read_text(encoding='utf-8'))",
    "print(s.server_port,flush=True)",
    "s.serve_forever()",
  ].join("\n");
  const child = spawn(process.env.PYTHON || "python", ["-u", "-c", mockServer, root, admin],
    {cwd:path.resolve(__dirname,".."), stdio:["ignore","pipe","inherit"]});
  let browser;
  try {
    const port = await new Promise((resolve, reject) => {
      const line = readline.createInterface({input:child.stdout});
      child.once("exit",()=>reject(Error("fixture server failed")));
      line.once("line", value => {line.close(); resolve(value);});
    });
    assert.match(port,/^\d+$/);
    const base = "http://127.0.0.1:"+port;
    async function api(endpoint, token, body) {
      const response = await fetch(base+endpoint, {
        method:body===undefined?"GET":"POST", headers:{Authorization:"Bearer "+token,"Content-Type":"application/json"},
        body:body===undefined?undefined:JSON.stringify(body),
      });
      const result=await response.json();
      assert.equal(response.ok,true,endpoint+" "+JSON.stringify(result));
      return result;
    }
    const seat=(await api("/v2/admin/seats",admin,{name:"browser"})).seat;
    const g=await api("/v2/admin/grants",admin,{seat,principal:"browser-user",role:"operator"});
    const observer=await api("/v2/admin/grants",admin,{seat,principal:"browser-user",role:"observer"});

    browser=await chromium.launch({headless:true,...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
    const ctx=await browser.newContext({viewport:{width:390,height:844}});
    const page=await ctx.newPage();
    const errors=[];
    page.on("pageerror",error=>errors.push(error.message));
    const text=async (selector,fragment)=>page.waitForFunction(([s,f])=>document.querySelector(s).textContent.includes(f),[selector,fragment]);
    async function connect(token) {
      await page.locator("#token").fill(token);
      await page.locator("#connect").click();
      await page.locator("#screen").waitFor({state:"visible"});
    }
    await page.goto(base);
    await connect(g.token);
    await page.locator("#text").fill("browser write");
    await page.locator("#type").click();
    await text("#operation","committed");
    assert.equal((await api("/v1/vcomp/sense",g.token,{})).field,"browser write");

    // Send a memory request once, let the server commit, then drop just the
    // browser response. No automatic replay is allowed; recover the receipt.
    await page.route("**/v1/vcomp/memory",async route=>{
      if(route.request().method()!=="POST")return route.continue();
      const reply=await route.fetch();
      assert.equal(reply.ok(),true);
      await route.abort("failed");
    });
    await page.locator("#note").fill("lost answer");
    await page.locator("#save").click();
    await text("#operation","verify receipt before retrying");
    await page.waitForFunction(()=>document.querySelector("#save").disabled);
    assert.equal(await page.locator("#type").isDisabled(),true);
    // A programmatic click (not just the disabled button) must not issue a new ID.
    await page.evaluate(()=>document.querySelector("#save").onclick());
    assert.equal((await api("/v1/vcomp/memory",g.token)).notes.filter(n=>n.text==="lost answer").length,1);
    await page.unroute("**/v1/vcomp/memory");
    await page.locator("#recover").click();
    await text("#operation","committed");
    const before=await page.locator("#operation").textContent();
    assert.match(before,/receipt [a-f0-9]{32}/);

    // Same browser session reload and fresh authentication. Retain only the
    // scoped opaque operation ID, never the bearer token or note text.
    await page.reload();
    assert.equal(await page.locator("#token").inputValue(),"");
    assert.equal(await page.locator("#note").inputValue(),"");
    await connect(g.token);
    await text("#operation","recover its receipt");
    await page.locator("#recover").click();
    await text("#operation","committed");
    assert.equal(await page.locator("#operation").textContent(),before);
    const notes=(await api("/v1/vcomp/memory",g.token)).notes;
    assert.equal(notes.filter(n=>n.text==="lost answer").length,1);

    // Entirely fresh browser context: no previous sessionStorage or token.
    const fresh=await browser.newContext({viewport:{width:390,height:844}});
    const freshPage=await fresh.newPage();
    await freshPage.goto(base);
    await freshPage.locator("#token").fill(g.token);
    await freshPage.locator("#connect").click();
    await freshPage.locator("#screen").waitFor({state:"visible"});
    await freshPage.locator("#recover").click();
    await freshPage.waitForFunction(()=>document.querySelector("#operation").textContent.includes("committed"));
    assert.equal(await freshPage.locator("#operation").textContent(),before);
    await fresh.close();
    await page.locator("#disconnect").click();
    await connect(observer.token);
    assert.equal(await page.locator("#recover").isDisabled(),true);
    assert.equal(await page.locator("#operation").textContent(),"");
    assert.equal(await page.locator("#save").isDisabled(),true);
    assert.equal(await page.locator("#type").isDisabled(),true);
    assert.deepEqual(errors,[]);
    console.log("mobile viewport portal: real write, lost-response recovery, reload receipt, observer isolation — PASS");
  } finally {
    if(browser)await browser.close();
    if(child.exitCode===null && child.signalCode===null){
      child.kill();
      await new Promise(resolve=>child.once("exit",resolve));
    }
    await fs.rm(root,{recursive:true,force:true});
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
