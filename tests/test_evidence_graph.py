# SPDX-License-Identifier: Apache-2.0
"""The v2 contract: what a slice may say, how it is identified, and how it is queried."""
import ast
import base64
import copy
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import evidence_graph as eg

NOW = 1_800_000_000
SHA = "0123456789abcdef0123456789abcdef01234567"
HUB = "huggingface.co"


def sources(**changes):
    hub = eg.make_source("hub-models", kind="HUB_LISTING", title="Hub model listing", authority=HUB,
                         access="ANONYMOUS_PUBLIC", url="https://huggingface.co/api/models?author=SZLHOLDINGS",
                         observed_at=NOW - 100, max_age_s=3600, records=2, bytes=10, sha256="ab" * 32)
    here = eg.make_source("in-process", kind="IN_PROCESS", title="Checks made by this app", authority="this app",
                          access="IN_PROCESS", observed_at=NOW - 10)
    pack = eg.make_source("evidence-pack", kind="PACKAGED_FILE", title="Evidence pack", authority="szl-holdings/estate-holo",
                          access="PACKAGED", observed_at=NOW - 9_000, sha256="cd" * 32)
    hub.update(changes)
    return [hub, here, pack]


def rows():
    """A small graph that uses every relation family and four evidence states."""
    nodes = [
        eg.make_node("organization", "SZLHOLDINGS", authority=HUB, sources=["hub-models"]),
        eg.make_node("model", "SZLHOLDINGS/one", label="one", authority=HUB, revision=SHA, sources=["hub-models"],
                     url="https://huggingface.co/SZLHOLDINGS/one", locator="id=SZLHOLDINGS/one",
                     attributes={"pipeline": "text-generation", "downloads": 7, "gated": False, "tags": ["a", "b"]},
                     measures=[eg.make_measure("downloads", 7, "count", evidence="REPORTED", source="hub-models")],
                     limitations=["The card was read, not the weights."]),
        eg.make_node("model", "Qwen/base", authority=HUB, scope="EXTERNAL_REFERENCE", sources=["hub-models"]),
        eg.make_node("space", "SZLHOLDINGS/app", authority=HUB, sources=["hub-models"]),
        eg.make_node("artifact", "space/SZLHOLDINGS/app@" + SHA, authority=HUB, revision=SHA, sources=["hub-models"]),
        eg.make_node("run", "training/1", authority="szl-holdings/estate-holo", sources=["evidence-pack"]),
        eg.make_node("evaluation", "one/six", authority="szl-holdings/estate-holo", sources=["evidence-pack"],
                     measures=[eg.make_measure("pass_rate", 0.5, "fraction", evidence="REPORTED", source="evidence-pack",
                                               uncertainty={"kind": "WILSON_95", "low": 0.187616, "high": 0.812384,
                                                            "basis": "3 of 6"}),
                               eg.make_measure("speed", None, None, evidence="UNKNOWN", source="evidence-pack",
                                               reason="Not stated.")]),
        eg.make_node("artifact", "field/one", authority="this app", data_kind="SYNTHETIC", evidence="MODELED",
                     sources=["in-process"],
                     measures=[eg.make_measure("max_error", 0.01, "K", evidence="MEASURED", source="in-process")]),
        eg.make_node("receipt", "sha256/" + "ef" * 32, authority=HUB, revision="sha256:" + "ef" * 32, sources=["evidence-pack"]),
    ]
    edges = [
        eg.make_edge("lists", "organization:SZLHOLDINGS", "model:SZLHOLDINGS/one", basis="REGISTRY", sources=["hub-models"],
                     locator="id=SZLHOLDINGS/one"),
        eg.make_edge("lists", "organization:SZLHOLDINGS", "space:SZLHOLDINGS/app", basis="REGISTRY", sources=["hub-models"],
                     locator="id=SZLHOLDINGS/app"),
        eg.make_edge("declared_base_model", "model:SZLHOLDINGS/one", "model:Qwen/base", basis="CARD", sources=["hub-models"],
                     locator="/cardData/base_model", qualifiers={"hub_relation": "adapter", "base_revision": None}),
        eg.make_edge("runs_revision", "space:SZLHOLDINGS/app", "artifact:space/SZLHOLDINGS/app@" + SHA, basis="REGISTRY",
                     sources=["hub-models"], locator="/runtime/sha"),
        eg.make_edge("generated_by", "model:SZLHOLDINGS/one", "run:training/1", basis="COMPUTED", evidence="MEASURED",
                     sources=["evidence-pack", "in-process"], locator="/documents/0"),
        eg.make_edge("evaluates", "evaluation:one/six", "model:SZLHOLDINGS/one", basis="RECEIPT", sources=["evidence-pack"],
                     locator="/documents/1"),
        eg.make_edge("recorded_in", "run:training/1", "receipt:sha256/" + "ef" * 32, basis="RECEIPT", sources=["evidence-pack"],
                     locator="/documents/0"),
    ]
    return nodes, edges


