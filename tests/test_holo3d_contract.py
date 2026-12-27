# SPDX-License-Identifier: Apache-2.0
# Contract for the holo3d live-estate hologram mount (estate-holo Space).
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "index.html"


def holo_parts():
    src = INDEX.read_text(encoding="utf-8")
    i0 = src.index('<style data-holo3d="v1">')
    i1 = src.index("</style>", i0) + len("</style>")
    css = src[i0:i1]
    j0 = src.index('<script data-holo3d="v1">')
    j1 = src.index("</script>", j0) + len("</script>")
    js = src[j0:j1]
    return css, js


class Holo3dContract(unittest.TestCase):

    def test_mount_present_exactly_once(self):
        src = INDEX.read_text(encoding="utf-8")
        self.assertEqual(src.count('data-holo3d="v1"'), 2)
        self.assertEqual(src.count('id="holo-fab"'), 1)
        self.assertEqual(src.count('id="holo-panel"'), 1)
        self.assertEqual(src.count('role="dialog"'), 1)
        self.assertEqual(src.count('aria-modal="true"'), 1)

    def test_feed_same_origin_estate_and_fails_closed(self):
        _, js = holo_parts()
        self.assertIn('var FEED = "/api/estate"', js)
        self.assertIn('credentials: "same-origin"', js)
        self.assertIn('cache: "no-store"', js)
        self.assertIn("failing closed", js)
        self.assertIn("Hub listing (REPORTED, not a receipt)", js)
        self.assertIn("ESTATE UNREACHABLE", js)
        self.assertIn("prefers-reduced-motion", js)
        self.assertIn('"Escape"', js)
        for forbidden in ("localStorage", "sessionStorage", "indexedDB", "WebSocket", "EventSource", "sendBeacon", "document.cookie", "eval(", "new Function", "http://", "https://"):
            self.assertNotIn(forbidden, js)

    def test_collect_nodes_handles_estate_shapes(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node unavailable")
        _, js = holo_parts()
        start = js.index("function collectNodes")
        end = js.index("function fetchFeed")
        source = js[start:end]
        harness = source + r"""
const assert = require('node:assert/strict');
const now = 1800000000000, stamp = now / 1000, owner = "org:SZLHOLDINGS";
function fixture(m=100,s=92) {
  const models=Array.from({length:m},(_,i)=>"SZLHOLDINGS/m"+i);
  const spaces=Array.from({length:s},(_,i)=>"SZLHOLDINGS/s"+i);
  const nodes=[{id:owner,kind:"organization",label:"SZLHOLDINGS"}];
  for (const [kind,labels] of [["model",models],["space",spaces]]) {
    for (const label of labels) nodes.push({id:kind+":"+label,kind,label,observed_at:stamp});
  }
  const meta={status:"REPORTED",observed_at:stamp,max_age_s:86400,pages:1};
  return {models,spaces,inventory:{public_models:{...meta,count:m},public_spaces:{...meta,count:s}},
    graph:{schema:"szl.estate-holo.catalog-graph/v1",scope:"PUBLIC_LISTING_METADATA_ONLY",
    nodes,edges:nodes.slice(1).map(n=>({source:owner,target:n.id,kind:"OBSERVED_NAMESPACE_MEMBER"}))}};
}
let p=fixture(), graph=collectNodes(p,now);
assert.equal(graph.nodes.length,193);
assert.equal(graph.edges.length,192);
assert.equal(graph.nodes.filter(n=>n.kind==="space").length,92);
assert.equal(graph.expires,now+86400000);
p=fixture(1,1);p.inventory.public_spaces.observed_at=stamp-86400;p.graph.nodes[2].observed_at=stamp-86400;
graph=collectNodes(p,now);assert.equal(graph.nodes.length,2);
assert.equal(graph.edges.length,1);
p=fixture(1,1);p.graph.edges[0].source=p.graph.nodes[2].id;
assert.equal(collectNodes(p,now).nodes.length,0);
p=fixture(1,1);p.graph.nodes[1].label="other/private";
assert.equal(collectNodes(p,now).nodes.length,0);
p=fixture(1,1);p.graph.edges.pop();assert.equal(collectNodes(p,now).nodes.length,0);
p=fixture(1,1);p.graph.nodes.push(p.graph.nodes[2]);assert.equal(collectNodes(p,now).nodes.length,0);
p=fixture(101,101);assert.equal(collectNodes(p,now).nodes.length,0);
assert.equal(collectNodes({models:["SZLHOLDINGS/a"]},now).nodes.length,0);
assert.equal(collectNodes(null,now).nodes.length,0);
console.log("typed graph tests passed");
"""
        proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
        self.assertIn("typed graph tests passed", proc.stdout)

    def test_lifecycle_and_buffer_contract_without_browser(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node unavailable")
        result = subprocess.run(
            [node, str(ROOT / "tests" / "estate_holo_lifecycle.cjs")],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr[-1500:])
        self.assertIn("distinct vertex buffers PASS", result.stdout)

    def test_css_cosmetic_and_accessible(self):
        css, _ = holo_parts()
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("forced-colors", css)
        self.assertIn("44px", css)
        self.assertNotIn("@import", css)
        self.assertNotIn("url(", css)

    def test_client_is_valid_javascript(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node unavailable")
        _, js = holo_parts()
        body = js[js.index(">") + 1: js.rindex("</script>")]
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(body)
            path = fh.name
        proc = subprocess.run([node, "--check", path], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])

    def test_page_declares_honest_disclosure(self):
        src = INDEX.read_text(encoding="utf-8")
        for marker in ("Hub listing (REPORTED, not a receipt)", "procedural", "not a measured topology", "Fails closed", "/api/estate"):
            self.assertIn(marker, src)


if __name__ == "__main__":
    unittest.main()
