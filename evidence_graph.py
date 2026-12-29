# SPDX-License-Identifier: Apache-2.0
"""SZL evidence graph v2: contract, validation, canonical form, slice index and queries.

Standard library only. No I/O and no clock reads: callers pass ``now`` as integer
UTC seconds. A slice is accepted whole or not at all, and nothing here uses
``assert``, because every check must also hold under ``python -O``.

The browser fetches ``contract()`` and validates each slice again with it, so the
vocabulary, the limits and the wording of every state have exactly one owner.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
from typing import NamedTuple

SCHEMA = "szl.evidence-graph/v2"
CONTRACT_VERSION = "2.0.0"

# Order matters: it is the order of the blocks along the cord and of every sorted list.
NODE_KINDS = {
    "organization": ("Organization", "Organizations"),
    "repository": ("Repository", "Repositories"),
    "space": ("Space", "Spaces"),
    "artifact": ("Artifact", "Artifacts"),
    "kernel": ("Kernel", "Kernels"),
    "model": ("Model", "Models"),
    "dataset": ("Dataset", "Datasets"),
    "run": ("Run", "Runs"),
    "evaluation": ("Evaluation", "Evaluations"),
    "receipt": ("Receipt", "Receipts"),
}
FAMILIES = {
    "MEMBERSHIP": "One record contains or lists the other.",
    "DERIVATION": "One record was made from the other.",
    "PROVENANCE": "One record says where the other came from or how it was produced.",
    "DEPLOYMENT": "What a hosting service reports about something that runs.",
}
EVIDENCE = {
    "MEASURED": "This app computed or checked it, and can repeat it.",
    "MODELED": "This app computed it from a stated model. It describes no real thing.",
    "REPORTED": "A named source states it. This app has not checked it.",
    "UNKNOWN": "Not established.",
    "UNAVAILABLE": "The source could not be read.",
}
FRESHNESS = {
    "FRESH": "The source was read inside its stated time window. This says nothing about the age of the result.",
    "STALE": "The source was last read longer ago than its stated time window.",
    "UNKNOWN": "There is no trustworthy reading time.",
}
BASES = {
    "REGISTRY": "The registry states this relationship.",
    "CARD": "The record's own public card states it.",
    "RECEIPT": "A published receipt or manifest states it.",
    "COMPUTED": "This app compared the two values itself.",
    "OBSERVER": "This app recorded it while doing its own work.",
}
SCOPES = {
    "PUBLIC": "In a public listing or file that this app read.",
    "EXTERNAL_REFERENCE": "Named by a public record. Not looked up in a listing.",
}
DATA_KINDS = {
    "OBSERVED": "About something that exists.",
    "SYNTHETIC": "Generated for reference. Nothing was measured.",
}
SLICE_STATES = {
    "AVAILABLE": "Every source was read.",
    "PARTIAL": "One or more sources could not be read. What is shown is incomplete.",
    "UNAVAILABLE": "Nothing can be shown, because a required source could not be read.",
    "NOT_LOADED": "Not read yet.",
}
SOURCE_STATES = {
    "OK": "Read successfully.",
    "HELD": "The last read failed. The last good copy is shown.",
    "UNAVAILABLE": "Could not be read, and there is no earlier copy.",
}
SOURCE_KINDS = ("HUB_LISTING", "HUB_DETAIL", "DATASET_VIEWER", "PACKAGED_FILE", "PINNED_RECORD", "IN_PROCESS")
RENEWABLE_SOURCE_KINDS = ("HUB_LISTING", "HUB_DETAIL", "DATASET_VIEWER", "IN_PROCESS")
SOURCE_ACCESS = ("ANONYMOUS_PUBLIC", "PACKAGED", "IN_PROCESS")
REASONS = {
    "RATE_LIMITED": "The source limits how often it can be read.",
    "TIMEOUT": "The source did not answer in time.",
    "UPSTREAM_ERROR": "The source answered with an error.",
    "INVALID_RESPONSE": "The answer did not have the expected form, so none of it was used.",
    "PRIVATE_ROW": "The answer contained a record not marked public, so none of it was used.",
    "EXPIRED": "The last good copy is too old to show.",
    "LIMIT": "The answer was larger than this app accepts.",
    "INTERNAL": "This app could not build the view.",
}
DOMAINS = ("ESTATE", "MODEL", "DATASET", "KERNEL", "SCIENTIFIC", "INFRASTRUCTURE", "BUSINESS", "EVIDENCE")
UNCERTAINTY_KINDS = {"WILSON_95": "95% Wilson score interval for a proportion."}
EXCLUDED = {
    "malformed_targets": "names that are not valid repository ids",
    "malformed_fields": "fields that were missing, too long or of the wrong type",
    "name_match_bindings": "source links that rest only on a similar name",
    "unread_records": "records that could not be read this time",
    "unused_documents": "published files in a form this app does not use",
}
# Reported without a number: a changing count would reveal private work.
WITHHELD = {
    "UNLISTED_TARGETS": "Some records name SZLHOLDINGS repositories that are not in the current public listing. They are left out.",
    "UNCHECKED_TARGETS": "Some records name repositories that could not be confirmed as public. They are left out.",
    "NON_PUBLIC_RECORDS": "Some records are not marked public. They are left out.",
}
LINK_HOSTS = ("huggingface.co", "github.com", "datasets-server.huggingface.co")


class Relation(NamedTuple):
    family: str
    sources: tuple
    targets: tuple
    prov: str | None
    prov_subject: str | None
    means: str
    does_not_mean: str


_LISTED = ("repository", "space", "kernel", "model", "dataset")
# MEMBERSHIP points from container to member, as v1 does. DERIVATION and PROVENANCE point from
# the later thing to the earlier one, except recorded_in, which points from a thing to its record.
RELATIONS = {
    "lists": Relation("MEMBERSHIP", ("organization",), _LISTED, "hadMember", "the registry listing",
                      "The registry lists it under this namespace.", "Who made it, or where it came from."),
    "has_revision": Relation("MEMBERSHIP", _LISTED, ("artifact",), "specializationOf", None,
                             "This exact revision belongs to that repository.", "That it is the current or the running one."),
    "has_part": Relation("MEMBERSHIP", ("artifact", "kernel", "dataset"), ("artifact", "receipt"), "hadMember", None,
                         "This file, configuration, split, variant or subset is inside it.", "That the part was tested."),
    "declared_base_model": Relation("DERIVATION", ("model",), ("model",), "wasDerivedFrom", None,
                                    "The model's public record names this base model.", "That the weights were compared."),
    "declared_training_dataset": Relation("DERIVATION", ("model",), ("dataset",), "wasDerivedFrom", None,
                                          "The model card names this dataset.", "That all of it, or this revision of it, was used."),
    "revision_of": Relation("DERIVATION", ("artifact",), ("artifact",), "wasRevisionOf", None,
                            "This revision follows that one in the same repository.", "That the data changed."),
    "declared_source": Relation("PROVENANCE", ("space", "kernel", "model", "dataset", "evaluation", "artifact"),
                                ("repository",), "wasDerivedFrom", None,
                                "A public record names this source repository.", "That the published files match the repository."),
    "generated_by": Relation("PROVENANCE", ("model", "artifact", "evaluation", "receipt"), ("run",), "wasGeneratedBy", None,
                             "The record of that run names this as its output.", "That the run was repeated, or that its output is correct."),
    "used": Relation("PROVENANCE", ("run",), ("artifact", "dataset", "model", "kernel", "repository"), "used", None,
                     "The record of the run names this as an input.", "That all of it was used."),
    "evaluates": Relation("PROVENANCE", ("evaluation",), ("artifact", "model", "kernel", "dataset"), "wasDerivedFrom", None,
                          "The result is about this subject.", "That the result was reproduced."),
    "evaluated_on": Relation("PROVENANCE", ("evaluation",), ("dataset",), "wasDerivedFrom", None,
                             "The result names this dataset by its exact id.",
                             "That the whole dataset was used, or that the model had not seen it."),
    "recorded_in": Relation("PROVENANCE", ("run", "evaluation", "artifact", "dataset"), ("receipt", "artifact"), None, None,
                            "This record is named as the place where the value is kept.", "That the record is signed or correct."),
    "runs_revision": Relation("DEPLOYMENT", ("space",), ("artifact",), "used", "the Space's running container",
                              "The Hub reports this revision as the running one.", "That the running files were checked."),
    "linked_on_hub": Relation("DEPLOYMENT", ("space",), ("model", "dataset"), None, None,
                              "The Hub shows a link between them. The link says whether a card or the Hub's own detection put it there.",
                              "That the Space needs it, loads it or runs it."),
    "observed_connection": Relation("DEPLOYMENT", ("run",), ("organization",), "wasAssociatedWith", None,
                                    "This app sent requests to that public service and recorded the answers.",
                                    "That anything else connects to it."),
}

LIMITS = {
    "nodes": 10_000, "edges": 40_000, "sources": 64, "layers": 8, "attributes": 24, "measures": 24, "limitations": 12,
    "list_items": 20, "label": 200, "name": 256, "url": 1_000, "unit": 40, "measure_name": 100, "text": 300,
    "locator": 200, "query": 80, "page": 1_000, "page_default": 200, "expand_nodes": 500, "expand_default": 200,
    "expand_depth": 2, "detail_edges": 200, "integer": 2 ** 53 - 1,
}
# Written so that Python's re and a browser's RegExp with the u flag read them the same way.
PATTERNS = {
    "node_id": "^(" + "|".join(NODE_KINDS) + "):[A-Za-z0-9][A-Za-z0-9._@/:+-]{0,255}$",
    "source_id": "^[a-z][a-z0-9_-]{0,63}$",
    "slice_id": "^[a-z][a-z0-9-]{0,47}(/[A-Za-z0-9][A-Za-z0-9._/-]{0,199})?$",
    "key": "^[a-z][a-z0-9_]{0,47}$",
    "edge_id": "^[0-9a-f]{16}$",
    "git_revision": "^[0-9a-f]{40}$",
    "sha256_revision": "^sha256:[0-9a-f]{64}$",
    "sha256": "^[0-9a-f]{64}$",
    "url": "^https://(" + "|".join(h.replace(".", "\\.") for h in LINK_HOSTS) + ")/[A-Za-z0-9._~:/?#@!$&()*+,;=%-]*$",
    # Control characters and characters that can reorder or hide text on screen.
    "forbidden_text": "[\\u0000-\\u001f\\u007f-\\u009f\\u2028\\u2029\\u202a-\\u202e\\u2066-\\u2069\\ufeff]",
}
_RE = {name: re.compile(pattern) for name, pattern in PATTERNS.items()}
_FORBIDDEN = re.compile(PATTERNS["forbidden_text"] + "|[\\ud800-\\udfff]")
_KIND_ORDER = {kind: i for i, kind in enumerate(NODE_KINDS)}
_FAMILY_ORDER = {family: i for i, family in enumerate(FAMILIES)}
_RELATION_ORDER = {relation: i for i, relation in enumerate(RELATIONS)}
_WORST = {"FRESH": 0, "UNKNOWN": 1, "STALE": 2}
_NO_VALUE = ("UNKNOWN", "UNAVAILABLE")
_FUTURE_TOLERANCE_S = 60

_SOURCE_KEYS = frozenset(("id", "kind", "title", "authority", "access", "url", "status", "reason", "observed_at",
                          "max_age_s", "records", "bytes", "sha256"))
_NODE_KEYS = frozenset(("id", "kind", "label", "identity", "scope", "data_kind", "evidence", "sources", "locator",
                        "attributes", "measures", "limitations"))
_IDENTITY_KEYS = frozenset(("authority", "name", "revision", "revision_kind", "url"))
_MEASURE_KEYS = frozenset(("name", "value", "unit", "evidence", "source", "locator", "uncertainty", "reason"))
_UNCERTAINTY_KEYS = frozenset(("kind", "low", "high", "basis"))
_EDGE_KEYS = frozenset(("id", "source", "target", "family", "relation", "basis", "evidence", "sources", "locator",
                        "qualifiers"))
_LAYER_KEYS = frozenset(("id", "title", "relations"))


class ContractError(ValueError):
    """Data that breaks the contract. The detail is for tests and must never reach a response."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


