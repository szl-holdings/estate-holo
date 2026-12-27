"""Local immutable estate-holo payload proposal; never a publisher."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

SOURCE_REPO = "szl-holdings/estate-holo"
SPACE = "SZLHOLDINGS/estate-holo"
SCHEMA = "szl.estate-holo.publication-preflight/v1"
SHA = re.compile(r"[0-9a-f]{40}")
# Reviewed exact Dockerfile at GitHub 46043354c399a95d4900c4b5a70fd07e8f2649d9.
# Any Dockerfile change, including a new COPY/ADD, requires re-review.
DOCKERFILE_BLOB = "b700bad88391b898f8e2f4035e7f860077497387"
PATHS = tuple(sorted((
    "Dockerfile", "README.md", "app.py", "index.html",
    "szl_receipt_feed_client.js", "receipt-feed.public.json",
    "space_node_map.json", "szl-space-hologram.css", "szl-space-hologram.js",
)))
MAX_FILE = 256 * 1024
MAX_TOTAL = 1024 * 1024
MAX_META = 16 * 1024


class PreflightError(ValueError):
    pass


def _sha(value):
    if type(value) is not str or SHA.fullmatch(value) is None or value == "0"*40:
        raise PreflightError("INVALID_REVISION")
    return value


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def _blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()


def _git(repo, args, limit):
    # Only fixed local Git object inspection commands; disable lazy fetch and
    # replacement objects. No remote access, filters, checkout or writer.
    # The limit is checked after subprocess capture, not a streaming memory cap.
    # This requires a trusted Git installation and complete valid local ODB.
    # Blob content is size-checked before capture by the caller.
    env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "SYSTEMROOT",
                                           "WINDIR", "PATHEXT") if key in os.environ}
    env.update({"GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_OPTIONAL_LOCKS": "0", "GIT_ALLOW_PROTOCOL": ""})
    try:
        result = subprocess.run(["git", "--no-replace-objects", "-C", str(repo), *args],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        raise PreflightError("LOCAL_OBJECT_UNAVAILABLE") from None
    if len(result.stdout) > limit:
        raise PreflightError("OBJECT_BUDGET")
    return result.stdout


def propose(repo, source_commit, expected_hf_parent):
    """Bind explicit caller source and expected HF parent, no remote check.

    Use local committed bytes, not the worktree or caller-provided paths.
    Extra repository files outside the exact payload are excluded, never pruned.
    The fixed target and operation policy are not configurable.
    """
    source = _sha(source_commit)
    parent = _sha(expected_hf_parent)
    repo = Path(repo)
    actual = _git(repo, ["rev-parse", "--verify", source + "^{commit}"], 64)
    if actual.strip() != source.encode("ascii"):
        raise PreflightError("SOURCE_NOT_COMMIT")
    raw = _git(repo, ["ls-tree", "-z", source, "--", *PATHS], MAX_META)
    selected = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        try:
            meta, name = record.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split(" ")
            path = name.decode("ascii")
        except (ValueError, UnicodeError):
            raise PreflightError("INVALID_TREE") from None
        if (path not in PATHS or path in selected or mode != "100644"
                or kind != "blob"):
            raise PreflightError("UNTRUSTED_PAYLOAD_PATH")
        selected[path] = _sha(oid)
    if set(selected) != set(PATHS):
        raise PreflightError("INCOMPLETE_PAYLOAD")
    if selected["Dockerfile"] != DOCKERFILE_BLOB:
        raise PreflightError("DOCKERFILE_REVIEW_REQUIRED")
    total = 0
    items = []
    for path in PATHS:
        oid = selected[path]
        size_raw = _git(repo, ["cat-file", "-s", oid], 32).strip()
        if not re.fullmatch(rb"0|[1-9][0-9]{0,8}", size_raw):
            raise PreflightError("INVALID_BLOB_SIZE")
        size = int(size_raw)
        total += size
        if not 0 < size <= MAX_FILE or total > MAX_TOTAL:
            raise PreflightError("PAYLOAD_BUDGET")
        data = _git(repo, ["cat-file", "blob", oid], size)
        if len(data) != size or _blob(data) != oid:
            raise PreflightError("BLOB_MISMATCH")
        items.append({"path": path, "bytes": size, "git_blob_sha1": oid,
                      "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {"schema": SCHEMA, "status": "PROPOSAL_ONLY",
        "writer_admission": "HOLD", "source_repository": SOURCE_REPO,
        "source_commit": source, "source_remote_identity_verified": False,
        "space": SPACE, "expected_hf_parent": parent,
        "hf_parent_verified": False, "files": items, "total_bytes": total,
        "policy": {"operation": "ADD_OR_REPLACE_ONLY", "prune": False,
                   "create": False, "visibility_change": False,
                   "configuration_change": False, "multi_asset": False},
        "runtime_verified": False, "browser_verified": False,
        "production_authority": False}
    digest = hashlib.sha256(SCHEMA.encode("ascii")+b"\0"+_canonical(manifest)).hexdigest()
    return dict(manifest, proposal_sha256=digest)
