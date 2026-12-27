# SPDX-License-Identifier: Apache-2.0
"""SZL Holdings live estate hologram - stdlib HTTP, fail-closed.

Serves the holo3d estate constellation client (index.html) and /api/estate,
which pulls the SZLHOLDINGS model, dataset and Space inventory from the Hugging Face
Hub at request time. Pull failures become honest UNAVAILABLE blobs; the
client fails closed and never fabricates nodes. Node positions are
procedural (Fibonacci sphere); this is not a measured topology.
"""
from __future__ import annotations

import json
import os
import re
import time
from email.utils import parsedate_to_datetime
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

HF = "https://huggingface.co/api"
HTML = Path(__file__).with_name("index.html")
SCHEMA = "szl.estate-holo/v1"


INVENTORY = ("models", "datasets", "spaces")
PAGE_SIZE = 1000
MAX_AGE = 86400
MAX_BYTES = 8 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def admitted_counts():
    """Only project fields explicitly mapped for this Space."""
    try:
        mapping = json.loads(Path(__file__).with_name("space_node_map.json").read_bytes())
        if mapping["schema"] != "szl.spaces.space-node-map/v1":
            return set()
        entry, = [x for x in mapping["spaces"] if x["space"] == "SZLHOLDINGS/estate-holo"]
        if entry["mapping_status"] != "MAPPED":
            return set()
        node, = [x for x in entry["nodes"] if x["node_id"] == "estate_public_inventory"]
        return set(node["value_names"]) if isinstance(node["value_names"], list) else set()
    except (OSError, KeyError, ValueError, TypeError):
        return set()