def build(nodes=None, edges=None, source_rows=None, **changes):
    default_nodes, default_edges = rows()
    fields = {"id": "example", "title": "Example", "domain": "MODEL", "adapter": "example",
              "sources": sources() if source_rows is None else source_rows,
              "nodes": default_nodes if nodes is None else nodes, "edges": default_edges if edges is None else edges}
    fields.update(changes)
    return eg.Slice(**fields)


class Vocabulary(unittest.TestCase):
    def test_owner_kinds_and_families_are_present_and_closed(self):
        self.assertEqual(set(eg.NODE_KINDS), {"organization", "repository", "model", "artifact", "dataset", "kernel", "space",
                                              "run", "evaluation", "receipt"})
        self.assertEqual(list(eg.FAMILIES), ["MEMBERSHIP", "DERIVATION", "PROVENANCE", "DEPLOYMENT"])
        self.assertNotIn("INFERRED", eg.BASES)

    def test_every_relation_has_one_family_known_kinds_and_a_stated_limit(self):
        for name, rule in eg.RELATIONS.items():
            with self.subTest(relation=name):
                self.assertIn(rule.family, eg.FAMILIES)
                self.assertLessEqual(set(rule.sources) | set(rule.targets), set(eg.NODE_KINDS))
                self.assertTrue(rule.means.endswith(".") and rule.does_not_mean.endswith("."))

    def test_membership_is_never_derivation_provenance_or_deployment(self):
        family = {name: rule.family for name, rule in eg.RELATIONS.items()}
        self.assertEqual({name for name, value in family.items() if value == "MEMBERSHIP"}, {"lists", "has_revision", "has_part"})
        self.assertEqual({name for name, value in family.items() if value == "DEPLOYMENT"},
                         {"runs_revision", "linked_on_hub", "observed_connection"})

    def test_contract_is_complete_json_and_identified_by_its_content(self):
        body = eg.contract()
        self.assertEqual(json.loads(json.dumps(body)), body)
        stated = body.pop("contract_sha256")
        self.assertEqual(stated, eg.digest(eg.SCHEMA + "/contract", body))
        self.assertEqual(body["schema"], "szl.evidence-graph/v2")
        for name in ("families", "evidence", "freshness", "slice_states", "source_states", "reasons", "withheld", "excluded"):
            self.assertEqual(set(body["texts"][name]), set(body["enums"][name]), name)
        self.assertEqual([rule["relation"] for rule in body["relations"]], list(eg.RELATIONS))
        eg.contract()["enums"]["evidence"].append("CHANGED")
        self.assertNotIn("CHANGED", eg.contract()["enums"]["evidence"])

    def test_module_has_no_clock_network_file_or_optimised_away_check(self):
        tree = ast.parse((ROOT / "evidence_graph.py").read_text(encoding="utf-8"))
        names = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, {"__future__", "base64", "binascii", "hashlib", "json", "math", "re", "typing"})
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.Assert)])
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "open"])


