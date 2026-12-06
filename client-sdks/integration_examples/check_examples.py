#!/usr/bin/env python3
"""Run the real example servers against an isolated loopback collector."""

import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


DIRECTORY = Path(__file__).resolve().parent
CANARY = "synthetic-request-canary"
API_KEY = "synthetic-collector-key"
HTTP = build_opener(ProxyHandler({}))


class CollectorHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.posts.put((self.path, self.headers.get("Authorization"), payload))
        if self.server.release.wait(timeout=10):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"accepted"}')


def request(base_url, path, expected_status):
    headers = {"X-User-Id": CANARY, "X-Service-Name": CANARY, "User-Agent": CANARY}
    try:
        response = HTTP.open(Request(base_url + path, headers=headers), timeout=2)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == expected_status, (path, response.status)
        return response.read()


def wait_for_line(lines, text):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=max(0, deadline - time.monotonic()))
        except Empty:
            break
        if text in line:
            return line.strip()
    raise AssertionError(f"Example did not log {text!r}")


def capture_lines(stream, lines):
    for line in stream:
        lines.put(line)


def check_example(command, service, order_template):
    collector = ThreadingHTTPServer(("127.0.0.1", 0), CollectorHandler)
    collector.posts = Queue()
    collector.release = Event()
    collector_thread = Thread(target=collector.serve_forever, daemon=True)
    collector_thread.start()
    environment = {
        **os.environ,
        "PORT": "0",
        "ANOMALY_COLLECTOR_URL": f"http://127.0.0.1:{collector.server_port}",
        "ANOMALY_API_KEY": API_KEY,
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
    }
    try:
        with subprocess.Popen(
            command,
            cwd=DIRECTORY,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as app:
            try:
                lines = Queue()
                Thread(target=capture_lines, args=(app.stdout, lines), daemon=True).start()
                url = wait_for_line(lines, "Listening on ").removeprefix("Listening on ")
                assert json.loads(request(url, "/health", 200))["telemetry"] == "configured"
                request(url, f"/{CANARY}", 404)
                request(url, f"/api/orders/{CANARY}?customer={CANARY}", 200)

                # Python's single worker stays on this request while later metrics queue.
                first = collector.posts.get(timeout=5)
                request(url, "/api/timed-operation", 200)
                request(url, "/api/timed-operation?outcome=fail", 500)
                collector.release.set()
                posts = [first] + [collector.posts.get(timeout=5) for _ in range(2)]

                actual = []
                for path, authorization, payload in posts:
                    assert path == "/api/metrics", path
                    assert authorization == f"Bearer {API_KEY}"
                    assert payload["service"] == service, payload
                    assert CANARY not in json.dumps(payload), payload
                    metrics = payload["metrics"]
                    assert set(metrics) <= {"response_time", "status_code", "payload_size"}, metrics
                    assert metrics["response_time"] >= 0, metrics
                    if service == "express-demo-app":
                        assert type(metrics["payload_size"]) is int and metrics["payload_size"] > 0, metrics
                    actual.append((payload["endpoint"], metrics["status_code"]))
                assert sorted(actual) == [
                    (f"GET:{order_template}", 200),
                    ("GET:/api/timed-operation", 200),
                    ("GET:/api/timed-operation", 500),
                ], actual
                try:
                    unexpected = collector.posts.get(timeout=0.25)
                except Empty:
                    pass
                else:
                    raise AssertionError(f"Unexpected telemetry send: {unexpected!r}")

                collector.shutdown()
                collector.server_close()
                request(url, "/api/timed-operation", 200)
                wait_for_line(lines, "Failed to send metrics")
                request(url, "/api/timed-operation?outcome=fail", 500)
                request(url, "/health", 200)
            finally:
                app.terminate()
                app.wait(timeout=5)
    finally:
        collector.release.set()
        if collector_thread.is_alive():
            collector.shutdown()
        collector.server_close()
        collector_thread.join(timeout=5)
    print(f"{service}: verified slow and down collector, response status and telemetry")


if __name__ == "__main__":
    check_example(
        ["node", "javascript_express_example.js"], "express-demo-app", "/api/orders/:orderId"
    )
    check_example(
        [sys.executable, "python_flask_example.py"], "flask-demo-app", "/api/orders/<order_id>"
    )