def next_page(link, start):
    # Rebuild from the fixed endpoint. Never send requests to a supplied host.
    match = re.fullmatch(r'<([^<>\s]+)>;\s*rel="next"', link)
    if not match:
        raise ValueError("invalid continuation")
    target = urlparse(match.group(1))
    if target._replace(query="") != urlparse(start)._replace(query=""):
        raise ValueError("unexpected endpoint")
    query = parse_qs(target.query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
    if query.get("author") != ["SZLHOLDINGS"] or query.get("limit") != [str(PAGE_SIZE)]:
        raise ValueError("scope changed")
    cursor, = query["cursor"]
    if not cursor or len(cursor) > 4096:
        raise ValueError("invalid cursor")
    return start + "&" + urlencode({"cursor": cursor})


def public_listing(kind, deadline):
    """Anonymous public metadata only. Refuse partial, stale or ambiguous totals."""
    if kind not in INVENTORY:
        raise ValueError("unknown inventory")
    start = f"{HF}/{kind}?author=SZLHOLDINGS&limit={PAGE_SIZE}"
    url = start
    opener = urllib.request.build_opener(NoRedirect())
    pages, ids, labels = set(), set(), []
    oldest = int(time.time())
    for _ in range(10):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or url in pages:
            raise ValueError("incomplete listing")
        pages.add(url)
        req = urllib.request.Request(url, headers={
            "Accept": "application/json", "User-Agent": "szl-estate-holo/1.1",
            "Cache-Control": "no-cache",
        })
        with opener.open(req, timeout=min(4, remaining)) as response:
            if response.status != 200 or response.headers.get_content_type() != "application/json":
                raise ValueError("invalid response")
            stamp = parsedate_to_datetime(response.headers["Date"])
            age = int(response.headers.get("Age", "0"))
            if stamp.tzinfo is None or age < 0 or stamp.timestamp() > time.time() + 60:
                raise ValueError("invalid source date")
            oldest = min(oldest, int(stamp.timestamp()), int(time.time()) - age)
            data = response.read(MAX_BYTES + 1)
            links = response.headers.get_all("Link", [])
        if len(data) > MAX_BYTES or time.monotonic() > deadline or time.time() - oldest > MAX_AGE:
            raise ValueError("stale or incomplete listing")
        rows = json.loads(data)
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise ValueError("invalid page")
        for row in rows:
            key = row["id"]
            if (row.get("private") is not False or not isinstance(key, str)
                    or not re.fullmatch(r"SZLHOLDINGS/[A-Za-z0-9_.-]{1,96}", key)
                    or key.casefold() in ids):
                raise ValueError("invalid public identity")
            ids.add(key.casefold())
            if kind != "datasets" and len(labels) < 100:
                labels.append(key)
        if not links:
            if len(rows) == PAGE_SIZE:
                raise ValueError("full page without continuation")
            return labels, {"status": "REPORTED", "count": len(ids), "source": start,
                            "observed_at": oldest, "max_age_s": MAX_AGE, "pages": len(pages)}
        link, = links
        if not rows:
            raise ValueError("empty intermediate page")
        url = next_page(link, start)
    raise ValueError("page budget exhausted")


def catalog_graph(result):
    """Typed, bounded public membership graph; no dependency or runtime claims."""
    nodes, edges = [], []
    owner = "org:SZLHOLDINGS"
    for kind in ("models", "spaces"):
        labels = result.get(kind)
        summary = result["inventory"].get("public_" + kind, {})
        if not isinstance(labels, list) or summary.get("status") != "REPORTED":
            continue
        singular = {"models": "model", "spaces": "space"}[kind]
        for label in labels:
            node_id = singular + ":" + label
            nodes.append({"id": node_id, "kind": singular, "label": label,
                          "observed_at": summary["observed_at"]})
            edges.append({"source": owner, "target": node_id, "kind": "OBSERVED_NAMESPACE_MEMBER"})
    if nodes:
        nodes.insert(0, {"id": owner, "kind": "organization", "label": "SZLHOLDINGS"})
    return {"schema": "szl.estate-holo.catalog-graph/v1", "scope": "PUBLIC_LISTING_METADATA_ONLY",
            "nodes": nodes, "edges": edges}


def estate():
    # Retain the v1 bounded label arrays. Counts have a separate, complete scope.
    inventory = {}
    result = {"schema": SCHEMA, "inventory": inventory}
    allowed = admitted_counts()
    deadline = time.monotonic() + 10
    for kind in ("models", "spaces", "datasets"):
        name = "public_" + kind
        inventory[name] = {"status": "UNKNOWN"}
        if kind != "datasets":
            result[kind] = {"_unavailable": True, "honesty": "UNAVAILABLE"}
        if name not in allowed:
            continue
        try:
            labels, summary = public_listing(kind, deadline)
        except Exception:
            # Never expose provider errors, cursors, unexpected rows or partial totals.
            continue
        inventory[name] = summary
        if kind != "datasets":
            result[kind] = labels
    result["graph"] = catalog_graph(result)
    return result


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass

    def do_HEAD(self):
        # Reuse the fixed routes and the same length, type and error handling.
        self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            body = HTML.read_bytes() if HTML.exists() else b"<h1>estate-holo</h1>"
            self._send(200, body, "text/html; charset=utf-8")
            return
        if path == "/api/estate":
            self._send(200, json.dumps(estate()).encode(), "application/json")
            return
        # draft (Inti, rebased to v1.1): same-origin files for option (c) only.
        # Host is not chosen (HOST_OPTIONS.md). /api/receipt-feed is an alias for the feed JSON.
        allow = {
            "/szl_receipt_feed_client.js": ("szl_receipt_feed_client.js", "text/javascript; charset=utf-8"),
            "/szl-space-hologram.css": ("szl-space-hologram.css", "text/css; charset=utf-8"),
            "/szl-space-hologram.js": ("szl-space-hologram.js", "text/javascript; charset=utf-8"),
            "/receipt-feed.public.json": ("receipt-feed.public.json", "application/json"),
            "/space_node_map.json": ("space_node_map.json", "application/json"),
            "/api/receipt-feed": ("receipt-feed.public.json", "application/json"),
        }
        if path in allow:
            name, ctype = allow[path]
            loc = Path(__file__).with_name(name)
            try:
                body = loc.read_bytes() if loc.exists() else None
            except OSError:
                # A packaged file may disappear or become unreadable after the check.
                body = None
            if body is not None:
                self._send(200, body, ctype)
            else:
                self._send(503, b'{"schema":"szl.spaces.receipt-feed/v1.1","error":"feed_unavailable","display":"UNKNOWN"}', "application/json")
            return
        if path == "/healthz":
            self._send(200, json.dumps({"ok": True, "schema": SCHEMA, "status": "PROCESS_ALIVE", "honesty": "process liveness only; estate pull freshness is per-request and fails closed"}).encode(), "application/json")
            return
        self._send(404, b'{"error":"not found"}', "application/json")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "7860"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