class PlainValues(unittest.TestCase):
    def test_canonical_form_does_not_depend_on_order_and_refuses_nan(self):
        self.assertEqual(eg.canonical({"b": 1, "a": [1.5, "é"]}), b'{"a":[1.5,"\\u00e9"],"b":1}')
        with self.assertRaises(ValueError):
            eg.canonical(float("nan"))

    def test_digest_separates_domains(self):
        self.assertNotEqual(eg.digest("a", {}), eg.digest("b", {}))

    def test_text_rules(self):
        for bad in ("", "  ", "a\nb", "a\x00", "a\u202eb", "a\u2028b", "\ufeffa", "a\x9f", "a" * 301, None, 3, "\ud800"):
            self.assertFalse(eg.text_ok(bad, 300), repr(bad))
        self.assertTrue(eg.text_ok("Khipu 🪢 café", 300))
        self.assertEqual(eg.clean_text("  two\n words "), "two words")
        self.assertIsNone(eg.clean_text("x" * 301))
        self.assertIsNone(eg.clean_text(["x"]))

    def test_numbers(self):
        for bad in (True, float("inf"), float("nan"), 2 ** 53, "1", None):
            self.assertFalse(eg.number_ok(bad), repr(bad))
        self.assertTrue(eg.number_ok(-2 ** 53 + 1) and eg.number_ok(0.5))

    def test_wilson_interval_matches_published_values(self):
        # Exact values from the closed formula: 0 of 10, 5 of 10 and 10 of 10.
        self.assertEqual(eg.wilson_95(0, 10), (0.0, 0.277533))
        self.assertEqual(eg.wilson_95(5, 10), (0.236593, 0.763407))
        self.assertEqual(eg.wilson_95(10, 10), (0.722467, 1.0))
        for bad in ((1, 0), (3, 2), (-1, 2), (True, 2), (1.0, 2)):
            with self.assertRaises(ValueError):
                eg.wilson_95(*bad)

    def test_freshness_boundaries(self):
        self.assertEqual(eg.freshness(NOW - 60, 60, NOW), "FRESH")
        self.assertEqual(eg.freshness(NOW - 61, 60, NOW), "STALE")
        self.assertEqual(eg.freshness(NOW + 60, 60, NOW), "FRESH")
        self.assertEqual(eg.freshness(NOW + 61, 60, NOW), "UNKNOWN")
        self.assertEqual(eg.freshness(None, 60, NOW), "UNKNOWN")
        self.assertEqual(eg.freshness(0, None, NOW), "FRESH")
        self.assertEqual(eg.worst(["FRESH", "UNKNOWN", "STALE"]), "STALE")
        self.assertEqual(eg.worst(["FRESH", "UNKNOWN"]), "UNKNOWN")
        self.assertEqual(eg.worst([]), "UNKNOWN")


