"""Actual HTTP and staged-image closure for referenced hologram assets."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import importlib.util
import re
import shutil
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {
    "/szl-space-hologram.css": "text/css; charset=utf-8",
    "/szl-space-hologram.js": "text/javascript; charset=utf-8",
}


def load_app():
    spec = importlib.util.spec_from_file_location("estate_holo_app_under_test", ROOT / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HologramAssetContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = load_app()

    def request(self, path):
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            try:
                conn.request("GET", path)
                response = conn.getresponse()
                return response.status, response.getheader("Content-Type"), response.read()
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive(), "loopback server did not stop")

    def test_index_references_each_packaged_asset_once(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        for path in ASSETS:
            self.assertEqual(html.count('"./' + path[1:] + '"'), 1, path)
            self.assertTrue((ROOT / path[1:]).is_file(), path)

    def test_http_serves_exact_bytes_and_mime(self):
        for path, expected_mime in ASSETS.items():
            with self.subTest(path=path):
                status, mime, body = self.request(path)
                self.assertEqual((status, mime), (200, expected_mime))
                self.assertEqual(body, (ROOT / path[1:]).read_bytes())

    def test_missing_asset_fails_closed_and_traversal_is_not_served(self):
        for path in ASSETS:
            with self.subTest(path=path), \
                 mock.patch.object(self.app.Path, "exists", return_value=False):
                status, mime, body = self.request(path)
                self.assertEqual(status, 503)
                self.assertIn(b"feed_unavailable", body)
        for path in ("/../app.py", "/%2e%2e/app.py", "/szl-space-hologram.css/extra"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)

    def test_docker_copy_covers_every_referenced_asset(self):
        docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        with TemporaryDirectory() as directory:
            stage = Path(directory)
            copied = set()
            for line in docker.splitlines():
                match = re.fullmatch(r"COPY (.+) \./", line)
                if not match:
                    continue
                for source in match.group(1).split():
                    source_path = ROOT / source
                    self.assertTrue(source_path.is_file(), source)
                    shutil.copyfile(source_path, stage / source)
                    copied.add(source)
            self.assertTrue({path[1:] for path in ASSETS} <= copied)
            shutil.copyfile(ROOT / "app.py", stage / "app.py")
            spec = importlib.util.spec_from_file_location("estate_holo_staged_app", stage / "app.py")
            staged_app = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(staged_app)
            self.assertEqual(staged_app.HTML.parent, stage)
            original_handler = self.app.Handler
            self.app.Handler = staged_app.Handler
            try:
                for path, expected_mime in ASSETS.items():
                    with self.subTest(path=path):
                        status, mime, body = self.request(path)
                        self.assertEqual((status, mime), (200, expected_mime))
                        self.assertEqual(body, (stage / path[1:]).read_bytes())
                (stage / "szl-space-hologram.js").unlink()
                self.assertEqual(self.request("/szl-space-hologram.js")[0], 503)
            finally:
                self.app.Handler = original_handler


if __name__ == "__main__":
    unittest.main()
