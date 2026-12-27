from vlaptop.fleet import Fleet
from vlaptop.chart_extension import ChartWorkstation
from test_charts import ADMIN,fixture_catalog,sample

def test_module_default_off_and_original_routes_identical(tmp_path):
    original=Fleet(tmp_path,ADMIN)
    _,seat=original.dispatch("POST","/v2/admin/seats",{"name":"same-seat"},ADMIN)
    seat=seat["seat"]
    _,op=original.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"operator","role":"operator"},ADMIN)
    body={"seat":seat,"principal":"chart-principal","account":"pa_aaaaaaaa","assets":["BTC","ETH"]}
    session=original.dispatch("GET","/v2/session",{},op["token"])
    assert original.dispatch("POST","/v2/admin/chart-contract",body,ADMIN)[0]==404
    with original.db() as db:assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='chart_contracts'").fetchone()[0]==0
    extension=ChartWorkstation(chart_source=sample,catalog_source=fixture_catalog)
    enabled=Fleet(tmp_path,ADMIN,chart_workstation=extension)
    assert enabled.dispatch("GET","/v2/session",{},op["token"])==session
    assert enabled.dispatch("POST","/v1/vcomp/sense",{},op["token"])[0]==200
    assert enabled.dispatch("POST","/v2/admin/chart-contract",body,op["token"])[0]==403
    assert enabled.dispatch("GET","/v2/chart/catalog",{},op["token"])[0]==403
    _,g=enabled.dispatch("POST","/v2/admin/chart-contract",body,ADMIN)
    _,s=enabled.dispatch("GET","/v2/session",{},g["token"])
    assert s["seat"]==seat and s["role"]=="chart" and s["surface"]=="market-chart"
    assert s["execution"]=="disabled" and s["native_desktop"] is False
    for route in ("/v2/seat/control","/v1/screen/touch","/v1/screen/type","/v1/vcomp/memory","/v1/vcomp/sense","/api/v1/buy","/v1/screen/see"):
        assert enabled.dispatch("POST",route,{},g["token"])[0]==403
    disabled=Fleet(tmp_path,ADMIN)
    assert disabled.dispatch("GET","/v2/session",{},g["token"])[0]==403
    assert disabled.dispatch("GET","/v2/chart/contract",{},g["token"])[0]==403
    assert disabled.dispatch("GET","/v2/session",{},op["token"])==session