class Validation(unittest.TestCase):
    def test_the_example_is_accepted(self):
        example = build()
        self.assertEqual((len(example.nodes), len(example.edges)), (9, 7))

    def refuse(self, code, change):
        nodes, edges = copy.deepcopy(rows())
        source_rows, extra = sources(), {}
        change(nodes, edges, source_rows, extra)
        with self.assertRaises(eg.ContractError) as caught:
            build(nodes, edges, source_rows, **extra)
        self.assertEqual(caught.exception.code, code, str(caught.exception))

    def test_every_node_rule_can_fail(self):
        def node(index, **fields):
            return lambda n, e, s, x: n[index].update(fields)

        def identity(**fields):
            return lambda n, e, s, x: n[1]["identity"].update(fields)

        def measure(index, position, **fields):
            return lambda n, e, s, x: n[index]["measures"][position].update(fields)
        cases = [
            ("NODE_ID", node(1, id="model:")), ("NODE_ID", node(1, id="space:SZLHOLDINGS/one")), ("NODE_ID", node(1, id=5)),
            ("NODE_ID", node(1, id="model:SZLHOLDINGS/one\n")),
            ("NODE_DUPLICATE", lambda n, e, s, x: n.append(copy.deepcopy(n[1]))),
            ("NODE_DUPLICATE", lambda n, e, s, x: n.append({**copy.deepcopy(n[1]), "id": "model:SZLHOLDINGS/ONE"})),
            ("SCHEMA", node(1, extra=1)), ("SCHEMA", lambda n, e, s, x: n[1].pop("label")),
            ("SCHEMA", lambda n, e, s, x: n.append([])), ("SCHEMA", node(1, data_kind="REAL")),
            ("PRIVATE_NODE", node(1, private=False)), ("PRIVATE_NODE", node(1, scope="PRIVATE")),
            ("PRIVATE_NODE", node(1, attributes={"private": True})),
            ("TEXT", node(1, label="")), ("TEXT", node(1, label="a\u202eb")), ("TEXT", node(1, label="x" * 201)),
            ("TEXT", node(1, limitations=["line\nbreak"])), ("TEXT", node(1, attributes={"a": "x" * 301})),
            ("TEXT", node(1, locator="")), ("TEXT", identity(url="http://huggingface.co/x")),
            ("TEXT", identity(url="https://huggingface.co.example.com/x")), ("TEXT", identity(url="https://huggingface.co/x y")),
            ("TEXT", identity(url="javascript:alert(1)")),
            ("REVISION", identity(revision="main")), ("REVISION", identity(revision=SHA.upper())),
            ("REVISION", identity(revision=None)), ("REVISION", identity(revision_kind="sha256")),
            ("REVISION", identity(revision_kind=[])), ("REVISION", identity(revision=SHA[:39])),
            ("NUMBER", node(1, attributes={"a": float("inf")})), ("NUMBER", node(1, attributes={"a": 2 ** 53})),
            ("NUMBER", node(1, attributes={"a": {}})), ("SCHEMA", node(1, attributes={"Upper": 1})),
            ("SCHEMA", node(1, attributes=[])), ("LIMIT", node(1, attributes={f"k{i}": i for i in range(25)})),
            ("LIMIT", node(1, attributes={"a": ["x"] * 21})), ("LIMIT", node(1, limitations=["x"] * 13)),
            ("SOURCE_MISSING", node(1, sources=[])), ("SOURCE_MISSING", node(1, sources=["nowhere"])),
            ("SOURCE_MISSING", node(1, sources=["hub-models", "hub-models"])), ("SOURCE_MISSING", node(1, sources=[[]])),
            ("EVIDENCE", node(1, evidence="VERIFIED")), ("EVIDENCE", node(1, evidence="MEASURED")),
            ("EVIDENCE", node(1, evidence="MODELED")), ("EVIDENCE", node(7, evidence="MEASURED")),
            ("EVIDENCE", node(7, evidence="REPORTED")), ("EVIDENCE", node(7, data_kind="OBSERVED")),
            ("EVIDENCE", node(7, sources=["hub-models"])),
            ("EVIDENCE", measure(1, 0, evidence="MEASURED")), ("EVIDENCE", measure(1, 0, evidence="MODELED")),
            ("EVIDENCE", measure(1, 0, value=None)), ("EVIDENCE", measure(6, 1, value=1.0)),
            ("EVIDENCE", measure(6, 1, reason=None)), ("SOURCE_MISSING", measure(1, 0, source="nowhere")),
            ("NUMBER", measure(1, 0, value=float("nan"))), ("NUMBER", measure(1, 0, value=True)),
            ("TEXT", measure(1, 0, value="")), ("SCHEMA", measure(1, 0, note="x")),
            ("NUMBER", measure(6, 0, value=0.9)),
            ("SCHEMA", measure(6, 0, uncertainty={"kind": "GUESS", "low": 0, "high": 1, "basis": "x"})),
            ("SCHEMA", lambda n, e, s, x: n[1]["measures"].append(copy.deepcopy(n[1]["measures"][0]))),
            ("LIMIT", node(1, measures=[{}] * 25)),
        ]
        for i, (code, change) in enumerate(cases):
            with self.subTest(case=i, code=code):
                self.refuse(code, change)

    def test_every_edge_rule_can_fail(self):
        def edge(index, **fields):
            return lambda n, e, s, x: e[index].update(fields)

        def remade(relation, source, target):
            return lambda n, e, s, x: e.append(eg.make_edge(relation, source, target, basis="REGISTRY", sources=["hub-models"],
                                                            locator="x"))
        cases = [
            ("EDGE_RELATION", edge(0, relation="depends_on")), ("EDGE_RELATION", edge(0, relation=[])),
            ("EDGE_FAMILY", edge(0, family="DERIVATION")), ("EDGE_FAMILY", edge(2, family="MEMBERSHIP")),
            ("EDGE_DANGLING", edge(0, target="model:SZLHOLDINGS/gone")), ("EDGE_DANGLING", edge(0, source=None)),
            ("EDGE_DUPLICATE", lambda n, e, s, x: e.append(copy.deepcopy(e[0]))),
            ("EDGE_SELF", remade("declared_base_model", "model:Qwen/base", "model:Qwen/base")),
            ("EDGE_KINDS", remade("lists", "model:SZLHOLDINGS/one", "space:SZLHOLDINGS/app")),
            ("EDGE_KINDS", remade("runs_revision", "space:SZLHOLDINGS/app", "model:Qwen/base")),
            ("SCHEMA", edge(0, id="0" * 16)), ("SCHEMA", edge(0, basis="INFERRED")), ("SCHEMA", edge(0, weight=1)),
            ("PRIVATE_NODE", edge(0, private=True)), ("PRIVATE_NODE", edge(0, qualifiers={"private": 1})),
            ("SOURCE_MISSING", edge(0, sources=[])), ("TEXT", edge(0, locator=None)),
            ("EVIDENCE", edge(0, evidence="MEASURED")), ("EVIDENCE", edge(4, sources=["evidence-pack"])),
            ("EVIDENCE", edge(4, basis="RECEIPT")), ("EVIDENCE", edge(0, evidence="MODELED")),
            ("EVIDENCE", edge(0, evidence="UNKNOWN")),
        ]
        for i, (code, change) in enumerate(cases):
            with self.subTest(case=i, code=code):
                self.refuse(code, change)
        nodes, edges = copy.deepcopy(rows())
        edges[0].update(evidence="UNKNOWN", qualifiers={"conflict": "Two records disagree."})
        build(nodes, edges)

    def test_every_source_and_slice_rule_can_fail(self):
        def source(**fields):
            return lambda n, e, s, x: s[0].update(fields)

        def extra(**fields):
            return lambda n, e, s, x: x.update(fields)
        gone = {"status": "UNAVAILABLE", "reason": "TIMEOUT", "observed_at": None, "records": None, "bytes": None, "sha256": None}
        layer = {"id": "all", "title": "All", "relations": ["lists"]}
        cases = [
            ("SCHEMA", source(id="Hub")), ("SCHEMA", source(kind="SCRAPE")), ("SCHEMA", source(access="IN_PROCESS")),
            ("SCHEMA", source(status="HELD")), ("SCHEMA", source(status="HELD", reason="SLOW")), ("SCHEMA", source(reason="TIMEOUT")),
            ("SCHEMA", source(observed_at=None)), ("SCHEMA", source(status="UNAVAILABLE", reason="TIMEOUT")),
            ("SOURCE_MISSING", source(**gone)), ("NUMBER", source(bytes=-1)), ("NUMBER", source(observed_at=1.5)),
            ("REVISION", source(sha256="zz")), ("TEXT", source(url="https://example.com/x")),
            ("SCHEMA", lambda n, e, s, x: s.append(dict(s[0]))),
            ("SCHEMA", extra(id="Bad Id")), ("SCHEMA", extra(domain="FINANCE")), ("SCHEMA", extra(adapter="no-dash")),
            ("TEXT", extra(title="")), ("SCHEMA", extra(status="PARTIAL")), ("SCHEMA", extra(reason="TIMEOUT")),
            ("SCHEMA", extra(status="NOT_LOADED", reason="TIMEOUT")), ("SCHEMA", extra(status="UNAVAILABLE", reason="TIMEOUT")),
            ("SCHEMA", extra(excluded={"secret_names": 1})), ("NUMBER", extra(excluded={"malformed_fields": -1})),
            ("SCHEMA", extra(withheld=["SOMETHING"])),
            ("SCHEMA", extra(layers=[layer, layer])), ("EDGE_RELATION", extra(layers=[{**layer, "relations": ["owns"]}])),
            ("EDGE_RELATION", extra(layers=[layer, {**layer, "id": "two"}])), ("LIMIT", extra(layers=[layer] * 9)),
        ]
        for i, (code, change) in enumerate(cases):
            with self.subTest(case=i, code=code):
                self.refuse(code, change)

    def test_limits_hold_at_the_boundary(self):
        def models(count):
            return [eg.make_node("model", f"SZLHOLDINGS/m{i}", authority=HUB, sources=["hub-models"]) for i in range(count)]
        self.assertEqual(len(build(models(10_000), []).nodes), 10_000)
        with self.assertRaises(eg.ContractError) as caught:
            build(models(10_001), [])
        self.assertEqual(caught.exception.code, "LIMIT")

    def test_unknown_relation_cannot_be_built(self):
        with self.assertRaises(eg.ContractError):
            eg.make_edge("similar_name", "model:a", "model:b", basis="REGISTRY", sources=["hub-models"], locator="x")


