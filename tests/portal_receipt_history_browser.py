"""Actual original Fleet, scoped read-only receipt history at phone/desktop."""
import os
import secrets
import sqlite3
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server
import vlaptop.governed as governed

governed.MAX_OPERATIONS = 2
governed.MAX_ARCHIVE_ROWS = 30

def wait(page, condition):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if page.evaluate(condition):
            return
        page.wait_for_timeout(40)
    raise AssertionError(condition + " / " + page.locator("#status").inner_text())

with sync_playwright() as p:
    for width in tuple(map(int, os.environ.get("VLAPTOP_TEST_WIDTHS", "1280,390").split(","))):
        with TemporaryDirectory() as tmp:
            admin = secrets.token_hex(32)
            fleet = Fleet(tmp, admin)
            seat = fleet.dispatch("POST", "/v2/admin/seats", {"name": "receipt-history-test"}, admin)[1]["seat"]
            def grant(principal, role):
                return fleet.dispatch("POST", "/v2/admin/grants", {"seat":seat,"principal":principal,"role":role}, admin)[1]
            first = grant("first", "operator")
            foreign = grant("foreign", "operator")
            observer = grant("watcher", "observer")
            def save(token, ident, text):
                status, result = fleet.dispatch("POST", "/v1/vcomp/memory", {"text":text,"operation_id":ident}, token)
                assert status == 200, result
                return result["receipt"]["id"]
            archive_receipt = save(first["token"], "archived-first", "Private historical content")
            save(first["token"], "owned-second", "Private second content")
            save(foreign["token"], "foreign-receipt", "Private foreign content")
            with sqlite3.connect(Path(tmp)/(seat+".sqlite3")) as db:
                assert db.execute("SELECT COUNT(*) FROM operations_archive WHERE id='archived-first'").fetchone()[0] == 1
            host = server(fleet, 0, portal=Path("vlaptop/portal.html").read_text())
            Thread(target=host.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:" + str(host.server_port)
            browser = p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"), args=["--no-sandbox","--disable-gpu","--no-zygote"])
            context = browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
            context.route("**/*", lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
            page = context.new_page()
            writes, errors = [], []
            page.on("request", lambda r:writes.append(r.post_data_json) if r.method=="POST" and r.url==base+"/v1/vcomp/memory" else None)
            page.on("pageerror", lambda e:errors.append(str(e)))
            def connect(token):
                page.locator("#token").fill(token)
                page.locator("#connect").click()
                wait(page, "()=>document.querySelector('#session-info').textContent.includes('Seat ')&&document.querySelector('#connect').disabled===false")
            def ready():
                wait(page, "()=>!document.querySelector('#type').disabled&&!document.querySelector('#save').disabled")
            def options():
                return page.locator("#history-select option").evaluate_all("(items)=>items.map(i=>i.value)")
            def inspect(id):
                page.locator("#history-select").select_option(id)
                page.locator("#history-inspect").click()
                wait(page, "()=>document.querySelector('#history-receipt').textContent.includes('receipt ')&&!document.querySelector('#history-inspect').disabled")
            try:
                page.goto(base)
                connect(first["token"]);ready()
                page.locator("#history-toggle").click()
                assert set(options())=={"archived-first","owned-second"}
                inspect("archived-first")
                assert archive_receipt in page.locator("#history-receipt").inner_text()
                assert "Private historical content" not in page.locator("#history-panel").inner_text()
                assert not writes
                # Lose exactly one real successful mutation response.
                def lost(route):
                    result=route.fetch();assert result.status==200 and result.json()["operation"]["state"]=="committed"
                    route.abort()
                page.route("**/v1/vcomp/memory",lost,times=1)
                page.locator("#note").fill("Pending browser draft")
                page.locator("#save").click()
                wait(page,"()=>document.querySelector('#operation').textContent.includes('verify receipt before retrying')&&!document.querySelector('#history-inspect').disabled")
                unresolved=writes[0]["operation_id"]
                inspect("archived-first")
                assert unresolved in page.locator("#operation").inner_text()
                assert page.locator("#save").is_disabled()
                assert page.locator("#note").input_value()=="Pending browser draft"
                assert "needs refresh" in page.locator("#history-status").inner_text()
                page.locator("#history-refresh").click()
                wait(page,"()=>document.querySelector('#history-status').textContent.startsWith('Showing')&&!document.querySelector('#history-refresh').disabled")
                assert unresolved in options()
                inspect("owned-second")
                assert unresolved in page.locator("#operation").inner_text() and page.locator("#save").is_disabled()
                page.locator("#recover").click();ready()
                assert len(writes)==1 and page.locator("#note").input_value()==""
                # Late history results cannot overwrite another authenticated scope.
                held=[]
                page.route("**/v1/vcomp/operation?recent=1",lambda route:held.append(route),times=1)
                page.locator("#history-refresh").click()
                wait(page,"()=>document.querySelector('#connect').disabled")
                deadline=time.monotonic()+5
                while not held and time.monotonic()<deadline:page.wait_for_timeout(40)
                assert held
                page.locator("#disconnect").click()
                assert page.locator("#history-panel").is_hidden() and not options()
                connect(foreign["token"]);ready()
                try:held[0].continue_()
                except Exception:pass
                page.locator("#history-toggle").click()
                assert options()==["foreign-receipt"]
                assert "archived-first" not in page.locator("#history-panel").inner_text()
                assert fleet.dispatch("POST","/v2/admin/revoke",{"grant_id":foreign["grant_id"]},admin)[0]==200
                page.locator("#history-refresh").click()
                wait(page,"()=>document.querySelector('#status').textContent.includes('revoked')")
                assert page.locator("#history-panel").is_hidden() and not options() and page.locator("#screen").is_hidden()
                page.locator("#disconnect").click()
                connect(observer["token"])
                assert page.locator("#history-toggle").is_disabled() and page.locator("#history-panel").is_hidden()
                assert not options() and not errors,errors
                assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
                print(f"{width}: archive metadata and exact scoped receipt, pending lock unchanged, one mutation, explicit recovery, late cross-scope response ignored, revoked and observer denied")
            finally:
                browser.close();host.shutdown();host.server_close()
