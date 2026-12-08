/* SZL Spaces receipt-feed client (draft, local only).
 * Consumes Rikuy's schema "szl.spaces.receipt-feed/v1.1" unchanged (v1 still accepted).
 * The UI renders the value's `display` field exactly. It is the text "UNKNOWN"
 * wherever v1 used UNAVAILABLE, and for STALE, INVALID, MISMATCH, missing
 * feeds, and UNMAPPED Spaces. The machine reason is in `reason`.
 * Never render `recorded_value`. Never invent a receipt.
 *
 * Host: none has been chosen (Rikuy HOST_OPTIONS.md). Set the one constant
 * window.SZL_RECEIPT_FEED_URL to one of:
 *   (a) a commit-pinned URL on a public SZLHOLDINGS dataset
 *   (b) a Cloudflare R2 / Worker URL on an szl domain
 *   (c) a same-origin path to a static JSON in this Space repo
 * Drafts default it to a same-origin path (option c) only so a local copy
 * can be opened. That default is not a host decision.
 */
(function (root) {
  "use strict";
  var SCHEMA_V11 = "szl.spaces.receipt-feed/v1.1";
  var SCHEMA_V1 = "szl.spaces.receipt-feed/v1";
  var UNKNOWN = "UNKNOWN";
  var DEFAULT_FEED_URL = "receipt-feed.public.json";
  var DEFAULT_MAP_URL = "space_node_map.json";

  function feedUrl() {
    return (typeof root.SZL_RECEIPT_FEED_URL === "string" && root.SZL_RECEIPT_FEED_URL) || DEFAULT_FEED_URL;
  }
  function mapUrl() {
    return (typeof root.SZL_SPACE_NODE_MAP_URL === "string" && root.SZL_SPACE_NODE_MAP_URL) || DEFAULT_MAP_URL;
  }
  function spaceId() {
    return (typeof root.SZL_SPACE_ID === "string" && root.SZL_SPACE_ID) || "";
  }

  function validateShape(feed) {
    if (!feed || typeof feed !== "object") return false;
    if (feed.schema !== SCHEMA_V11 && feed.schema !== SCHEMA_V1) return false;
    return Array.isArray(feed.sources) && Array.isArray(feed.nodes) && Array.isArray(feed.edges);
  }

  function sourceById(feed, sid) {
    if (!sid || !feed) return null;
    for (var i = 0; i < feed.sources.length; i++) {
      if (feed.sources[i].source_id === sid) return feed.sources[i];
    }
    return null;
  }

  function nodeById(feed, nid) {
    if (!nid || !feed) return null;
    for (var i = 0; i < feed.nodes.length; i++) {
      if (feed.nodes[i].id === nid) return feed.nodes[i];
    }
    return null;
  }

  function blank(reason) {
    return { display: UNKNOWN, evidence: UNKNOWN, reason: reason || "NO_RECEIPT",
             source_url: null, source_sha256: null, source_status: null, note: null,
             recorded_value: null, value: null };
  }

  /* Returns the figure the UI should show. Prefer the feed's `display` text. */
  function figure(feed, nodeId, valueName) {
    var out = blank("feed missing or wrong schema");
    if (!validateShape(feed)) return out;
    var node = nodeById(feed, nodeId);
    if (!node) return blank("node unavailable");
    var v = null;
    for (var j = 0; j < node.values.length; j++) if (node.values[j].name === valueName) v = node.values[j];
    if (!v) return blank("value not in feed");
    var src = sourceById(feed, v.source_id);
    if (src) {
      out.source_url = src.origin_url || src.path || null;
      out.source_sha256 = src.sha256;
      out.source_status = src.status;
    }
    out.note = v.note || null;
    out.recorded_value = (v.recorded_value !== undefined) ? v.recorded_value : null;
    out.evidence = v.evidence || UNKNOWN;

    /* v1.1: display is the exact UI text. Never substitute recorded_value. */
    if (Object.prototype.hasOwnProperty.call(v, "display") && v.display !== null && v.display !== undefined && v.display !== "") {
      var d = String(v.display);
      out.reason = v.reason || (d === UNKNOWN ? (node.reason || (src && src.reason) || "NO_RECEIPT") : null);
      if (d === UNKNOWN) { out.display = UNKNOWN; out.evidence = UNKNOWN; return out; }
      /* Fail closed if the source itself is not OK, even if display slipped through. */
      if (src && src.status && src.status !== "OK") {
        out.display = UNKNOWN;
        out.evidence = UNKNOWN;
        out.reason = src.reason || ("SOURCE_" + src.status);
        return out;
      }
      out.display = d;
      return out;
    }

    /* v1 fallback (no display field): UNKNOWN on non-OK source/node, null, or UNKNOWN evidence. */
    if (!src || (src.status && src.status !== "OK") || (node.status && node.status !== "OK")) {
      out.reason = (src && src.reason) || node.reason || (src ? ("SOURCE_" + (src.status || "MISSING")) : "node unavailable");
      return out;
    }
    if (v.value === null || v.value === undefined) { out.reason = v.reason || "NO_RECEIPT"; return out; }
    if (v.evidence === "UNKNOWN" || v.evidence === "UNAVAILABLE") { out.reason = v.reason || "NO_RECEIPT"; return out; }
    out.display = String(v.value);
    out.evidence = v.evidence;
    out.reason = v.reason || null;
    return out;
  }

  function mappingEntry(map, sid) {
    if (!map || !Array.isArray(map.spaces) || !sid) return null;
    for (var i = 0; i < map.spaces.length; i++) if (map.spaces[i].space === sid) return map.spaces[i];
    return null;
  }

  /* If a space-node map is present, only mapped node/value pairs may be shown. */
  function figureForSpace(feed, map, sid, nodeId, valueName) {
    if (!sid) return blank("SPACE_ID_MISSING");
    if (!map) return blank("SPACE_MAP_UNAVAILABLE");
    var entry = mappingEntry(map, sid);
    if (!entry) return blank("SPACE_UNMAPPED");
    if (entry.mapping_status !== "MAPPED") {
      var r = blank("SPACE_UNMAPPED");
      r.note = entry.basis || null;
      return r;
    }
    var allowed = false;
    var nodes = entry.nodes || [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].node_id !== nodeId) continue;
      var names = nodes[i].value_names || [];
      for (var j = 0; j < names.length; j++) if (names[j] === valueName) allowed = true;
    }
    if (!allowed) return blank("VALUE_NOT_MAPPED_FOR_SPACE");
    return figure(feed, nodeId, valueName);
  }

  function embeddedCopy(feed, copyId) {
    var out = { copy_id: copyId, status: "MISSING", display: UNKNOWN, reason: "EMBEDDED_COPY_MISSING",
                canonical_equal: null, source_ref: null };
    if (!validateShape(feed) || !copyId) return out;
    var want = copyId.indexOf("copy:") === 0 ? copyId.slice(5) : copyId;
    for (var i = 0; i < feed.sources.length; i++) {
      var copies = feed.sources[i].embedded_copies;
      if (!copies) continue;
      for (var j = 0; j < copies.length; j++) {
        var c = copies[j];
        if (c.copy_id === want || c.copy_id === copyId) {
          out.status = c.status;
          out.display = c.display || (c.status === "OK" ? "OK" : UNKNOWN);
          out.canonical_equal = (typeof c.canonical_equal === "boolean") ? c.canonical_equal : null;
          out.source_ref = c.source_ref || null;
          out.reason = (c.status === "OK") ? null : "EMBEDDED_COPY_MISMATCH";
          return out;
        }
      }
    }
    return out;
  }

  function fetchJson(url, timeoutMs) {
    var absolute = /^https?:\/\//i.test(url);
    var ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var t = ctl ? setTimeout(function () { ctl.abort(); }, timeoutMs || 10000) : null;
    var opts = { cache: "no-store", signal: ctl ? ctl.signal : undefined,
                 credentials: absolute ? "omit" : "same-origin" };
    return fetch(url, opts)
      .then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); })
      .catch(function () { return null; })
      .then(function (data) { if (t) clearTimeout(t); return data; });
  }

  /* Any failure -> null (callers then render UNKNOWN). */
  function load(url, timeoutMs) {
    return fetchJson(url || feedUrl(), timeoutMs).then(function (feed) {
      return validateShape(feed) ? feed : null;
    });
  }

  function loadMap(url, timeoutMs) {
    return fetchJson(url || mapUrl(), timeoutMs).then(function (map) {
      if (!map || map.schema !== "szl.spaces.space-node-map/v1" || !Array.isArray(map.spaces)) return null;
      return map;
    });
  }

  /* Load feed and map together. Either failure is null; figures then go UNKNOWN. */
  function loadAll(opts) {
    opts = opts || {};
    return Promise.all([load(opts.feedUrl, opts.timeoutMs), loadMap(opts.mapUrl, opts.timeoutMs)])
      .then(function (pair) { return { feed: pair[0], map: pair[1] }; });
  }

  function render(el, feed, nodeId, valueName, format) {
    if (!el) return;
    var f = figure(feed, nodeId, valueName);
    el.textContent = (f.display === UNKNOWN) ? UNKNOWN : (format ? format(f.display) : String(f.display));
    el.setAttribute("data-evidence", f.evidence);
    if (f.reason) el.setAttribute("data-reason", f.reason);
    if (f.source_url && /^https:\/\//.test(f.source_url)) el.setAttribute("data-receipt-source", f.source_url);
    if (f.source_sha256) el.setAttribute("data-receipt-sha256", f.source_sha256);
  }

  root.SZLReceiptFeed = {
    SCHEMA_ID: SCHEMA_V11, SCHEMA_V1: SCHEMA_V1, UNKNOWN: UNKNOWN,
    feedUrl: feedUrl, mapUrl: mapUrl, spaceId: spaceId,
    load: load, loadMap: loadMap, loadAll: loadAll,
    figure: figure, figureForSpace: figureForSpace, embeddedCopy: embeddedCopy,
    render: render, validateShape: validateShape, mappingEntry: mappingEntry
  };
})(typeof window !== "undefined" ? window : globalThis);