class Identity(unittest.TestCase):
    def test_order_and_time_do_not_change_the_revision_but_facts_do(self):
        first = build()
        nodes, edges = rows()
        later = sources(observed_at=NOW + 500)
        self.assertEqual(first.revision, build(nodes[::-1], edges[::-1], later).revision)
        self.assertRegex(first.revision, r"^sha256:[0-9a-f]{64}$")
        nodes, edges = rows()
        nodes[1]["attributes"]["downloads"] = 8
        self.assertNotEqual(first.revision, build(nodes, edges).revision)
        self.assertNotEqual(first.revision, build(id="other").revision)

    def test_rows_are_in_contract_order(self):
        example = build()
        kinds = [row["kind"] for row in example.nodes]
        self.assertEqual(kinds, sorted(kinds, key=list(eg.NODE_KINDS).index))
        families = [row["family"] for row in example.edges]
        self.assertEqual(families, sorted(families, key=list(eg.FAMILIES).index))

    def test_an_unread_slice_states_no_numbers(self):
        header = eg.unread_header("x", "X", "MODEL", "x")
        self.assertEqual((header["status"], header["counts"], header["revision"], header["freshness"]),
                         ("NOT_LOADED", None, None, "UNKNOWN"))
        gone = eg.make_source("hub-models", kind="HUB_LISTING", title="t", authority=HUB, access="ANONYMOUS_PUBLIC",
                              status="UNAVAILABLE", reason="RATE_LIMITED")
        empty = build([], [], [gone], status="UNAVAILABLE", reason="RATE_LIMITED")
        header = empty.header(NOW)
        self.assertEqual((header["counts"], header["revision"], header["observed_at"], header["freshness"]),
                         (None, None, None, "UNKNOWN"))
        self.assertEqual(empty.nodes_page(NOW)["nodes"], [])
        self.assertEqual(empty.health(NOW)["state"], "UNAVAILABLE")


