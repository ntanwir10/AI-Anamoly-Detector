import http.client
import json
import threading
import unittest
from urllib.parse import parse_qs, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, call, patch

import redis

import prometheus_pilot as pilot


DATA = {"method": "GET", "route": "/api/data", "status": "200", "instance": "one"}
ERROR = {"method": "GET", "path": "/api/error", "code": "500", "instance": "two"}
UNKNOWN = {"status": "418", "instance": "three"}


def response(timestamp, *series):
    return json.dumps({
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [
                {"metric": {"__name__": pilot.QUERY, **labels}, "value": [timestamp, count]}
                for labels, count in series
            ],
        },
    }).encode()


class PilotTest(unittest.TestCase):
    def test_fetches_measured_windows_from_mock_provider(self):
        replies = iter([
            response(100.5, (DATA, "75"), (ERROR, "5"), (UNKNOWN, "1")),
            response(105.5, (UNKNOWN, "2"), (ERROR, "6"), (DATA, "78")),
            response(110.5),
        ])
        paths = []

        class Provider(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(next(replies))

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                client = Mock()
                url = pilot.query_url(f"http://127.0.0.1:{server.server_port}/api/v1/query")
                baseline, current, empty = (pilot.poll_snapshot(url, 2) for _ in range(3))
                self.assertEqual(pilot.publish_window(client, None, baseline), "baseline")
                self.assertEqual(pilot.publish_window(client, baseline, current), "published")
                self.assertEqual(pilot.publish_window(client, current, empty), "empty")
            finally:
                server.shutdown()
                thread.join()

        self.assertEqual(paths, ["/api/v1/query?query=http_requests_total"] * 3)
        client.xadd.assert_called_once()
        args, options = client.xadd.call_args
        self.assertEqual(args[0], "prometheus-system-fingerprints")
        self.assertEqual(options, {"maxlen": 600, "approximate": False})
        fields = args[1].copy()
        vector = json.loads(fields.pop("data"))
        self.assertEqual(fields, {
            "schema_version": "1", "window_start_ms": 100500,
            "window_end_ms": 105500, "sample_count": 5,
        })
        self.assertEqual(vector, [0.6, 0.2, 0, 0, 0, 0, 0, 0.6, 0, 0.2, 0, 0, 0, 0, 0, 0.2, 0, 0, 0, 1])

    def test_every_error_code_counts_toward_a_monitored_feature(self):
        for status, feature in (("422", "400"), ("4xx", "400"), ("504", "500"), ("501", "500"),
                                ("5xx", "500"), ("503", "503"), ("304", None), (None, None)):
            with self.subTest(status=status):
                client = Mock()
                series = {"method": "GET", "route": "/other", **({"status": status} if status else {})}
                before, after = (pilot.parse_snapshot(response(at, (series, count)))
                                 for at, count in ((100, "0"), (105, "10")))
                self.assertEqual(pilot.publish_window(client, before, after), "published")
                shares = json.loads(client.xadd.call_args.args[1]["data"])[7:19]
                expected = [float(code == feature) for code in pilot.STATUSES]
                self.assertEqual(shares, expected)

    def test_idle_reset_and_changed_series_skip_windows(self):
        client = Mock()
        baseline = pilot.parse_snapshot(response(100, (DATA, "10"), (ERROR, "10")))
        cases = [
            (response(100, (DATA, "10"), (ERROR, "10")), "idle"),
            (response(105, (DATA, "10"), (ERROR, "10")), "idle"),
            (response(105, (DATA, "30"), (ERROR, "1")), "reset"),
            (response(99, (DATA, "30"), (ERROR, "20")), "reset"),
            (response(105, (DATA, "30")), "reset"),
            (response(105, (DATA, "30"), (ERROR, "10"), (UNKNOWN, "20")), "reset"),
        ]
        for body, state in cases:
            with self.subTest(state=state, body=body):
                self.assertEqual(pilot.publish_window(client, baseline, pilot.parse_snapshot(body)), state)
        client.xadd.assert_not_called()

    def test_rejects_failed_or_malformed_responses(self):
        for body in [
            b"not JSON",
            b'{"status":"error"}',
            b'{"status":"success","data":{"resultType":"matrix","result":[]}}',
            b'{"status":"success","warnings":["partial"],"data":{"resultType":"vector","result":[]}}',
            response(100, (DATA, "5"), (DATA, "6")),
            response(100, (DATA, "NaN")),
            response(100, (DATA, "1.5")),
            response(100, (DATA, "-1")),
            response("100", (DATA, "1")),
            response(100, (DATA, 1)),
        ]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                pilot.parse_snapshot(body)

    def test_http_failure_and_response_limit(self):
        url = pilot.query_url("https://example.org/api/v1/query")
        with patch.object(http.client, "HTTPSConnection") as connect:
            connection = connect.return_value
            reply = connection.getresponse.return_value.__enter__.return_value
            reply.status = 302
            with self.assertRaisesRegex(ValueError, "HTTP status 302"):
                pilot.poll_snapshot(url, 3)
            reply.read.assert_not_called()
            reply.status = 200
            reply.read.return_value = bytes(pilot.MAX_RESPONSE_BYTES + 1)
            with self.assertRaisesRegex(ValueError, "exceeds 1 MiB"):
                pilot.poll_snapshot(url, 3)
            connect.assert_called_with("example.org", None, timeout=3, context=None)

    def test_uses_verified_https_and_scopes_prometheus_job(self):
        url = pilot.query_url("https://example.org/api/v1/query")
        tls = Mock()
        with patch.object(http.client, "HTTPSConnection") as connect:
            connection = connect.return_value
            reply = connection.getresponse.return_value.__enter__.return_value
            reply.status = 200
            reply.read.return_value = response(100, (DATA, "1"))
            pilot.poll_snapshot(url, 3, job='test"job', token="test-token", tls=tls)
            connect.assert_called_once_with("example.org", None, timeout=3, context=tls)
            method, target = connection.request.call_args.args
            self.assertEqual(method, "GET")
            self.assertEqual(parse_qs(urlsplit(target).query), {"query": [r'http_requests_total{job="test\"job"}']})
            self.assertEqual(connection.request.call_args.kwargs["headers"]["Authorization"], "Bearer test-token")

        with self.assertRaisesRegex(ValueError, "requires HTTPS"):
            pilot.poll_snapshot(pilot.query_url("http://example.org/api/v1/query"), 3, token="test-token")

    def test_errors_back_off_and_force_new_baseline(self):
        snapshots = [pilot.parse_snapshot(response(t, (DATA, str(t)))) for t in range(100, 108)]
        client = Mock()
        client.xadd.side_effect = [redis.ConnectionError(), None]
        polls = [snapshots[0], TimeoutError(), ValueError(), snapshots[3], snapshots[4], snapshots[5], snapshots[6]]
        with patch.object(pilot, "poll_snapshot", side_effect=polls), \
                patch.object(pilot.time, "sleep", side_effect=[None] * 6 + [KeyboardInterrupt]) as sleep, \
                self.assertLogs(pilot.LOGGER, level="INFO") as health, self.assertRaises(KeyboardInterrupt):
            pilot.collect(client, Mock(), 2, 5)

        self.assertEqual(sleep.call_args_list, [call(s) for s in [5, 5, 10, 5, 5, 5, 5]])
        self.assertEqual(client.xadd.call_count, 2)
        window = client.xadd.call_args.args[1]
        self.assertEqual((window["window_start_ms"], window["window_end_ms"]), (105000, 106000))
        states = ("baseline", "provider_error", "provider_error", "baseline", "redis_error", "baseline", "published")
        self.assertEqual(len(health.output), len(states))
        for state, log in zip(states, health.output):
            self.assertIn(f"status={state}", log)
        self.assertEqual(client.set.call_args_list, [
            call("prometheus-source-health", state, ex=expiry)
            for state, expiry in zip(states, (15, 15, 17, 15, 15, 15, 15))
        ])
        self.assertEqual(client.mock_calls[-2].args[0], "prometheus-system-fingerprints")
        self.assertEqual(client.mock_calls[-1], call.set("prometheus-source-health", "published", ex=15))

    def test_configuration_is_validated(self):
        for url in ("", "ftp://example.org/api/v1/query", "https://user:pass@example.org/api/v1/query",
                    "https://example.org", "http://example.org:0/api/v1/query", "https://example.org/api/v1/query?query=x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                pilot.query_url(url)
        for value in ("garbage", "NaN", "0", "61"):
            with self.subTest(value=value), patch.dict("os.environ", {"PROMETHEUS_TEST_SECONDS": value}):
                with self.assertRaises(ValueError):
                    pilot.seconds("PROMETHEUS_TEST_SECONDS", "5")


if __name__ == "__main__":
    unittest.main()
