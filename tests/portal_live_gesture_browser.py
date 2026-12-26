"""Live refresh must not tear down a deliberate virtual editor gesture."""
import os,time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

def wait(pg,condition,timeout=20):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if pg.evaluate(condition):return
        pg.wait_for_timeout(80)
    raise AssertionError(condition+" / "+pg.locator("#frame-status").inner_text()+" / "+pg.locator("#status").inner_text())

with sync_playwright() as p:
 for width in (1280,390):
  with TemporaryDirectory() as tmp:
   admin="fixture-"+"a"*40;f=Fleet(tmp,admin)
   _,s=f.dispatch("POST","/v2/admin/seats",{"name":"live-gesture-fixture"},admin);seat=s["seat"]
   def grant(principal):return f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":principal,"role":"operator"},admin)[1]["token"]
   a,b=grant("a"),grant("b")
   http=server(f,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=http.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(http.server_port)
   browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   pg=ctx.new_page();errors=[];frames=[];controls=[]
   pg.on("pageerror",lambda e:errors.append(str(e)))
   def request(r):
       if r.url==base+"/v1/screen/see":frames.append(r.post_data_json)
       if r.url==base+"/v2/seat/control":controls.append(r.post_data_json)
   pg.on("request",request)
   pg.add_init_script("""(() => {
       const actual=performance.now.bind(performance);let offset=0;
       Object.defineProperty(performance,"now",{value:()=>actual()+offset});
       window.fixtureAdvance=ms=>offset+=ms;
   })();""")
   cdp=ctx.new_cdp_session(pg) if width<500 else None
   def gesture_xy(fraction):
       pg.locator("#screen").scroll_into_view_if_needed();box=pg.locator("#screen").bounding_box()
       return (box["x"]+box["width"]*fraction,box["y"]+box["height"]*40/184)
   def start(x,y):
       if cdp:cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":[{"x":x,"y":y,"id":1}]})
       else:pg.mouse.move(x,y);pg.mouse.down()
   def end(x,y):
       if cdp:
           cdp.send("Input.dispatchTouchEvent",{"type":"touchMove","touchPoints":[{"x":x,"y":y,"id":1}]})
           cdp.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
       else:pg.mouse.move(x,y);pg.mouse.up()
   def ready():wait(pg,"()=>!document.querySelector('#type').disabled")
   def state():return f.dispatch("POST","/v1/vcomp/sense",{},a)[1]
   def begin():
       ready();pg.locator("#pointer-mode").select_option("select")
       x,y=gesture_xy(12/320);endx,_=gesture_xy(32/320)
       start(x,y);return endx,y
   try:
    pg.goto(base);pg.locator("#token").fill(a);pg.locator("#connect").click();ready()
    pg.locator("#text").fill("HELLO WORLD");pg.locator("#type").click();ready()
    pg.locator("#live").click()
    # Actual long gesture spans the 1.5s Live tick, but does not lose its frame.
    x,y=begin();n=len(controls);count=len(frames);pg.wait_for_timeout(1900)
    assert len(frames)==count and len(controls)==n
    end(x,y);ready()
    assert len(controls)==n+1 and controls[-1]["action"]=="select" and controls[-1]["frame_guard"]
    w=state()["workspace"];assert w["focus"]=="Field" and w["caret"]!=w["anchor"]
    # Even while polling is paused, server-side exact-frame guard denies a changed seat.
    x,y=begin();n=len(controls);count=len(frames)
    assert f.dispatch("POST","/v2/seat/control",{"action":"focus","target":"Console","operation_id":"other-change"},b)[0]==200
    pg.wait_for_timeout(1900);assert len(frames)==count
    end(x,y)
    wait(pg,"()=>document.querySelector('#operation').textContent.includes('committed refusal')")
    assert len(controls)==n+1 and state()["workspace"]["focus"]=="Console"
    # A new Live frame can resume display; it never retries the old selection.
    ready();assert len(controls)==n+1
    pg.locator("#focus-editor").click();ready()
    # An abandoned pointer cannot freeze Live indefinitely. Advance only client
    # gesture clock, not the server's real frame TTL; next tick cancels the gesture.
    x,y=begin();n=len(controls);count=len(frames);pg.evaluate("fixtureAdvance(11000)")
    until=time.monotonic()+6
    while len(frames)==count and time.monotonic()<until:pg.wait_for_timeout(80)
    assert len(frames)>count
    end(x,y);pg.wait_for_timeout(200);assert len(controls)==n
    ready()
    # Mode changes cancel a held selection. No selection can be replayed by toggling back.
    x,y=begin();n=len(controls);pg.locator("#pointer-mode").select_option("move");pg.locator("#pointer-mode").select_option("select")
    end(x,y);pg.wait_for_timeout(200);assert len(controls)==n
    ready();pg.locator("#live").click()
    assert pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth") and not errors,errors
    print(f"{width}: {'CDP touch' if cdp else 'mouse'} long selection survives Live, changed seat refuses stale frame, bounded abandoned/mode-switch cancellation, poll resumes without replay")
   finally:browser.close();http.shutdown();http.server_close()