class Times(unittest.TestCase):
    def test_a_row_is_as_fresh_as_its_worst_source(self):
        example = build()
        late = NOW - 100 + 3601
        self.assertEqual(example.header(NOW)["freshness"], "FRESH")
        self.assertEqual(example.header(late)["freshness"], "STALE")
        states = {row["id"]: row["freshness"] for row in example.nodes_page(late)["nodes"]}
        self.assertEqual(states["model:SZLHOLDINGS/one"], "STALE")
        self.assertEqual(states["run:training/1"], "FRESH")
        self.assertEqual(example.next_transition(NOW), late)
        self.assertIsNone(example.next_transition(late))

    def test_only_a_renewable_source_gives_an_expiry(self):
        example = build()
        self.assertEqual(example.header(NOW)["expires_at"], NOW - 100 + 3600)
        self.assertEqual(example.header(NOW)["observed_at"], NOW - 9_000)
        nodes = [eg.make_node("run", "old/1", authority="x", sources=["pin"])]
        pin = eg.make_source("pin", kind="PINNED_RECORD", title="t", authority="x", access="PACKAGED", observed_at=5, max_age_s=10)
        header = build(nodes, [], [pin]).header(NOW)
        self.assertEqual((header["freshness"], header["expires_at"]), ("STALE", None))

    def test_health_describes_evidence_and_never_readiness(self):
        example = build()
        health = example.health(NOW)
        self.assertEqual(health["state"], "OK")
        self.assertEqual(sum(health["counts"]["kind"].values()), 9)
        self.assertEqual(health["counts"]["evidence"]["MODELED"], 1)
        self.assertEqual(sum(health["counts"]["family"].values()), 7)
        self.assertEqual(example.health(NOW + 90_000)["state"], "DEGRADED")
        self.assertEqual(build(source_rows=sources(status="HELD", reason="TIMEOUT")).health(NOW)["state"], "DEGRADED")
        self.assertEqual(build(status="PARTIAL", reason="TIMEOUT").health(NOW)["state"], "DEGRADED")
        self.assertNotIn("READY", json.dumps(eg.contract()))


