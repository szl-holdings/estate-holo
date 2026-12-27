# SPDX-License-Identifier: Apache-2.0
"""No network: anonymous inventory admission and pagination boundaries."""
import importlib.util
import io
import json
import time
import unittest
from email.message import Message
from email.utils import formatdate
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("estate_app", Path(__file__).resolve().parents[1] / "app.py")
app = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(app)


def row(name):
    return {"id": "SZLHOLDINGS/" + name, "private": False}


def reply(rows, link=None, age=0, status=200):
    res = io.BytesIO(json.dumps(rows).encode())
    res.status = status
    res.headers = Message()
    res.headers["Date"] = formatdate(usegmt=True)
    res.headers["Content-Type"] = "application/json"
    res.headers["Age"] = str(age)
    if link is not None:
        res.headers["Link"] = link
    return res


NEXT = '<https://huggingface.co/api/models?author=SZLHOLDINGS&limit=2&cursor=x>; rel="next"'


class InventoryTests(unittest.TestCase):
    def setUp(self):
        opener = patch.object(app.urllib.request, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        limit = patch.object(app, "PAGE_SIZE", 2)
        limit.start()
        self.addCleanup(limit.stop)

    def models(self, *pages):
        self.open.side_effect = pages
        return app.public_listing("models", time.monotonic() + 5)

    def test_complete_and_anonymous(self):
        labels, report = self.models(reply([row("a"), row("b")], NEXT, age=30), reply([row("c")]))
        self.assertEqual(len(labels), 3)
        self.assertEqual((report["pages"], report["count"], report["status"]), (2, 3, "REPORTED"))
        self.assertLessEqual(report["observed_at"], int(time.time()) - 30)
        for call in self.open.call_args_list:
            request = call.args[0]
            self.assertFalse(request.has_header("Authorization"))
            self.assertFalse(request.has_header("Cookie"))
        self.assertEqual(self.models(reply([]))[1]["count"], 0)

    def test_reject_untrusted_continuations_before_request(self):
        for link in (NEXT.replace("huggingface.co", "example.invalid"),
                     NEXT.replace("models", "spaces"), NEXT.replace("SZLHOLDINGS", "other"),
                     NEXT.replace("cursor=x", "cursor="), NEXT + ", " + NEXT, "malformed"):
            self.open.reset_mock()
            with self.assertRaises(ValueError):
                self.models(reply([row("a")], link))
            self.assertEqual(self.open.call_count, 1)

    def test_never_accept_partial_or_stale_pages(self):
        for pages in ((reply([row("a"), row("b")]),),
                      (reply([row("a")], NEXT), reply([row("a")])),
                      (reply([row("a")], NEXT), reply([row("b")], NEXT)),
                      (reply([row("a")], NEXT), reply([row("b")], age=90000)),
                      (reply([row("a")], status=206),)):
            with self.assertRaises(ValueError):
                self.models(*pages)

    def test_failure_redaction_and_independent_fields(self):
        for bad in ({"id": "SZLHOLDINGS/secret"}, {"id": "SZLHOLDINGS/secret", "private": True},
                    {"id": "other/secret", "private": False}, {"private": False}, []):
            self.open.side_effect = [reply([row("first")], NEXT), reply([bad]),
                                     reply([row("space")]), reply([row("dataset")])]
            data = app.estate()
            self.assertEqual(data["inventory"]["public_models"], {"status": "UNKNOWN"})
            self.assertEqual(data["inventory"]["public_datasets"]["count"], 1)
            self.assertEqual(data["spaces"], ["SZLHOLDINGS/space"])
            for text in ("secret", "first", "cursor=", "SZLHOLDINGS/dataset"):
                self.assertNotIn(text, json.dumps(data))

    def test_missing_map_denies_reads(self):
        with patch.object(app.Path, "read_bytes", side_effect=OSError("private path")):
            data = app.estate()
        self.open.assert_not_called()
        self.assertTrue(all(r == {"status": "UNKNOWN"} for r in data["inventory"].values()))

    def test_graph_links_are_typed_namespace_membership_only(self):
        self.open.side_effect = [reply([row("same")]), reply([row("same")]), reply([row("dataset")])]
        result = app.estate()
        graph = result["graph"]
        self.assertEqual(graph["scope"], "PUBLIC_LISTING_METADATA_ONLY")
        self.assertEqual([x["id"] for x in graph["nodes"]], [
            "org:SZLHOLDINGS", "model:SZLHOLDINGS/same", "space:SZLHOLDINGS/same"])
        self.assertEqual(len(graph["edges"]), 2)
        for e in graph["edges"]:
            self.assertEqual((e["source"], e["kind"]), ("org:SZLHOLDINGS", "OBSERVED_NAMESPACE_MEMBER"))
        self.assertNotIn("SZLHOLDINGS/dataset", json.dumps(graph))

    def test_graph_does_not_emit_failed_buckets(self):
        self.open.side_effect = [reply([row("a"), row("b")]), reply([row("space")]), reply([row("dataset")])]
        result = app.estate()
        self.assertEqual([x["id"] for x in result["graph"]["nodes"]], ["org:SZLHOLDINGS", "space:SZLHOLDINGS/space"])
        self.assertEqual(len(result["graph"]["edges"]), 1)
