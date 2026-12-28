"""Real loopback receipt recovery preserves unrelated/new drafts and never resends."""
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

def wait(page, condition):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if page.evaluate(condition):
            return
        page.wait_for_timeout(60)
    raise AssertionError(condition + " / " + page.locator("#operation").inner_text())

with sync_playwright() as p:
    for width in tuple(map(int, os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
        with TemporaryDirectory() as tmp:
            admin = "fixture-" + "a"*40
            fleet = Fleet(tmp, admin)
            seat = fleet.dispatch("POST", "/v2/admin/seats", {"name": "draft-fixture"}, admin)[1]["seat"]
            token = fleet.dispatch("POST", "/v2/admin/grants", {"seat": seat, "principal": "draft", "role": "operator"}, admin)[1]["token"]
            http = server(fleet, 0, portal=Path("vlaptop/portal.html").read_text())
            Thread(target=http.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:" + str(http.server_port)
            browser = p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"), args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
            ctx = browser.new_context(viewport={"width":width,"height":900}, is_mobile=width<500, has_touch=width<500)
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base+"/") else r.abort())
            page = ctx.new_page()
            writes, errors = [], []
            paths = ("/v1/vcomp/memory", "/v1/screen/type", "/v1/screen/touch", "/v2/seat/control")
            page.on("request", lambda r: writes.append((r.url.removeprefix(base), r.post_data_json)) if r.method=="POST" and r.url.removeprefix(base) in paths else None)
            page.on("pageerror", lambda err: errors.append(str(err)))
            def ready():
                wait(page, "()=>!document.querySelector('#type').disabled && !document.querySelector('#save').disabled")
            def connect():
                page.locator("#token").fill(token)
                page.locator("#connect").click()
                wait(page, "()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled")
            def drafts(note, text, force=False):
                for field,value in (("note",note),("text",text)):
                    if force:
                        page.locator("#"+field).evaluate("(el,value)=>{el.value=value;el.dispatchEvent(new Event('input',{bubbles:true}));}", value)
                    else:
                        page.locator("#"+field).fill(value)
            def expect(note,text):
                assert page.locator("#note").input_value()==note, ("note",page.locator("#note").input_value(), note)
                assert page.locator("#text").input_value()==text, ("text",page.locator("#text").input_value(), text)
            def lost(path, action):
                n = len(writes)
                def drop(route):
                    r=route.fetch()
                    assert r.status==200 and r.json()["operation"]["state"]=="committed"
                    route.abort()
                page.route("**"+path,drop,times=1)
                action()
                wait(page,"()=>document.querySelector('#operation').textContent.includes('verify receipt before retrying') && !document.querySelector('#recover').disabled")
                assert len(writes)==n+1
                assert page.locator("#save").is_disabled()
                return n+1
            def recover(n):
                page.locator("#recover").click()
                ready()
                assert len(writes)==n, "Recovery resent a mutation"
                assert "committed" in page.locator("#operation").inner_text()
            try:
                page.goto(base)
                connect();ready()
                drafts("note-one","keyboard-unsent")
                n=lost(paths[0],lambda:page.locator("#save").click())
                recover(n);expect("","keyboard-unsent")
                drafts("note-unsent","keyboard-one")
                n=lost(paths[1],lambda:page.locator("#type").click())
                assert writes[-1][1]["submit"] is False
                recover(n);expect("note-unsent","")
                drafts("note-two","keyboard-two")
                n=lost(paths[2],lambda:page.locator("#screen").click(position={"x":10,"y":10}))
                recover(n);expect("note-two","keyboard-two")
                drafts("note-revised","keyboard-three")
                n=lost(paths[0],lambda:page.locator("#save").click())
                drafts("note-intermediate","keyboard-three",True)
                drafts("note-revised","keyboard-three",True)
                recover(n);expect("note-revised","keyboard-three")
                drafts("note-four","keyboard-four")
                n=lost(paths[1],lambda:page.locator("#type").click())
                drafts("note-four","keyboard-new",True)
                recover(n);expect("note-four","keyboard-new")
                drafts("note-reload","keyboard-reload")
                n=lost(paths[0],lambda:page.locator("#save").click())
                raw=page.evaluate("()=>Object.values(sessionStorage).join('|')")
                assert "note-reload" not in raw and "keyboard-reload" not in raw
                page.reload();connect()
                drafts("new-after-reload","new-keyboard",True)
                recover(n);expect("new-after-reload","new-keyboard")
                # IME keyboard composition must not trigger submission.
                n=len(writes)
                page.locator("#text").evaluate("el=>el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true}))")
                assert len(writes)==n
                # One physical Enter may generate repeated keydowns after the
                # first receipt; never send an empty or different draft again.
                ready();page.locator("#text").fill("literal-once")
                page.locator("#text").focus();page.keyboard.down("Enter");ready()
                assert len(writes)==n+1 and writes[-1][1]["text"]=="literal-once"
                expect("new-after-reload","")
                page.locator("#text").fill("next-draft");page.locator("#text").focus()
                page.keyboard.down("Enter");page.wait_for_timeout(350)
                assert len(writes)==n+1, "held Enter submitted a second draft"
                expect("new-after-reload","next-draft")
                page.keyboard.up("Enter");page.keyboard.press("Enter");ready()
                assert len(writes)==n+2 and writes[-1][1]["text"]=="next-draft"
                expect("new-after-reload","")
                page.locator("#type").click();page.wait_for_timeout(350)
                assert len(writes)==n+2, "empty draft submitted"
                page.locator("#text").fill(" ");page.locator("#type").click();ready()
                assert len(writes)==n+3 and writes[-1][1]["text"]==" " and writes[-1][1]["submit"] is False
                page.locator("#disconnect").click();expect("","")
                assert not errors,errors
                assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
                print(f"{width}: six committed lost replies; exact draft revision, unrelated text, touch, reload/unknown, IME, held Enter, empty draft, literal whitespace, disconnect; no resend")
            finally:
                browser.close();http.shutdown();http.server_close()
