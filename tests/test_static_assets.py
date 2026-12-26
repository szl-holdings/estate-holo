# SPDX-License-Identifier: Apache-2.0
"""Offline test of literal Docker COPY closure and same-origin HTTP routes."""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

class DockerSurface(unittest.TestCase):
    def test_container_manifest_and_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = pathlib.Path(tmp)
            for line in (ROOT / "Dockerfile").read_text().splitlines():
                if not line.startswith("COPY "):
                    continue
                *sources, destination = line.split()[1:]
                for source in sources:
                    self.assertEqual(pathlib.Path(source).name, source)
                    self.assertIn(destination, ("./", "./" + source))
                    self.assertFalse((stage / source).exists(), f"duplicate COPY: {source}")
                    shutil.copyfile(ROOT / source, stage / source)
            script = """
import http.client, json, pathlib, threading
from http.server import ThreadingHTTPServer
from app import Handler
server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
def check(condition, message):
    if not condition:
        raise AssertionError(message)
def check_head(path, expected):
    import socket
    with socket.create_connection(("127.0.0.1", server.server_port), timeout=3) as s:
        s.sendall(("HEAD " + path + " HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n").encode("ascii"))
        raw = s.makefile("rb").read(65536)
    headers, sep, body = raw.partition(b"\\r\\n\\r\\n")
    check(sep and not body, (path, "HEAD body"))
    lines = headers.decode("iso-8859-1").split("\\r\\n")
    code, ctype, data = expected
    check(int(lines[0].split()[1]) == code, (path, "HEAD status"))
    check("Content-Type: " + ctype in lines, (path, "HEAD type"))
    check("Content-Length: " + str(len(data)) in lines, (path, "HEAD length"))
def get(path):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        conn.request("GET", path)
        result = conn.getresponse()
        return result.status, result.getheader("Content-Type"), result.read()
    finally:
        conn.close()
try:
    check(get("/")[0] == 200, "root")
    html = get("/")[2]
    check(html == get("/index.html")[2] == pathlib.Path("index.html").read_bytes(), "html bytes")
    for path, name, ctype in (
        ("/szl-space-hologram.css", "szl-space-hologram.css", "text/css; charset=utf-8"),
        ("/szl-space-hologram.js", "szl-space-hologram.js", "text/javascript; charset=utf-8"),
        ("/szl_receipt_feed_client.js", "szl_receipt_feed_client.js", "text/javascript; charset=utf-8"),
        ("/receipt-feed.public.json", "receipt-feed.public.json", "application/json"),
        ("/space_node_map.json", "space_node_map.json", "application/json"),
        ("/api/receipt-feed", "receipt-feed.public.json", "application/json"),
    ):
        code, ct, body = get(path)
        check(code == 200, (path, code))
        check(ct == ctype, (path, ct))
        check(body == pathlib.Path(name).read_bytes(), (path, "bytes"))
        check_head(path + "?v=1", (code, ct, body))
        check(get(path + "?v=1") == (code, ct, body), (path, "query"))
    for path in ("/", "/index.html", "/healthz", "/app.py", "/../szl-space-hologram.css"):
        check_head(path, get(path))
    check(get("/app.py")[0] == 404, "source exposed")
    check(get("/../szl-space-hologram.css")[0] == 404, "traversal")
    check(get("/%2e%2e/szl-space-hologram.css")[0] == 404, "encoded traversal")
    code, _, body = get("/healthz")
    check(code == 200 and json.loads(body)["status"] == "PROCESS_ALIVE", "liveness label")
    check(get("/unlisted.css")[0] == 404, "unknown asset")
    for name in ("szl-space-hologram.css", "szl-space-hologram.js"):
        pathlib.Path(name).unlink()
        code, ct, body = get("/" + name)
        check_head("/" + name, (code, ct, body))
        check((code, ct) == (503, "application/json"), (name, code, ct))
        check(json.loads(body) == {
            "schema": "szl.spaces.receipt-feed/v1.1",
            "error": "feed_unavailable",
            "display": "UNKNOWN",
        }, (name, body))
    pathlib.Path("receipt-feed.public.json").unlink()
    code, _, body = get("/api/receipt-feed")
    check(code == 503 and json.loads(body)["display"] == "UNKNOWN", "missing feed contract")
finally:
    server.shutdown()
    server.server_close()
    thread.join()
"""
            subprocess.run([sys.executable, "-B", "-c", script], cwd=stage, check=True, timeout=20)

if __name__ == "__main__":
    unittest.main()