class QueryError(ValueError):
    """A request that cannot be answered. ``parameter`` is a documented name or None."""

    def __init__(self, code, status, parameter=None, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.status, self.parameter, self.detail = code, status, parameter, detail


# --- plain values -------------------------------------------------------------------------------

def canonical(value):
    """One byte string per value: sorted keys, no spaces, ASCII, finite numbers only."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(domain, value):
    """SHA-256 with a domain label, so digests of different things can never be confused."""
    return "sha256:" + hashlib.sha256(domain.encode("utf-8") + b"\0" + canonical(value)).hexdigest()


def text_ok(value, limit):
    """Non-empty text inside the limit without control, reordering or hidden characters."""
    return isinstance(value, str) and 0 < len(value) <= limit and not value.isspace() and not _FORBIDDEN.search(value)


def clean_text(value, limit=LIMITS["text"]):
    """Collapse white space. Return None when the text is unusable; never cut it short."""
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    return value if text_ok(value, limit) else None


def number_ok(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return -LIMITS["integer"] <= value <= LIMITS["integer"]
    return isinstance(value, float) and math.isfinite(value)


def id_ok(kind, name):
    """Whether ``kind:name`` can be a node id. Adapters ask before they build a node."""
    return kind in NODE_KINDS and isinstance(name, str) and _RE["node_id"].fullmatch(f"{kind}:{name}") is not None


def wilson_95(successes, total):
    """95% Wilson score interval for a proportion, rounded to six decimals."""
    if (isinstance(successes, bool) or isinstance(total, bool) or not isinstance(successes, int)
            or not isinstance(total, int) or total < 1 or not 0 <= successes <= total):
        raise ValueError("invalid counts")
    z = 1.959963984540054
    share, square = successes / total, z * z
    centre = (share + square / (2 * total)) / (1 + square / total)
    half = z / (1 + square / total) * math.sqrt(share * (1 - share) / total + square / (4 * total * total))
    return round(max(0.0, centre - half), 6), round(min(1.0, centre + half), 6)


def freshness(observed_at, max_age_s, now):
    if observed_at is None or observed_at > now + _FUTURE_TOLERANCE_S:
        return "UNKNOWN"
    return "FRESH" if max_age_s is None or now - observed_at <= max_age_s else "STALE"


def worst(states):
    return max(states, key=_WORST.__getitem__, default="UNKNOWN")


# --- builders -----------------------------------------------------------------------------------

def make_source(id, *, kind, title, authority, access, url=None, status="OK", reason=None, observed_at=None,
                max_age_s=None, records=None, bytes=None, sha256=None):
    return {"id": id, "kind": kind, "title": title, "authority": authority, "access": access, "url": url,
            "status": status, "reason": reason, "observed_at": observed_at, "max_age_s": max_age_s,
            "records": records, "bytes": bytes, "sha256": sha256}


def make_measure(name, value, unit, *, evidence, source, locator=None, uncertainty=None, reason=None):
    return {"name": name, "value": value, "unit": unit, "evidence": evidence, "source": source, "locator": locator,
            "uncertainty": uncertainty, "reason": reason}


def make_node(kind, name, *, label=None, authority, revision=None, url=None, scope="PUBLIC", data_kind="OBSERVED",
              evidence="REPORTED", sources, locator=None, attributes=None, measures=(), limitations=()):
    revision_kind = None
    if revision is not None:
        revision_kind = "sha256" if str(revision).startswith("sha256:") else "git-commit"
    return {"id": f"{kind}:{name}", "kind": kind, "label": name if label is None else label,
            "identity": {"authority": authority, "name": name, "revision": revision, "revision_kind": revision_kind,
                         "url": url},
            "scope": scope, "data_kind": data_kind, "evidence": evidence, "sources": list(sources), "locator": locator,
            "attributes": dict(attributes or {}), "measures": list(measures), "limitations": list(limitations)}


def edge_id(relation, source, target):
    return hashlib.sha256("\0".join((source, relation, target)).encode("utf-8")).hexdigest()[:16]


def make_edge(relation, source, target, *, basis, sources, locator, evidence="REPORTED", qualifiers=None):
    if relation not in RELATIONS:
        raise ContractError("EDGE_RELATION", str(relation))
    return {"id": edge_id(relation, source, target), "source": source, "target": target,
            "family": RELATIONS[relation].family, "relation": relation, "basis": basis, "evidence": evidence,
            "sources": list(sources), "locator": locator, "qualifiers": dict(qualifiers or {})}


# --- validation ---------------------------------------------------------------------------------

def _fail(code, detail=""):
    raise ContractError(code, detail)


def _keys(row, expected, what):
    if not isinstance(row, dict):
        _fail("SCHEMA", f"{what} is not an object")
    if row.keys() != expected:
        _fail("PRIVATE_NODE" if "private" in row else "SCHEMA", f"{what} keys {sorted(map(str, row.keys() ^ expected))}")


def _text(value, limit, what, optional=False):
    if value is None and optional:
        return
    if not text_ok(value, limit):
        _fail("TEXT", what)


def _member(value, allowed, code, what):
    if not isinstance(value, str) or value not in allowed:
        _fail(code, what)


def _whole(value, what, optional=True):
    if value is None and optional:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= LIMITS["integer"]:
        _fail("NUMBER", what)


def _url(value, what):
    if value is not None and (not isinstance(value, str) or len(value) > LIMITS["url"] or not _RE["url"].fullmatch(value)):
        _fail("TEXT", what)


def _texts(rows, what):
    if not isinstance(rows, list) or len(rows) > LIMITS["limitations"]:
        _fail("LIMIT", what)
    for row in rows:
        _text(row, LIMITS["text"], what)


def _facts(row, what):
    """Attributes and qualifiers: small, flat and typed."""
    if not isinstance(row, dict):
        _fail("SCHEMA", what)
    if len(row) > LIMITS["attributes"]:
        _fail("LIMIT", what)
    for key, value in row.items():
        if key == "private":
            _fail("PRIVATE_NODE", what)
        if not isinstance(key, str) or not _RE["key"].fullmatch(key):
            _fail("SCHEMA", f"{what} key")
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, str):
            _text(value, LIMITS["text"], f"{what}.{key}")
        elif isinstance(value, list):
            if len(value) > LIMITS["list_items"]:
                _fail("LIMIT", f"{what}.{key}")
            for item in value:
                _text(item, LIMITS["text"], f"{what}.{key}")
        elif not number_ok(value):
            _fail("NUMBER", f"{what}.{key}")


def _check_source(row):
    _keys(row, _SOURCE_KEYS, "source")
    if not isinstance(row["id"], str) or not _RE["source_id"].fullmatch(row["id"]):
        _fail("SCHEMA", "source id")
    what = "source " + row["id"]
    _member(row["kind"], SOURCE_KINDS, "SCHEMA", what)
    _member(row["access"], SOURCE_ACCESS, "SCHEMA", what)
    _member(row["status"], SOURCE_STATES, "SCHEMA", what)
    if (row["kind"] == "IN_PROCESS") != (row["access"] == "IN_PROCESS"):
        _fail("SCHEMA", what + " access")
    _text(row["title"], LIMITS["label"], what)
    _text(row["authority"], LIMITS["label"], what)
    _url(row["url"], what)
    for key in ("observed_at", "max_age_s", "records", "bytes"):
        _whole(row[key], f"{what} {key}")
    if row["sha256"] is not None and (not isinstance(row["sha256"], str) or not _RE["sha256"].fullmatch(row["sha256"])):
        _fail("REVISION", what)
    if (row["reason"] is None) != (row["status"] == "OK"):
        _fail("SCHEMA", what + " reason")
    if row["reason"] is not None:
        _member(row["reason"], REASONS, "SCHEMA", what + " reason")
    if row["status"] == "UNAVAILABLE":
        if any(row[key] is not None for key in ("observed_at", "records", "bytes", "sha256")):
            _fail("SCHEMA", what + " has no copy")
    elif row["observed_at"] is None:
        _fail("SCHEMA", what + " has no time")


def _check_named(names, known, what):
    if not isinstance(names, list) or not names or any(not isinstance(name, str) or name not in known for name in names):
        _fail("SOURCE_MISSING", what)
    if len(set(names)) != len(names):
        _fail("SOURCE_MISSING", what + " repeats a source")


def _check_measure(row, node, known):
    what = node["id"]
    _keys(row, _MEASURE_KEYS, "measure")
    _text(row["name"], LIMITS["measure_name"], what)
    _text(row["unit"], LIMITS["unit"], what, optional=True)
    _text(row["reason"], LIMITS["text"], what, optional=True)
    _text(row["locator"], LIMITS["locator"], what, optional=True)
    _member(row["evidence"], EVIDENCE, "EVIDENCE", what)
    _check_named([row["source"]], known, what)
    value = row["value"]
    if (value is None) != (row["evidence"] in _NO_VALUE):
        _fail("EVIDENCE", what + " value")
    if value is None:
        if row["reason"] is None:
            _fail("EVIDENCE", what + " reason")
    elif isinstance(value, str):
        _text(value, LIMITS["text"], what)
    elif not number_ok(value):
        _fail("NUMBER", what)
    if row["evidence"] in ("MEASURED", "MODELED") and known[row["source"]] != "IN_PROCESS":
        _fail("EVIDENCE", what + " was not computed here")
    if row["evidence"] == "MODELED" and node["data_kind"] != "SYNTHETIC":
        _fail("EVIDENCE", what + " is not synthetic")
    band = row["uncertainty"]
    if band is not None:
        _keys(band, _UNCERTAINTY_KEYS, "uncertainty")
        _member(band["kind"], UNCERTAINTY_KINDS, "SCHEMA", what)
        _text(band["basis"], LIMITS["text"], what)
        low, high = band["low"], band["high"]
        if not number_ok(low) or not number_ok(high) or not number_ok(value) or not low <= value <= high:
            _fail("NUMBER", what + " interval")


def _check_node(row, known):
    _keys(row, _NODE_KEYS, "node")
    node = row["id"]
    if not isinstance(node, str) or not _RE["node_id"].fullmatch(node) or node.partition(":")[0] != row["kind"]:
        _fail("NODE_ID", str(node)[:80])
    identity = row["identity"]
    _keys(identity, _IDENTITY_KEYS, "identity")
    _text(row["label"], LIMITS["label"], node)
    _text(identity["authority"], LIMITS["label"], node)
    _text(identity["name"], LIMITS["name"], node)
    _url(identity["url"], node)
    revision, revision_kind = identity["revision"], identity["revision_kind"]
    if revision is None:
        if revision_kind is not None:
            _fail("REVISION", node)
    else:
        pattern = {"git-commit": "git_revision", "sha256": "sha256_revision"}.get(str(revision_kind))
        if pattern is None or not isinstance(revision, str) or not _RE[pattern].fullmatch(revision):
            _fail("REVISION", node)
    if not isinstance(row["scope"], str) or row["scope"] not in SCOPES:
        _fail("PRIVATE_NODE", node)
    _member(row["data_kind"], DATA_KINDS, "SCHEMA", node)
    _member(row["evidence"], EVIDENCE, "EVIDENCE", node)
    _check_named(row["sources"], known, node)
    _text(row["locator"], LIMITS["locator"], node, optional=True)
    in_process = any(known[name] == "IN_PROCESS" for name in row["sources"])
    if row["evidence"] in ("MEASURED", "MODELED") and not in_process:
        _fail("EVIDENCE", node + " was not computed here")
    # A generated value must never carry the mark of a measurement, and only it may carry MODELED.
    if row["data_kind"] == "SYNTHETIC" and row["evidence"] not in ("MODELED", "UNKNOWN"):
        _fail("EVIDENCE", node + " is synthetic")
    if row["evidence"] == "MODELED" and row["data_kind"] != "SYNTHETIC":
        _fail("EVIDENCE", node + " is not synthetic")
    _facts(row["attributes"], node)
    _texts(row["limitations"], node)
    measures = row["measures"]
    if not isinstance(measures, list) or len(measures) > LIMITS["measures"]:
        _fail("LIMIT", node)
    names = set()
    for measure in measures:
        _check_measure(measure, row, known)
        if measure["name"] in names:
            _fail("SCHEMA", node + " repeats a measure")
        names.add(measure["name"])


def _check_edge(row, kinds, known):
    _keys(row, _EDGE_KEYS, "edge")
    source, target = row["source"], row["target"]
    rule = RELATIONS.get(row["relation"]) if isinstance(row["relation"], str) else None
    if rule is None:
        _fail("EDGE_RELATION", str(row["relation"])[:80])
    what = f"{source} {row['relation']} {target}"
    if row["family"] != rule.family:
        _fail("EDGE_FAMILY", what)
    if not isinstance(source, str) or not isinstance(target, str) or source not in kinds or target not in kinds:
        _fail("EDGE_DANGLING", what)
    if source == target:
        _fail("EDGE_SELF", what)
    if kinds[source] not in rule.sources or kinds[target] not in rule.targets:
        _fail("EDGE_KINDS", what)
    if row["id"] != edge_id(row["relation"], source, target):
        _fail("SCHEMA", what + " id")
    _member(row["basis"], BASES, "SCHEMA", what)
    _member(row["evidence"], ("MEASURED", "REPORTED", "UNKNOWN"), "EVIDENCE", what)
    _check_named(row["sources"], known, what)
    _text(row["locator"], LIMITS["locator"], what)
    _facts(row["qualifiers"], what)
    measured_here = row["basis"] in ("COMPUTED", "OBSERVER") and any(known[name] == "IN_PROCESS" for name in row["sources"])
    if row["evidence"] == "MEASURED" and not measured_here:
        _fail("EVIDENCE", what + " was not computed here")
    if row["evidence"] == "UNKNOWN" and not row["qualifiers"].get("conflict"):
        _fail("EVIDENCE", what + " has no stated conflict")


def _check_layers(layers):
    if not isinstance(layers, list) or len(layers) > LIMITS["layers"]:
        _fail("LIMIT", "layers")
    ids, relations = set(), set()
    for layer in layers:
        _keys(layer, _LAYER_KEYS, "layer")
        if not isinstance(layer["id"], str) or not _RE["key"].fullmatch(layer["id"]) or layer["id"] in ids:
            _fail("SCHEMA", "layer id")
        ids.add(layer["id"])
        _text(layer["title"], LIMITS["label"], "layer")
        if not isinstance(layer["relations"], list) or not layer["relations"]:
            _fail("SCHEMA", "layer relations")
        for relation in layer["relations"]:
            if not isinstance(relation, str) or relation not in RELATIONS or relation in relations:
                _fail("EDGE_RELATION", "layer relations")
            relations.add(relation)


def _header(id, title, domain, adapter, status, reason, layers, limitations, *, revision=None, observed_at=None,
            expires_at=None, state="UNKNOWN", counts=None, excluded=None, withheld=()):
    return {"id": id, "title": title, "domain": domain, "adapter": adapter, "status": status, "reason": reason,
            "revision": revision, "observed_at": observed_at, "expires_at": expires_at, "freshness": state,
            "counts": counts, "excluded": dict(excluded or {}), "withheld": list(withheld), "layers": list(layers),
            "limitations": list(limitations)}


def unread_header(id, title, domain, adapter, layers=(), limitations=()):
    """Header of a slice that nobody has asked for yet. It states no counts, not zero."""
    return _header(id, title, domain, adapter, "NOT_LOADED", None, layers, limitations)


# --- slices -------------------------------------------------------------------------------------

class Slice:
    """One validated, immutable view of the graph.

    ``nodes`` and ``edges`` are tuples in canonical order. Times and freshness are not part of
    the rows: they come from the sources and are added when a row is served.
    """

    def __init__(self, *, id, title, domain, adapter, sources, nodes=(), edges=(), status="AVAILABLE", reason=None,
                 layers=(), limitations=(), excluded=None, withheld=()):
        if not isinstance(id, str) or not _RE["slice_id"].fullmatch(id):
            _fail("SCHEMA", "slice id")
        if not isinstance(adapter, str) or not _RE["key"].fullmatch(adapter):
            _fail("SCHEMA", "adapter")
        _text(title, LIMITS["label"], "slice title")
        _member(domain, DOMAINS, "SCHEMA", "domain")
        _member(status, ("AVAILABLE", "PARTIAL", "UNAVAILABLE"), "SCHEMA", "slice status")
        if (reason is None) != (status == "AVAILABLE"):
            _fail("SCHEMA", "slice reason")
        if reason is not None:
            _member(reason, REASONS, "SCHEMA", "slice reason")
        layers, limitations = list(layers), list(limitations)
        _check_layers(layers)
        _texts(limitations, "slice limitations")
        excluded, withheld = dict(excluded or {}), sorted(set(withheld))
        for key, value in excluded.items():
            _member(key, EXCLUDED, "SCHEMA", "excluded")
            _whole(value, "excluded", optional=False)
        for code in withheld:
            _member(code, WITHHELD, "SCHEMA", "withheld")
        nodes, edges, sources = list(nodes), list(edges), list(sources)
        for rows, limit in ((nodes, "nodes"), (edges, "edges"), (sources, "sources")):
            if len(rows) > LIMITS[limit]:
                _fail("LIMIT", limit)
        if status == "UNAVAILABLE" and (nodes or edges):
            _fail("SCHEMA", "an unavailable slice has no rows")

        self._sources, readable = {}, {}
        for row in sources:
            _check_source(row)
            if row["id"] in self._sources:
                _fail("SCHEMA", "source repeats")
            self._sources[row["id"]] = row
            if row["status"] != "UNAVAILABLE":
                readable[row["id"]] = row["kind"]
        kinds, folded = {}, set()
        for row in nodes:
            _check_node(row, readable)
            if row["id"].casefold() in folded:
                _fail("NODE_DUPLICATE", row["id"])
            folded.add(row["id"].casefold())
            kinds[row["id"]] = row["kind"]
        seen = set()
        for row in edges:
            _check_edge(row, kinds, readable)
            if row["id"] in seen:
                _fail("EDGE_DUPLICATE", row["id"])
            seen.add(row["id"])

        nodes.sort(key=lambda row: (_KIND_ORDER[row["kind"]], row["id"]))
        edges.sort(key=lambda row: (_FAMILY_ORDER[row["family"]], _RELATION_ORDER[row["relation"]], row["source"],
                                    row["target"]))
        self.id, self.title, self.domain, self.adapter = id, title, domain, adapter
        self.status, self.reason, self.layers, self.limitations = status, reason, layers, limitations
        self.excluded, self.withheld = excluded, withheld
        self.nodes, self.edges = tuple(nodes), tuple(edges)
        # Times are left out, so the same facts observed twice keep the same revision.
        self.revision = None if status == "UNAVAILABLE" else digest(SCHEMA + "/slice",
                                                                     {"id": id, "nodes": nodes, "edges": edges})
        self._position = {row["id"]: i for i, row in enumerate(self.nodes)}
        self._incident = {}
        for i, row in enumerate(self.edges):
            self._incident.setdefault(row["source"], []).append(i)
            self._incident.setdefault(row["target"], []).append(i)
        self._folded = None

    # Times ------------------------------------------------------------------------------------

    def _states(self, now):
        return {name: "UNKNOWN" if row["status"] == "UNAVAILABLE" else freshness(row["observed_at"], row["max_age_s"], now)
                for name, row in self._sources.items()}

    def _timing(self, row, states, cache):
        """Oldest reading time and worst state among the sources a row names."""
        key = tuple(row["sources"])
        if key not in cache:
            cache[key] = (min(self._sources[name]["observed_at"] for name in key), worst(states[name] for name in key))
        return cache[key]

    def _dated(self, row, states, cache):
        observed_at, state = self._timing(row, states, cache)
        return {**row, "observed_at": observed_at, "freshness": state}

    def sources(self, now):
        states = self._states(now)
        rows = []
        for name, row in self._sources.items():
            expires = None if row["observed_at"] is None or row["max_age_s"] is None else row["observed_at"] + row["max_age_s"]
            rows.append({**row, "expires_at": expires, "freshness": states[name]})
        return rows

    def header(self, now):
        copies = [row for row in self._sources.values() if row["status"] != "UNAVAILABLE"]
        states = self._states(now)
        if self.status == "UNAVAILABLE" or not copies:
            return _header(self.id, self.title, self.domain, self.adapter, self.status, self.reason, self.layers,
                           self.limitations, revision=self.revision, excluded=self.excluded, withheld=self.withheld,
                           counts=None if self.status == "UNAVAILABLE" else {"nodes": 0, "edges": 0})
        # Only a source this app can read again gives the slice an expiry time.
        ends = [row["observed_at"] + row["max_age_s"] for row in copies
                if row["kind"] in RENEWABLE_SOURCE_KINDS and row["max_age_s"] is not None]
        return _header(self.id, self.title, self.domain, self.adapter, self.status, self.reason, self.layers,
                       self.limitations, revision=self.revision, observed_at=min(row["observed_at"] for row in copies),
                       expires_at=min(ends, default=None), state=worst(states[row["id"]] for row in copies),
                       counts={"nodes": len(self.nodes), "edges": len(self.edges)}, excluded=self.excluded,
                       withheld=self.withheld)

    def next_transition(self, now):
        """The next second at which any source turns stale, or None."""
        ends = [row["observed_at"] + row["max_age_s"] + 1 for row in self._sources.values()
                if row["observed_at"] is not None and row["max_age_s"] is not None]
        return min((end for end in ends if end > now), default=None)

    # Pages ------------------------------------------------------------------------------------

    def _page(self, now, name, rows, matches, filters, limit, cursor):
        if limit is None:
            limit = LIMITS["page_default"]
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIMITS["page"]:
            raise QueryError("INVALID_PARAMETER", 400, "limit")
        states, cache = self._states(now), {}
        # A source that turns stale between two pages would shift the offsets of a freshness filter.
        scope = {"k": name, "s": self.id, "r": (self.revision or "")[-16:],
                 "f": digest(SCHEMA + "/filter", {key: filters[key] for key in sorted(filters)})[-16:],
                 "t": digest(SCHEMA + "/states", states)[-16:]}
        offset = 0 if cursor is None else _read_cursor(cursor, scope)
        found = [row for row in rows if matches(row)]
        if "freshness" in filters:
            found = [row for row in found if self._timing(row, states, cache)[1] in filters["freshness"]]
        page = [self._dated(row, states, cache) for row in found[offset:offset + limit]]
        following = offset + len(page)
        return {"schema": SCHEMA, "slice": self.header(now), "sources": self.sources(now),
                "page": {"limit": limit, "returned": len(page), "total": len(found),
                         "next_cursor": _write_cursor(scope, following) if following < len(found) else None},
                name: page}

    def nodes_page(self, now, *, filters=None, limit=None, cursor=None):
        """Filters: tuples under ``kind``, ``evidence``, ``freshness``, and text under ``q``."""
        wanted = _filters(filters, {"kind": NODE_KINDS, "evidence": EVIDENCE, "freshness": FRESHNESS}, "q")
        query = wanted.get("q")
        if query is not None and self._folded is None:
            self._folded = {row["id"]: "\n".join((row["label"], row["id"], row["identity"]["name"])).casefold()
                            for row in self.nodes}

        def matches(row):
            return (("kind" not in wanted or row["kind"] in wanted["kind"])
                    and ("evidence" not in wanted or row["evidence"] in wanted["evidence"])
                    and (query is None or query in self._folded[row["id"]]))
        return self._page(now, "nodes", self.nodes, matches, wanted, limit, cursor)

    def edges_page(self, now, *, filters=None, limit=None, cursor=None):
        """Filters: tuples under ``family``, ``relation``, ``evidence``, and a node id under ``node``."""
        wanted = _filters(filters, {"family": FAMILIES, "relation": RELATIONS, "evidence": EVIDENCE}, "node")
        node = wanted.get("node")
        rows = self.edges
        if node is not None:
            self._known(node, "node")
            rows = [self.edges[i] for i in self._incident.get(node, ())]

        def matches(row):
            return (("family" not in wanted or row["family"] in wanted["family"])
                    and ("relation" not in wanted or row["relation"] in wanted["relation"])
                    and ("evidence" not in wanted or row["evidence"] in wanted["evidence"]))
        return self._page(now, "edges", rows, matches, wanted, limit, cursor)

    # One record -------------------------------------------------------------------------------

    def _known(self, node_id, parameter="id"):
        if not isinstance(node_id, str) or not _RE["node_id"].fullmatch(node_id):
            raise QueryError("INVALID_PARAMETER", 400, parameter)
        if node_id not in self._position:
            raise QueryError("UNKNOWN_NODE", 404, parameter)
        return self.nodes[self._position[node_id]]

    def detail(self, now, node_id):
        node = self._known(node_id)
        states, cache = self._states(now), {}
        incident = self._incident.get(node_id, [])
        totals = {family: 0 for family in FAMILIES}
        for i in incident:
            totals[self.edges[i]["family"]] += 1
        items = []
        for i in incident[:LIMITS["detail_edges"]]:
            edge = self._dated(self.edges[i], states, cache)
            outward = edge["source"] == node_id
            other = self._dated(self.nodes[self._position[edge["target" if outward else "source"]]], states, cache)
            items.append({"edge": edge, "direction": "OUT" if outward else "IN",
                          "neighbour": {key: other[key] for key in ("id", "kind", "label", "data_kind", "evidence", "freshness")}})
        used = set(node["sources"]).union(*(item["edge"]["sources"] for item in items), (m["source"] for m in node["measures"]))
        return {"schema": SCHEMA, "slice": self.header(now), "node": self._dated(node, states, cache),
                "sources": [row for row in self.sources(now) if row["id"] in used],
                "relations": {"total": len(incident), "returned": len(items), "truncated": len(items) < len(incident),
                              "by_family": totals, "items": items}}

    def expand(self, now, node_id, *, depth=1, families=(), limit=None):
        """Breadth first from one node. The order is fixed, so the same request gives the same answer."""
        self._known(node_id)
        if limit is None:
            limit = LIMITS["expand_default"]
        if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= LIMITS["expand_depth"]:
            raise QueryError("INVALID_PARAMETER", 400, "depth")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIMITS["expand_nodes"]:
            raise QueryError("INVALID_PARAMETER", 400, "limit")
        families = _filters({"family": families} if families else {}, {"family": FAMILIES}, None).get("family")
        chosen, level, omitted = {node_id}, [node_id], set()
        for _ in range(depth):
            following = []
            for current in level:
                for i in self._incident.get(current, ()):
                    edge = self.edges[i]
                    if families is not None and edge["family"] not in families:
                        continue
                    other = edge["target"] if edge["source"] == current else edge["source"]
                    if other in chosen or other in omitted:
                        continue
                    if len(chosen) < limit:
                        chosen.add(other)
                        following.append(other)
                    else:
                        omitted.add(other)
            level = following
        states, cache = self._states(now), {}
        positions = {i for name in chosen for i in self._incident.get(name, ())}
        edges = [self.edges[i] for i in sorted(positions)]
        edges = [edge for edge in edges if edge["source"] in chosen and edge["target"] in chosen
                 and (families is None or edge["family"] in families)]
        return {"schema": SCHEMA, "slice": self.header(now), "sources": self.sources(now), "root": node_id,
                "nodes": [self._dated(self.nodes[i], states, cache) for i in sorted(self._position[name] for name in chosen)],
                "edges": [self._dated(edge, states, cache) for edge in edges],
                "truncated": bool(omitted), "omitted_nodes": len(omitted)}

    def health(self, now):
        """How complete the evidence is. It is never a statement about readiness."""
        states, cache = self._states(now), {}
        counts = {"kind": dict.fromkeys(NODE_KINDS, 0), "evidence": dict.fromkeys(EVIDENCE, 0),
                  "freshness": dict.fromkeys(FRESHNESS, 0), "family": dict.fromkeys(FAMILIES, 0),
                  "basis": dict.fromkeys(BASES, 0), "source_status": dict.fromkeys(SOURCE_STATES, 0)}
        for row in self.nodes:
            counts["kind"][row["kind"]] += 1
            counts["evidence"][row["evidence"]] += 1
            counts["freshness"][self._timing(row, states, cache)[1]] += 1
        for row in self.edges:
            counts["family"][row["family"]] += 1
            counts["basis"][row["basis"]] += 1
        for row in self._sources.values():
            counts["source_status"][row["status"]] += 1
        waiting = any(row["status"] != "OK" or (row["kind"] in RENEWABLE_SOURCE_KINDS and states[row["id"]] != "FRESH")
                      for row in self._sources.values())
        state = "UNAVAILABLE" if self.status == "UNAVAILABLE" else "DEGRADED" if self.status == "PARTIAL" or waiting else "OK"
        return {"slice": self.header(now), "state": state, "counts": counts}


# --- queries ------------------------------------------------------------------------------------

def _filters(filters, choices, text):
    """Check filter values. A missing key means no filter; an unknown value is refused, not ignored."""
    wanted = {}
    for key, value in (filters or {}).items():
        if value is None:
            continue
        if key in choices:
            values = tuple(value) if isinstance(value, (tuple, list, set, frozenset)) else None
            if not values or any(not isinstance(item, str) or item not in choices[key] for item in values):
                raise QueryError("INVALID_PARAMETER", 400, key)
            wanted[key] = sorted(set(values))
        elif key == text and text == "q":
            if not isinstance(value, str) or len(value.strip()) > LIMITS["query"] or _FORBIDDEN.search(value):
                raise QueryError("INVALID_PARAMETER", 400, "q")
            if value.strip():
                wanted["q"] = value.strip().casefold()
        elif key == text:
            wanted[key] = value
        else:
            raise QueryError("INVALID_PARAMETER", 400, None)
    return wanted


def _write_cursor(scope, offset):
    return base64.urlsafe_b64encode(canonical({**scope, "o": offset})).decode("ascii").rstrip("=")


def _read_cursor(text, scope):
    """Accept only a cursor this code would have written itself."""
    invalid = QueryError("CURSOR_INVALID", 400, "cursor")
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,1024}", text):
        raise invalid
    try:
        value = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
    except (binascii.Error, ValueError, RecursionError):
        raise invalid from None
    if not isinstance(value, dict) or value.keys() != {*scope, "o"}:
        raise invalid
    offset = value["o"]
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 < offset <= LIMITS["edges"]:
        raise invalid
    if any(value[key] != scope[key] for key in ("k", "s", "f")):
        raise invalid
    if _write_cursor({key: value[key] for key in scope}, offset) != text:
        raise invalid
    if value["r"] != scope["r"] or value["t"] != scope["t"]:
        raise QueryError("REVISION_CHANGED", 409, "cursor")
    return offset


# --- the contract as data -----------------------------------------------------------------------

def _contract():
    body = {
        "schema": SCHEMA,
        "contract_version": CONTRACT_VERSION,
        "enums": {
            "node_kinds": list(NODE_KINDS), "families": list(FAMILIES), "evidence": list(EVIDENCE),
            "freshness": list(FRESHNESS), "bases": list(BASES), "scopes": list(SCOPES), "data_kinds": list(DATA_KINDS),
            "slice_states": list(SLICE_STATES), "source_states": list(SOURCE_STATES), "source_kinds": list(SOURCE_KINDS),
            "renewable_source_kinds": list(RENEWABLE_SOURCE_KINDS), "source_access": list(SOURCE_ACCESS),
            "reasons": list(REASONS), "domains": list(DOMAINS), "uncertainty_kinds": list(UNCERTAINTY_KINDS),
            "excluded": list(EXCLUDED), "withheld": list(WITHHELD), "link_hosts": list(LINK_HOSTS),
        },
        "texts": {
            "node_kinds": {kind: {"one": one, "many": many} for kind, (one, many) in NODE_KINDS.items()},
            "families": FAMILIES, "evidence": EVIDENCE, "freshness": FRESHNESS, "bases": BASES, "scopes": SCOPES,
            "data_kinds": DATA_KINDS, "slice_states": SLICE_STATES, "source_states": SOURCE_STATES, "reasons": REASONS,
            "uncertainty_kinds": UNCERTAINTY_KINDS, "excluded": EXCLUDED, "withheld": WITHHELD,
        },
        "relations": [{"relation": name, "family": rule.family, "source_kinds": list(rule.sources),
                       "target_kinds": list(rule.targets), "prov": rule.prov, "prov_subject": rule.prov_subject,
                       "means": rule.means, "does_not_mean": rule.does_not_mean} for name, rule in RELATIONS.items()],
        "patterns": PATTERNS,
        "limits": LIMITS,
    }
    body["contract_sha256"] = digest(SCHEMA + "/contract", body)
    return canonical(body)


_CONTRACT = _contract()


def contract():
    """The whole contract, ready for JSON. A fresh copy, so callers cannot change it."""
    return json.loads(_CONTRACT)