class Queries(unittest.TestCase):
    def setUp(self):
        self.example = build()

    def pages(self, method, limit, **options):
        found, cursor, count = [], None, 0
        while True:
            body = getattr(self.example, method + "_page")(NOW, limit=limit, cursor=cursor, **options)
            found += body[method]
            count += 1
            cursor = body["page"]["next_cursor"]
            if cursor is None:
                return found, body["page"]["total"], count

    def test_pages_cover_everything_once_in_order(self):
        for method, rows_ in (("nodes", self.example.nodes), ("edges", self.example.edges)):
            for limit in (1, 2, 5, 1000):
                found, total, _ = self.pages(method, limit)
                self.assertEqual([row["id"] for row in found], [row["id"] for row in rows_])
                self.assertEqual(total, len(rows_))

    def test_filters_combine(self):
        def ids(**filters):
            return [row["id"] for row in self.example.nodes_page(NOW, filters=filters)["nodes"]]
        self.assertEqual(ids(kind=("model",)), ["model:Qwen/base", "model:SZLHOLDINGS/one"])
        self.assertEqual(ids(kind=("model", "space"), q="SZLHOLDINGS/"), ["space:SZLHOLDINGS/app", "model:SZLHOLDINGS/one"])
        self.assertEqual(ids(evidence=("MODELED",)), ["artifact:field/one"])
        self.assertEqual(ids(q="  QWEN "), ["model:Qwen/base"])
        self.assertEqual(ids(freshness=("STALE",)), [])
        late = self.example.nodes_page(NOW + 90_000, filters={"freshness": ("FRESH",)})["nodes"]
        self.assertEqual({row["kind"] for row in late}, {"artifact", "run", "evaluation", "receipt"})
        edges = self.example.edges_page(NOW, filters={"family": ("PROVENANCE",), "node": "model:SZLHOLDINGS/one"})["edges"]
        self.assertEqual([row["relation"] for row in edges], ["generated_by", "evaluates"])
        self.assertEqual(self.example.edges_page(NOW, filters={"relation": ("lists",)})["page"]["total"], 2)

    def test_bad_filters_and_limits_are_refused_not_ignored(self):
        for filters, parameter in (({"kind": ("models",)}, "kind"), ({"kind": ()}, "kind"), ({"kind": "model"}, "kind"),
                                   ({"q": "x" * 81}, "q"), ({"q": "a\nb"}, "q"), ({"colour": ("red",)}, None),
                                   ({"freshness": ("OLD",)}, "freshness")):
            with self.subTest(filters=filters), self.assertRaises(eg.QueryError) as caught:
                self.example.nodes_page(NOW, filters=filters)
            self.assertEqual((caught.exception.code, caught.exception.parameter), ("INVALID_PARAMETER", parameter))
        for limit in (0, 1001, True, "5", 1.0):
            with self.subTest(limit=limit), self.assertRaises(eg.QueryError):
                self.example.nodes_page(NOW, limit=limit)

    def test_cursor_is_strict(self):
        cursor = self.example.nodes_page(NOW, limit=2)["page"]["next_cursor"]
        decoded = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        self.assertEqual(set(decoded), {"k", "s", "r", "f", "t", "o"})

        def refused(code, text, method="nodes_page", now=NOW, example=None, **options):
            with self.assertRaises(eg.QueryError) as caught:
                getattr(example or self.example, method)(now, cursor=text, **options)
            self.assertEqual(caught.exception.code, code)

        def remade(**changes):
            return base64.urlsafe_b64encode(eg.canonical({**decoded, **changes})).decode().rstrip("=")
        for text in ("", "=", cursor + "=", cursor + "A", "!!", "a" * 2000, remade(o=0), remade(o=-1), remade(o=True), remade(o=1.0),
                     remade(k="edges"), remade(s="other"), remade(f="0" * 16), remade(x=1), 5,
                     base64.urlsafe_b64encode(json.dumps(decoded).encode()).decode().rstrip("=")):
            with self.subTest(text=str(text)[:40]):
                refused("CURSOR_INVALID", text)
        refused("CURSOR_INVALID", cursor, method="edges_page")
        refused("CURSOR_INVALID", cursor, filters={"kind": ("model",)})
        nodes, edges = rows()
        nodes[1]["attributes"]["downloads"] = 9
        refused("REVISION_CHANGED", cursor, example=build(nodes, edges))
        refused("REVISION_CHANGED", cursor, now=NOW + 3_600)

    def test_detail_counts_every_relationship_and_names_its_sources(self):
        body = self.example.detail(NOW, "model:SZLHOLDINGS/one")
        self.assertEqual(body["relations"]["by_family"], {"MEMBERSHIP": 1, "DERIVATION": 1, "PROVENANCE": 2, "DEPLOYMENT": 0})
        self.assertEqual((body["relations"]["total"], body["relations"]["truncated"]), (4, False))
        self.assertEqual([item["direction"] for item in body["relations"]["items"]], ["IN", "OUT", "OUT", "IN"])
        self.assertEqual({row["id"] for row in body["sources"]}, {"hub-models", "in-process", "evidence-pack"})
        for node_id, code, status in (("model:nobody", "UNKNOWN_NODE", 404), ("nonsense", "INVALID_PARAMETER", 400)):
            with self.assertRaises(eg.QueryError) as caught:
                self.example.detail(NOW, node_id)
            self.assertEqual((caught.exception.code, caught.exception.status, caught.exception.parameter), (code, status, "id"))

    def test_detail_says_when_it_is_cut_short(self):
        nodes = [eg.make_node("organization", "SZLHOLDINGS", authority=HUB, sources=["hub-models"])]
        nodes += [eg.make_node("model", f"SZLHOLDINGS/m{i:03}", authority=HUB, sources=["hub-models"]) for i in range(250)]
        edges = [eg.make_edge("lists", nodes[0]["id"], node["id"], basis="REGISTRY", sources=["hub-models"], locator="x")
                 for node in nodes[1:]]
        body = build(nodes, edges).detail(NOW, "organization:SZLHOLDINGS")["relations"]
        self.assertEqual((body["total"], body["returned"], body["truncated"], body["by_family"]["MEMBERSHIP"]), (250, 200, True, 250))

    def test_expand_is_bounded_repeatable_and_never_dangles(self):
        one = self.example.expand(NOW, "space:SZLHOLDINGS/app", depth=1)
        self.assertEqual({row["id"] for row in one["nodes"]},
                         {"space:SZLHOLDINGS/app", "organization:SZLHOLDINGS", "artifact:space/SZLHOLDINGS/app@" + SHA})
        two = self.example.expand(NOW, "space:SZLHOLDINGS/app", depth=2)
        self.assertIn("model:SZLHOLDINGS/one", {row["id"] for row in two["nodes"]})
        self.assertEqual(two, self.example.expand(NOW, "space:SZLHOLDINGS/app", depth=2))
        cut = self.example.expand(NOW, "model:SZLHOLDINGS/one", depth=2, limit=3)
        self.assertEqual((len(cut["nodes"]), cut["truncated"]), (3, True))
        self.assertGreater(cut["omitted_nodes"], 0)
        shown = {row["id"] for row in cut["nodes"]}
        self.assertTrue(all(row["source"] in shown and row["target"] in shown for row in cut["edges"]))
        only = self.example.expand(NOW, "model:SZLHOLDINGS/one", depth=2, families=("DERIVATION",))
        self.assertEqual({row["family"] for row in only["edges"]}, {"DERIVATION"})
        for options in ({"depth": 0}, {"depth": 3}, {"limit": 501}, {"families": ("KINSHIP",)}):
            with self.subTest(options=options), self.assertRaises(eg.QueryError):
                self.example.expand(NOW, "model:SZLHOLDINGS/one", **options)

    def test_served_rows_have_exactly_the_documented_keys(self):
        node = self.example.nodes_page(NOW)["nodes"][0]
        self.assertEqual(set(node), {"id", "kind", "label", "identity", "scope", "data_kind", "evidence", "observed_at", "freshness",
                                     "sources", "locator", "attributes", "measures", "limitations"})
        edge = self.example.edges_page(NOW)["edges"][0]
        self.assertEqual(set(edge), {"id", "source", "target", "family", "relation", "basis", "evidence", "observed_at", "freshness",
                                     "sources", "locator", "qualifiers"})
        source = self.example.sources(NOW)[0]
        self.assertEqual(set(source), {"id", "kind", "title", "authority", "access", "url", "status", "reason", "observed_at",
                                       "max_age_s", "expires_at", "freshness", "records", "bytes", "sha256"})
        header = self.example.header(NOW)
        self.assertEqual(set(header), {"id", "title", "domain", "adapter", "status", "reason", "revision", "observed_at", "expires_at",
                                       "freshness", "counts", "excluded", "withheld", "layers", "limitations"})
        for body in (node, edge, source, header):
            self.assertNotIn("private", json.dumps(body))

    def test_a_page_never_changes_the_slice(self):
        before = eg.canonical([list(self.example.nodes), list(self.example.edges)])
        page = self.example.nodes_page(NOW)
        page["nodes"][0]["label"] = "changed"
        self.example.detail(NOW, "model:SZLHOLDINGS/one")["node"]["evidence"] = "MEASURED"
        self.assertEqual(eg.canonical([list(self.example.nodes), list(self.example.edges)]), before)


class Patterns(unittest.TestCase):
    def test_patterns_use_only_syntax_that_browsers_read_the_same_way(self):
        for name, pattern in eg.PATTERNS.items():
            with self.subTest(pattern=name):
                self.assertNotRegex(pattern, r"\\[AZzGQE]|\(\?[Pimsx]|\\N")
                re.compile(pattern)


if __name__ == "__main__":
    unittest.main()
