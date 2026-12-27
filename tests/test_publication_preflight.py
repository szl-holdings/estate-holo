import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Match the other isolated-mode tests: load the exact adjacent source file,
# rather than importing from the current working directory or PYTHONPATH.
SPEC = importlib.util.spec_from_file_location(
    "publication_preflight", Path(__file__).resolve().parents[1] / "publication_preflight.py")
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)
propose = preflight.propose
PreflightError = preflight.PreflightError
PATHS = preflight.PATHS
MAX_FILE = preflight.MAX_FILE
SCHEMA = preflight.SCHEMA
DOCKERFILE_BLOB = preflight.DOCKERFILE_BLOB

DOCKERFILE = b"""# SZL Live Estate Hologram - Hugging Face Space. Stdlib HTTP only.
FROM mirror.gcr.io/library/python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=7860
COPY app.py ./app.py
COPY index.html ./index.html
COPY szl_receipt_feed_client.js receipt-feed.public.json space_node_map.json ./
COPY szl-space-hologram.css szl-space-hologram.js ./
EXPOSE 7860
CMD ["python", "-u", "app.py"]
"""
PARENT = "1"*40

class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git("init","-q")
        for name in PATHS:
            self.write(name, DOCKERFILE if name=="Dockerfile" else
                       ("synthetic:"+name).encode("ascii"))
        self.source=self.commit()

    def git(self,*args):
        return subprocess.run(["git","-C",str(self.repo),*args],check=True,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout

    def write(self,name,data):
        (self.repo/name).write_bytes(data)

    def commit(self):
        self.git("add","--all")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@invalid",
                 "-c","commit.gpgsign=false","commit","-qm","synthetic")
        return self.git("rev-parse","HEAD").decode("ascii").strip()

    def test_exact_proposal_deterministic_and_digest(self):
        result=propose(self.repo,self.source,PARENT)
        self.assertEqual(result,propose(self.repo,self.source,PARENT))
        self.assertEqual(result["status"],"PROPOSAL_ONLY")
        self.assertEqual(result["writer_admission"],"HOLD")
        self.assertEqual(result["space"],"SZLHOLDINGS/estate-holo")
        self.assertEqual(result["source_commit"],self.source)
        self.assertEqual(result["expected_hf_parent"],PARENT)
        self.assertEqual([x["path"] for x in result["files"]],list(PATHS))
        self.assertEqual(result["total_bytes"],sum(x["bytes"] for x in result["files"]))
        for row in result["files"]:
            raw=(self.repo/row["path"]).read_bytes()
            self.assertEqual(row["sha256"],hashlib.sha256(raw).hexdigest())
            self.assertEqual(row["bytes"],len(raw))
        self.assertEqual(result["files"][0]["git_blob_sha1"],DOCKERFILE_BLOB)
        for field in ("source_remote_identity_verified","hf_parent_verified",
                      "runtime_verified","browser_verified","production_authority"):
            self.assertIs(result[field],False)
        for field in ("prune","create","visibility_change","configuration_change","multi_asset"):
            self.assertIs(result["policy"][field],False)
        digest=result.pop("proposal_sha256")
        canonical=json.dumps(result,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
        self.assertEqual(digest,hashlib.sha256(SCHEMA.encode("ascii")+b"\0"+canonical).hexdigest())

    def test_parent_part_of_binding(self):
        self.assertNotEqual(propose(self.repo,self.source,PARENT)["proposal_sha256"],
            propose(self.repo,self.source,"2"*40)["proposal_sha256"])

    def test_worktree_and_newer_commit_not_used(self):
        before=propose(self.repo,self.source,PARENT)
        self.write("app.py",b"not the reviewed bytes")
        self.assertEqual(before,propose(self.repo,self.source,PARENT))
        newer=self.commit()
        self.assertEqual(before,propose(self.repo,self.source,PARENT))
        self.assertNotEqual(before["proposal_sha256"],
            propose(self.repo,newer,PARENT)["proposal_sha256"])

    def test_extra_repo_file_not_in_payload(self):
        self.write("unrelated-fixture.txt",b"not payload")
        result=propose(self.repo,self.commit(),PARENT)
        self.assertEqual([x["path"] for x in result["files"]],list(PATHS))

    def test_dockerfile_changes_fail_review(self):
        self.write("Dockerfile",DOCKERFILE+b"COPY unrelated-fixture.txt ./\n")
        with self.assertRaisesRegex(PreflightError,"DOCKERFILE_REVIEW_REQUIRED"):
            propose(self.repo,self.commit(),PARENT)

    def test_missing_payload(self):
        (self.repo/"app.py").unlink()
        with self.assertRaisesRegex(PreflightError,"INCOMPLETE_PAYLOAD"):
            propose(self.repo,self.commit(),PARENT)

    def test_symlink_tree_entry_refused(self):
        # Build an actual Git symlink entry without requiring Windows symlink privileges.
        blob=self.git("hash-object","-w","app.py").decode().strip()
        self.git("update-index","--add","--cacheinfo","120000,"+blob+",app.py")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@invalid",
                 "-c","commit.gpgsign=false","commit","-qm","symlink")
        source=self.git("rev-parse","HEAD").decode().strip()
        with self.assertRaisesRegex(PreflightError,"UNTRUSTED_PAYLOAD_PATH"):
            propose(self.repo,source,PARENT)

    def test_size_bounds(self):
        self.write("app.py",b"x"*(MAX_FILE+1))
        with self.assertRaisesRegex(PreflightError,"PAYLOAD_BUDGET"):
            propose(self.repo,self.commit(),PARENT)

    def test_empty_blob_refused(self):
        self.write("app.py",b"")
        with self.assertRaisesRegex(PreflightError,"PAYLOAD_BUDGET"):
            propose(self.repo,self.commit(),PARENT)

    def test_unknown_full_commit_refused(self):
        with self.assertRaisesRegex(PreflightError,"LOCAL_OBJECT_UNAVAILABLE"):
            propose(self.repo,"f"*40,PARENT)

    def test_missing_committed_blob_refused_without_fetch(self):
        # The fixture repository contains loose objects only. Delete only this
        # synthetic local object's file and require missing-object refusal.
        oid=self.git("rev-parse","HEAD:app.py").decode("ascii").strip()
        obj=self.repo/".git"/"objects"/oid[:2]/oid[2:]
        self.assertTrue(obj.is_file())
        # Git loose objects can have Windows read-only attributes; change only
        # this disposable fixture object's mode before removing it.
        obj.chmod(0o600)
        obj.unlink()
        with self.assertRaisesRegex(PreflightError,"LOCAL_OBJECT_UNAVAILABLE"):
            propose(self.repo,self.source,PARENT)

    def test_total_bound(self):
        for name in PATHS:
            if name!="Dockerfile": self.write(name,b"x"*MAX_FILE)
        with self.assertRaisesRegex(PreflightError,"PAYLOAD_BUDGET"):
            propose(self.repo,self.commit(),PARENT)

    def test_revisions_reject_nonexact_or_missing(self):
        for source,parent in (("HEAD",PARENT),(self.source,""),(self.source,"A"*40),
                               ("0"*40,PARENT),(self.source,"0"*40),(self.source[:8],PARENT)):
            with self.subTest(source=source,parent=parent), self.assertRaises(PreflightError):
                propose(self.repo,source,parent)
        blob=self.git("hash-object","app.py").decode().strip()
        with self.assertRaises(PreflightError):
            propose(self.repo,blob,PARENT)

if __name__=="__main__":
    unittest.main()
