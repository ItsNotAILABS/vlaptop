import base64
import copy
import unittest
from unittest.mock import patch
from vlaptop.board import Board
from vlaptop.research_view import ResearchViewport, import_evidence

def fixture(count=4):
    return {"schema":"senda.public-web-search.v1","scope":"public","authority":"read-only",
            "retrieval":"senda-wikipedia-opensearch","status":"matched","receivedAtMs":1800000000000,
            "pageVerified":False,"providerSearchAttribution":"Wikimedia Action API",
            "hits":[{"citationId":f"wikipedia-{i+1}","title":f"Example topic {i+1}",
                     "url":f"https://en.wikipedia.org/wiki/Example_{i+1}","linkHost":"en.wikipedia.org",
                     "source":"Wikipedia title index","trust":"untrusted-source-text"} for i in range(count)]}

class ResearchViewTests(unittest.TestCase):
    def test_exact_immutable_frame_and_zoom(self):
        p=fixture()
        v=ResearchViewport("research-0001","Example topic",p)
        a=v.see();b=v.see()
        self.assertEqual(a["evidence"],p)
        self.assertEqual(a["evidence_sha256"],b["evidence_sha256"])
        self.assertEqual(a["base64"],b["base64"])
        self.assertEqual(a["matrix"],[[320,0.,0.],[0.,184,0.],[0.,0.,1.]])
        self.assertEqual(a["pages"],2)
        jpeg=base64.b64decode(a["jpeg_b64"])
        self.assertEqual(jpeg[:2],b"\xff\xd8")
        self.assertEqual(jpeg[-2:],b"\xff\xd9")
        self.assertNotEqual(a["base64"],v.see(page=1)["base64"])
        z=v.see(region={"nx":0.25,"ny":0.5,"nw":0.5,"nh":0.5},max_w=80)
        self.assertEqual(z["frame"],{"w":160,"h":92})
        self.assertEqual(z["matrix"],[[160,0.,80.],[0.,92,92.],[0.,0.,1.]])
        p["hits"][0]["title"]="Changed after import"
        self.assertEqual(v.see()["evidence"]["hits"][0]["title"],"Example topic 1")
        # Actual independent board is not involved in this rendering.
        board=Board();before=board.sense();v.see();self.assertEqual(board.sense(),before)
        self.assertFalse(hasattr(v,"run"));self.assertFalse(hasattr(v,"touch"))
    def test_unknown_or_bad_sources_fail_closed(self):
        bad=(lambda p:p.update(authority="write"),lambda p:p.update(pageVerified=True),
             lambda p:p["hits"][0].update(url="https://en.wikipedia.org/wiki/Topic?secret=fixture"),
             lambda p:p["hits"][0].update(url="https://example.invalid/wiki/Topic",linkHost="example.invalid"),
             lambda p:p["hits"][0].update(trust="verified"),
             lambda p:p["hits"][1].update(citationId="wikipedia-1"),lambda p:p["hits"][0].update(title="a\x00b"))
        for change in bad:
            p=fixture();change(p)
            with self.assertRaises(ValueError):import_evidence("research-0001","Example topic",p)
    def test_empty_and_unavailable_are_not_matches(self):
        p=fixture(0);p.update(status="provider-throttled",receivedAtMs=None)
        v=ResearchViewport("research-0002","Example topic",p)
        self.assertEqual(v.see()["evidence"]["status"],"provider-throttled")
        self.assertFalse(v.see()["source_attestation"])
        self.assertEqual(v.see()["evidence"]["hits"],[])
    def test_native_receipt_and_request_scope(self):
        p=fixture(1);p.update(retrieval="senda-public-web-search",providerSearchAttribution=None)
        p["hits"][0].update(citationId="senda-0",source="Senda native public web search")
        a=ResearchViewport("research-0001","Example topic",p).see()
        b=ResearchViewport("research-0002","Another topic",p).see()
        self.assertNotEqual(a["evidence_sha256"],b["evidence_sha256"])
        self.assertNotIn("query",a["evidence"])
        with self.assertRaises(ValueError):ResearchViewport("bad","Example topic",p)
    def test_no_host_network_or_execution(self):
        with patch("urllib.request.urlopen",side_effect=AssertionError("no URL read")),patch("subprocess.run",side_effect=AssertionError("no execution")),patch("socket.socket",side_effect=AssertionError("no network")):
            v=ResearchViewport("research-0001","Example topic",fixture())
            self.assertTrue(v.see()["ok"])
        with self.assertRaises(ValueError):v.see(page=2)
        with self.assertRaises(ValueError):v.see(max_w=321)
        with self.assertRaises(ValueError):v.see(region={"nx":1,"ny":0,"nw":0.0000001,"nh":1})

if __name__=="__main__":
    unittest.main()
