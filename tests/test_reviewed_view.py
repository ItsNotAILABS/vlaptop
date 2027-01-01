import dataclasses
import time
from vlaptop.fleet import Fleet
from vlaptop.reviewed_view import review_fleet_view, hosted_live_view_state

def provision(f, label, role):
    admin="a"*40
    status,s=f.dispatch("POST","/v2/admin/seats",{"name":label},admin)
    assert status==201
    status,g=f.dispatch("POST","/v2/admin/grants",{"seat":s["seat"],"principal":label,"role":role,"ttl":60},admin)
    assert status==201
    return g

def read(f,g):
    status,s=f.dispatch("GET","/v2/session",{},g["token"]);assert status==200
    status,k=f.dispatch("GET","/v1/screen/kernel",{},g["token"]);assert status==200
    return s,k

def project(s,k,g,now=None):
    return review_fleet_view(s,k,expected_seat=g["seat"],expected_principal=g["principal"],now_ns=now or time.time_ns())

def test_native_actual_fleet_observer_and_operator_only_project_view(tmp_path):
    f=Fleet(tmp_path,"a"*40)
    for role in ("observer","operator"):
        g=provision(f,role,role)
        s,k=read(f,g);v=project(s,k,g)
        assert v and v.protocol=="SCREEN-KERNEL/1.2" and v.product_version=="1.3.0" and v.role==role
        assert v.compact_frame is True and v.input_authority is False and v.live_view_url is None
        assert set(dataclasses.asdict(v))=={"protocol","product_version","role","expires","compact_frame","input_authority","live_view_url"}
        status,frame=f.dispatch("POST","/v1/screen/see",{"which":"machine","compact_frame":v.compact_frame},g["token"])
        assert status==200 and frame["frame"]=={"w":320,"h":184} and "jpeg_b64" in frame and "base64" not in frame

def test_scopes_freshness_versions_and_integrity(tmp_path):
    f=Fleet(tmp_path,"a"*40);a=provision(f,"a","observer");b=provision(f,"b","observer")
    s,k=read(f,a);sb,kb=read(f,b);assert project(s,k,a)
    for x,y,g in ((sb,k,a),(s,kb,a),(s,k,b)):
        assert project(x,y,g) is None
    for change in ({"protocol":"SCREEN-KERNEL/1.1"},{"version":"wrong"},{"hardware":{}}):
        assert project(s,{**k,**change},a) is None
    assert project(s,k,a,k["receipt"]["time_ns"]+16_000_000_000) is None
    assert project({**s,"expires":0},k,a) is None
    assert project({**s,"role":"operator"},k,a) is None
    assert project({**s,"frame_guard":"vlaptop.frame-guard.v1"},k,a) is None
    assert project({**s,"surface":"market-chart"},k,a) is None
    assert f.dispatch("POST","/v2/admin/revoke",{"grant_id":a["grant_id"]},"a"*40)[0]==200
    assert f.dispatch("GET","/v2/session",{},a["token"])[0]==401
    assert f.dispatch("POST","/v1/screen/see",{"which":"machine"},a["token"])[0]==401

def test_hosted_link_classifies_only_no_raw_capability_or_network():
    assert hosted_live_view_state("https://live.browser.run/fixture?opaque=example")=="owner-provider-ui-only"
    assert hosted_live_view_state(None)=="unavailable"
    for url in ("http://live.browser.run/fixture","https://live.browser.run.example/fixture","https://example.invalid/fixture","https://user@live.browser.run/fixture","https://live.browser.run:443/fixture","https://live.browser.run/space here","https://live.browser.run\\example.invalid/fixture"):
        assert hosted_live_view_state(url)=="unverified"

# Standard-library runner for restricted local environments without pytest.
if __name__=="__main__":
    from pathlib import Path
    from tempfile import TemporaryDirectory
    import unittest
    class ReviewTests(unittest.TestCase):
        def test_native(self):
            with TemporaryDirectory() as t:test_native_actual_fleet_observer_and_operator_only_project_view(Path(t))
        def test_scope(self):
            with TemporaryDirectory() as t:test_scopes_freshness_versions_and_integrity(Path(t))
        def test_link(self):
            test_hosted_link_classifies_only_no_raw_capability_or_network()
    unittest.main()
