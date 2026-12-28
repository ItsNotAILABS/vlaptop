"""Real loopback Chromium gestures; owner-local test uses a synthetic adapter only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import sync_playwright

from vlaptop.board import Board
from vlaptop.fleet import Fleet
from vlaptop.governed import server
from vlaptop.local_desktop import LocalDesktop


class FixtureAdapter:
    capabilities = ("tap", "move", "drag", "scroll", "write")

    def __init__(self):
        self.board = Board(400, 800)
        self.actions = []

    def focus_identity(self):
        return (1, 2, 3, 4, 5)

    def target_allows(self, target, points):
        return target == self.focus_identity()

    def bounds(self):
        return self.board.bounds()

    def capture(self, box, max_w):
        return self.board.capture(box, max_w=max_w)

    def perform_bound(self, target, action, points, lines, text):
        assert self.target_allows(target, points)
        self.actions.append((action, points))


def image_point(page, kind):
    return page.locator("#screen").evaluate("""(el,kind)=>{
      const r=el.getBoundingClientRect(),s=getComputedStyle(el);
      const l=parseFloat(s.borderLeftWidth),t=parseFloat(s.borderTopWidth),
            rr=parseFloat(s.borderRightWidth),b=parseFloat(s.borderBottomWidth);
      let x=r.left+l,y=r.top+t,w=r.width-l-rr,h=r.height-t-b;
      if(kind==='native'){
        const ratio=el.naturalWidth/el.naturalHeight,iw=Math.min(w,h*ratio),ih=iw/ratio;
        x+=(w-iw)/2;y+=(h-ih)/2;w=iw;h=ih;
      }
      return [x+w*.42,y+h*.25];
    }""", kind)


def exercise(pw, kind, width):
    root = Path(os.environ.get("VLAPTOP_PORTAL_ROOT", "vlaptop"))
    with TemporaryDirectory() as tmp:
        if kind == "virtual":
            admin = "fixture-" + "a" * 40
            service = Fleet(tmp, admin)
            seat = service.dispatch("POST", "/v2/admin/seats", {"name": "tap-travel-fixture"}, admin)[1]["seat"]
            token = service.dispatch("POST", "/v2/admin/grants", {"seat": seat, "principal": "fixture", "role": "operator"}, admin)[1]["token"]
            http = server(service, 0, portal=(root / "portal.html").read_text())
            mode = "#pointer-mode"
            writes_paths = ("/v1/screen/touch", "/v2/seat/control")
            receipt_path = "/v1/vcomp/operation?id="
        else:
            adapter = FixtureAdapter()
            token = "fixture-operator-" + "x" * 40
            service = LocalDesktop(adapter, Path(tmp) / "journal.sqlite", token, "fixture-observer-" + "y" * 40,
                                   label="SYNTHETIC ADAPTER - NO NATIVE DEVICE")
            http = server(service, 0, portal=(root / "local_desktop.html").read_text(), strict_loopback=True)
            mode = "#mode"
            writes_paths = ("/v2/local/control",)
            receipt_path = "/v2/local/operation?id="
        Thread(target=http.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:" + str(http.server_port)
        browser = pw.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),
                                     args=["--no-sandbox", "--disable-gpu", "--single-process", "--no-zygote"])
        try:
            ctx = browser.new_context(viewport={"width": width, "height": 900}, is_mobile=width < 500, has_touch=width < 500)
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
            page = ctx.new_page()
            writes, errors = [], []
            page.on("request", lambda r: writes.append(r.post_data_json)
                    if r.method == "POST" and r.url.removeprefix(base) in writes_paths else None)
            page.on("pageerror", lambda err: errors.append(str(err)))
            cdp = ctx.new_cdp_session(page) if width < 500 else None

            def ready():
                page.wait_for_function("mode=>!document.querySelector(mode).disabled", arg=mode, timeout=15000)

            def fire(*offsets):
                ready()
                page.locator("#screen").scroll_into_view_if_needed()
                page.wait_for_timeout(90)
                x, y = image_point(page, kind)
                if cdp:
                    def touch(kind, *points):
                        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
                            {"x": x + dx, "y": y + dy, "id": 1} for dx, dy in points]})
                    touch("touchStart", (0, 0))
                    for offset in offsets:
                        touch("touchMove", offset)
                    touch("touchEnd")
                else:
                    page.mouse.move(x, y)
                    page.mouse.down()
                    for dx, dy in offsets:
                        page.mouse.move(x + dx, y + dy, steps=3)
                    page.mouse.up()
                page.wait_for_timeout(325)
                ready()

            def verify_receipt():
                status, payload = service.dispatch("GET", receipt_path + writes[-1]["operation_id"], {}, token)
                assert status == 200 and payload["operation"]["state"] == "committed", status
                assert payload["response"]["receipt"]["id"]
                if kind == "native":
                    assert payload["response"]["receipt"]["accepted_by_adapter"] is True

            page.goto(base)
            page.locator("#token").fill(token)
            page.locator("#connect").click()
            ready()
            page.locator(mode).select_option("tap")

            fire()
            assert len(writes) == 1, (kind, width, "initial tap", len(writes))
            verify_receipt()
            prior = page.locator("#operation").inner_text()
            for description, offsets in [
                ("swipe", [(45, 22)]),
                ("swipe returning to start", [(45, 22), (0, 0)]),
            ]:
                fire(*offsets)
                assert len(writes) == 1, (kind, width, description, "unexpected input request")
                assert page.locator("#operation").inner_text() == prior, "previous receipt changed"
                if kind == "native":
                    assert len(adapter.actions) == 1
                    assert "tap again or choose Drag" in page.locator("#status").inner_text()
            # Slight movement remains compatible with ordinary taps.
            fire((2, 1))
            assert len(writes) == 2, (kind, width, "small jitter tap", len(writes))
            verify_receipt()
            if kind == "virtual" and cdp:
                # A short pointerup with tiny movement may have no browser click.
                # Long press, multi-touch, cancellation and synthetic click must
                # not acquire a new operation or replace the existing receipt.
                prior=page.locator("#operation").inner_text()
                page.locator("#screen").scroll_into_view_if_needed()
                x,y=image_point(page,kind)
                points=lambda *pairs:[{"x":x+dx,"y":y+dy,"id":i+1} for i,(dx,dy) in enumerate(pairs)]
                cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":points((0,0))})
                page.wait_for_timeout(550)
                cdp.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
                page.wait_for_timeout(325);ready()
                assert len(writes)==2 and page.locator("#operation").inner_text()==prior, "long press executed"
                cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":points((0,0))})
                cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":points((0,0),(12,8))})
                cdp.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
                page.wait_for_timeout(325);ready()
                assert len(writes)==2 and page.locator("#operation").inner_text()==prior, "multitouch executed"
                cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":points((0,0))})
                cdp.send("Input.dispatchTouchEvent",{"type":"touchCancel","touchPoints":[]})
                page.wait_for_timeout(325);ready()
                assert len(writes)==2 and page.locator("#operation").inner_text()==prior, "canceled touch executed"
                page.locator("#screen").evaluate("el=>el.click()")
                page.wait_for_timeout(325);ready()
                assert len(writes)==2 and page.locator("#operation").inner_text()==prior, "synthetic click executed"
                fire()
                assert len(writes)==3, "fresh deliberate tap failed after cancellation"
                verify_receipt()
            if kind == "native":
                assert [x[0] for x in adapter.actions] == ["tap", "tap"]
                page.locator(mode).select_option("drag")
                fire((45, 22))
                assert len(writes) == 3 and writes[-1]["action"] == "drag"
                verify_receipt()
                assert [x[0] for x in adapter.actions] == ["tap", "tap", "drag"]
            assert not errors, errors
            print(f"{kind} {width}: no swipe or excursion control, deliberate taps and receipts preserved", flush=True)
        finally:
            browser.close()
            http.shutdown()
            http.server_close()


if __name__ == "__main__":
    with sync_playwright() as p:
        for surface in os.environ.get("VLAPTOP_TEST_PORTALS", "virtual,native").split(","):
            for size in map(int, os.environ.get("VLAPTOP_TEST_WIDTHS", "1280,390").split(",")):
                exercise(p, surface, size)
