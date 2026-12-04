"""HTTP forwarding through fake Jupyter, including chunked binary transfers and timeouts."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import threading
import time
from unittest.mock import patch

from kgl.core.errors import ConnectionLost, SubmittedTimeout

from kgl.proxy.forward import make_forward_server
from .support import FakeEnvTest


class ForwardTests(FakeEnvTest):
    def setUp(self):
        super().setUp()
        self.slow_post_hits = 0
        test_case = self

        class Service(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/readyz":
                    payload = b'{"status":"ready"}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_error(404)

            def do_POST(self):
                if self.path == "/slow":
                    test_case.slow_post_hits += 1
                    delay = float(self.headers.get("X-Delay", "0"))
                    data = self.rfile.read(int(self.headers["Content-Length"]))
                    time.sleep(delay)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.path != "/echo?q=1":
                    return self.send_error(404)
                data = self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(201)
                self.send_header("X-Request-ID", self.headers["X-Request-ID"])
                self.end_headers()
                self.wfile.write(data)

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        self.proxy = make_forward_server(
            self.rt, self.upstream.server_port, "127.0.0.1", 0, upstream_timeout=0.4,
        )
        for server in (self.upstream, self.proxy):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def post(self, body=b"x", path="/echo?q=1", **headers):
        conn = HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=15)
        try:
            conn.request("POST", path, body, {"X-Request-ID": "example", **headers})
            reply = conn.getresponse()
            return reply.status, reply.getheader("X-Request-ID"), reply.read()
        finally:
            conn.close()

    def test_readyz_binary_roundtrip_temp_cleanup_and_upstream_status(self):
        conn = HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=15)
        try:
            conn.request("GET", "/readyz")
            reply = conn.getresponse()
            self.assertEqual((reply.status, reply.read()), (200, b'{"status":"ready"}'))
        finally:
            conn.close()

        before_tmp = set(Path("/tmp").glob("kgl-forward-*"))
        for body in (b"", b"hello", bytes(range(256)) * 9):
            self.assertEqual(self.post(body), (201, "example", body))
        after_tmp = set(Path("/tmp").glob("kgl-forward-*"))
        self.assertEqual(after_tmp - before_tmp, set())
        self.assertEqual(self.post(path="/missing")[0], 404)

    def test_rejects_bad_headers_and_size_before_execution(self):
        count = len(self.server.executed)
        self.assertEqual(self.post(Host="bad.invalid")[0], 400)
        self.assertEqual(self.post(Origin="http://bad.invalid")[0], 403)
        self.assertEqual(self.post(**{"Content-Length": str(self.settings.request_bytes + 1)})[0], 413)
        self.assertEqual(len(self.server.executed), count)

    def test_slow_upstream_both_sides_of_timeout_and_no_post_retry(self):
        # Below configured 0.4s upstream timeout -> 200 OK
        status, _, body = self.post(b"fast", path="/slow", **{"X-Delay": "0.05"})
        self.assertEqual((status, body), (200, b"fast"))
        self.assertEqual(self.slow_post_hits, 1)

        # Above configured 0.4s upstream timeout -> 504 and POST is NOT retried
        status, _, body = self.post(b"too-slow", path="/slow", **{"X-Delay": "0.8"})
        self.assertEqual(status, 504)
        self.assertEqual(json.loads(body)["error"]["code"], "outcome_unknown")
        self.assertEqual(self.slow_post_hits, 2)

    def test_outer_deadline_before_and_after_dispatch(self):
        proxy = make_forward_server(self.rt, self.upstream.server_port, "127.0.0.1", 0,
                                    upstream_timeout=3, runtime_timeout=0.5)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        with patch.object(self, "proxy", proxy):
            with self.rt._lock:
                status, _, body = self.post(path="/slow")
            self.assertEqual(status, 504)
            self.assertEqual(json.loads(body)["error"]["code"], "request_not_sent")
            self.assertEqual(self.slow_post_hits, 0)
            status, _, body = self.post(path="/slow", **{"X-Delay": "1"})
            self.assertEqual(status, 504)
            self.assertEqual(json.loads(body)["error"]["code"], "outcome_unknown")
            self.assertEqual(self.slow_post_hits, 1)

    def test_large_post_upload_failure_never_reaches_service(self):
        payload = bytes(self.settings.chunk_kb * 1024 + 1)
        for error, expected in [(SubmittedTimeout("upload timeout"), 504),
                                (ConnectionLost("upload reply lost", sent=True), 503)]:
            with self.subTest(error=error), patch("kgl.proxy.forward.upload_file", side_effect=error):
                status, _, body = self.post(payload, path="/slow")
                self.assertEqual(status, expected)
                self.assertEqual(json.loads(body)["error"]["code"], "request_not_sent")
                self.assertEqual(self.slow_post_hits, 0)

    def test_connection_loss_returns_error_and_next_request_succeeds(self):
        with patch.object(self.rt, "call", side_effect=ConnectionLost("connection unavailable")):
            status, _, body = self.post()
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"]["code"], "request_not_sent")
        self.server.fail_next_execute = True
        status, _, body = self.post()
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"]["code"], "outcome_unknown")
        self.assertEqual(self.post()[0], 201)
