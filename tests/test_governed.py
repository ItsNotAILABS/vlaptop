import json
import sqlite3
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest
from vlaptop.governed import GovernedKernel, ContainerRunner, server

OP, OBS = "o"*32, "r"*32

def test_real_http_and_restart(tmp_path):
    path = tmp_path / "state.db"
    k = GovernedKernel(path, "seat-a", OP, OBS)
    http = server(k, 0)
    t = threading.Thread(target=http.serve_forever, daemon=True)
    t.start()
    def req(path, body=None, token=OBS):
        request = Request("http://127.0.0.1:%s%s" % (http.server_port,path),
                          data=json.dumps(body).encode() if body is not None else None,
                          headers={"Authorization": "Bearer "+token})
        try:
            with urlopen(request, timeout=5) as resp:
                return resp.status, json.load(resp)
        except HTTPError as err:
            return err.code, json.load(err)
    try:
        assert req("/health", token="bad")[0] == 401
        assert req("/v1/vcomp/shell", {"command":"echo test"})[0] == 403
        assert req("/v1/screen/body", {"verb":"type","text":"no"})[0] == 403
        status, data = req("/v1/screen/see", {"which":"machine"})
        assert status == 200 and data["bytes"] > 100
        assert data["receipt"]["role"] == "observer"
        assert req("/v1/vcomp/open", {"label":"other"}, OP)[0] == 409
        assert req("/v1/vcomp/memory", {"text":"durable observation"}, OP)[1]["ok"]
        assert not req("/v1/vcomp/shell", {"command":"echo blocked"}, OP)[1]["ok"]
    finally:
        http.shutdown()
        http.server_close()
        t.join()
    second = GovernedKernel(path, "seat-a", OP, OBS)
    assert second.dispatch("GET", "/v1/vcomp/memory?q=observation", {}, OBS)[1]["notes"][0]["text"] == "durable observation"
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM receipts").fetchone()[0] >= 4
    with pytest.raises(ValueError):
        GovernedKernel(path, "other", OP, OBS)

def test_refuses_unpinned_and_missing_backend():
    with pytest.raises(ValueError):
        ContainerRunner("alpine:latest")
    assert not ContainerRunner().run("echo forbidden")["ok"]
