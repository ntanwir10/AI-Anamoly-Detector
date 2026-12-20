import json
import os
import subprocess
import sys
import tempfile
import unittest
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

import redis


class IngestionTests(unittest.TestCase):
    def setUp(self):
        with patch("redis.Redis"):
            self.collector = import_module("enhanced_collector")
        self.client = self.collector.app.test_client()
        self.store = self.enterContext(patch.object(self.collector, "redis_client"))
        self.enterContext(patch.object(self.collector, "API_KEY", None))
        self.store.eval.side_effect = lambda *args: ["success", args[-3]]
        self.application = {
            "service": "web", "endpoint": "GET:/health?token=secret", "source_service": "gateway",
            "timestamp": "2026-12-05T02:00:00+01:00",
            "metrics": {"status_code": 204, "response_time": 520, "safe": 9.5,
                        "private": {"payload": "secret"}},
        }
        self.business = {
            "metric_name": "orders", "value": 3, "expected_range": [4, 8], "service": "checkout",
            "timestamp": "2026-12-05T01:00:00Z", "metadata": {"email": "secret"},
        }
        self.log = {
            "log_level": "error", "service": "web", "message": "secret",
            "timestamp": "2026-12-05T01:00:00Z", "context": {"id": "secret"},
        }

    def test_mixed_invalid_batches_are_rejected_before_redis(self):
        for invalid in (None, {"type": []}, {"type": "invalid"}, {"type": "business", "value": 3},
                        {"type": "business", **self.business, "service": {}},
                        {"type": "business", **self.business, "expected_range": [8, 4]}):
            with self.subTest(invalid=invalid):
                response = self.client.post("/api/batch", json={"metrics": [self.application, invalid]})
                self.assertEqual(response.status_code, 400)
                self.assertTrue(response.json["error"].startswith("metrics[1]"))
        self.store.eval.assert_not_called()

    def test_bad_json_types_values_and_size(self):
        for body in ("[1]", '{"x": 1, "x": 2}', '{"x": NaN}', '{"x": Infinity}',
                     '{"x": 1e999}', '{"x": "\\ud800"}', "null", "{"):
            with self.subTest(body=body):
                response = self.client.post("/api/metrics", data=body, content_type="application/json")
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post("/api/batch", json={"metrics": []}).status_code, 400)
        self.assertEqual(self.client.post(
            "/api/batch", json={"metrics": [self.application] * 101}
        ).status_code, 400)
        self.assertEqual(self.client.post(
            "/api/metrics", json={**self.application, "metrics": {"status_code": True}}
        ).status_code, 400)
        self.assertEqual(self.client.post(
            "/api/metrics", data=b" " * (self.collector.MAX_BODY_BYTES + 1),
            content_type="application/json",
        ).status_code, 413)
        self.assertEqual(self.client.post(
            "/api/metrics", data=b" " * (self.collector.MAX_BODY_BYTES + 1),
            content_type="application/json",
            environ_overrides={"CONTENT_LENGTH": "", "wsgi.input_terminated": True},
        ).status_code, 413)
        self.assertEqual(self.client.post("/api/metrics", data="{}").status_code, 415)
        self.store.eval.assert_not_called()

    def test_batch_uses_identical_writes_and_bounded_private_fields(self):
        records = [
            ("application", "/api/metrics", self.application),
            ("business", "/api/business-metrics", self.business),
            ("log", "/api/logs", self.log),
        ]
        for kind, route, payload in records:
            with self.subTest(kind=kind):
                response = self.client.post(route, json=payload)
                self.assertEqual(response.json["status"], "success")
                if kind == "business":
                    self.assertTrue(response.json["anomaly_detected"])
        single_writes = sum(
            (json.loads(call.args[-2]) for call in self.store.eval.call_args_list), []
        )
        response = self.client.post("/api/batch", json={
            "metrics": [{"type": kind, **payload} for kind, _, payload in records],
        })
        self.assertEqual(response.json["processed"], 3)
        self.assertEqual(response.json["errors"], [])
        self.assertEqual(json.loads(self.store.eval.call_args.args[-2]), single_writes)
        self.assertNotIn("secret", json.dumps(single_writes))
        self.assertIn(["CMS.INCRBY", "endpoint-frequency", "GET:/health", 1], single_writes)
        self.assertIn(["CMS.INCRBY", "response-times", "slow", 1], single_writes)
        self.assertIn(["CF.ADDNX", "service-calls", "gateway:web"], single_writes)
        alerts = [
            dict(zip(command[5::2], command[6::2])) for command in single_writes
            if command[:2] == ["XADD", "anomaly-alerts"]
        ]
        self.assertEqual([(alert["kind"], alert["source"], alert["service"]) for alert in alerts],
                         [("rule", "business-rule", "checkout"), ("rule", "log-rule", "web")])
        for command in single_writes:
            if command[0] == "XADD":
                limit = self.collector.STREAM_LIMITS[command[1]]
                self.assertEqual(command[2:5], ["MAXLEN", limit, "*"])
                if command[1] != "anomaly-alerts":
                    self.assertEqual(command[-2:], ["timestamp", "2026-12-05T01:00:00Z"])

    def test_key_uses_canonical_payload_and_redis_response(self):
        headers = {"Idempotency-Key": "some-request"}
        first = self.client.post("/api/metrics", json=self.application, headers=headers)
        first_call = self.store.eval.call_args.args
        self.store.eval.side_effect = None
        self.store.eval.return_value = ["success", first.data.decode()]
        second = self.client.post("/api/metrics", data=json.dumps(self.application, indent=2),
                                  content_type="application/json", headers=headers)
        self.assertEqual(first.data, second.data)
        second_call = self.store.eval.call_args.args
        self.assertEqual(first_call[-6:-3], second_call[-6:-3])
        self.assertEqual(second_call[-4], 86400)
        self.assertNotIn("some-request", second_call[-6])

        self.store.eval.return_value = ["conflict"]
        response = self.client.post("/api/metrics", json={**self.application, "service": "other"},
                                    headers=headers)
        self.assertEqual(response.status_code, 409)
        self.assertNotEqual(first_call[-5], self.store.eval.call_args.args[-5])
        response = self.client.post("/api/metrics", json={}, headers=headers)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.store.eval.call_args.args[-2], "")

        self.store.eval.return_value = ["invalid", '{"error":"service is required"}']
        response = self.client.post("/api/metrics", json={}, headers=headers)
        self.assertEqual(response.status_code, 400)

        self.store.eval.return_value = ["unavailable"]
        response = self.client.post("/api/metrics", json=self.application, headers=headers)
        self.assertEqual(response.status_code, 503)

        self.store.eval.reset_mock()
        response = self.client.post("/api/metrics", json=self.application,
                                    headers={"Idempotency-Key": "x" * 129})
        self.assertEqual(response.status_code, 400)
        self.store.eval.assert_not_called()

    def test_auth_and_readiness(self):
        with patch.object(self.collector, "API_KEY", "configured-token"):
            for route in ("/api/metrics", "/api/business-metrics", "/api/logs", "/api/batch"):
                self.assertEqual(self.client.post(route, json={}).status_code, 401)
            for route in ("/config", "/metrics"):
                self.assertEqual(self.client.get(route).status_code, 401)
            self.store.eval.assert_not_called()
            response = self.client.post("/api/metrics", json=self.application, headers={
                "Authorization": "Bearer configured-token",
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.client.get("/health").status_code, 200)
        pipeline = self.store.pipeline.return_value.__enter__.return_value
        pipeline.execute.side_effect = redis.ResponseError("fixture private Redis details")
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"fixture", response.data)
        checks = [call.args for call in pipeline.execute_command.call_args_list]
        self.assertIn(("CMS.INFO", "response-times"), checks)
        self.assertIn(("XLEN", "anomaly-alerts"), checks)

    def test_scrape_stream_lengths_are_gauges(self):
        self.store.execute_command.return_value = ["width", 1000, "depth", 10, "count", 9]
        self.store.xlen.return_value = 3
        response = self.client.get("/metrics")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"# TYPE anomaly_detector_endpoint_events_total counter", response.data)
        self.assertIn(b"anomaly_detector_status_events_total 9", response.data)
        self.assertIn(b"# TYPE anomaly_detector_fingerprints_entries gauge", response.data)
        self.assertIn(b"anomaly_detector_detailed_metrics_entries 3", response.data)

    def test_required_api_key_fails_at_startup(self):
        env = {**os.environ, "REQUIRE_API_KEY": "1", "API_KEY": " ", "API_KEY_FILE": ""}
        result = subprocess.run(
            [sys.executable, "-B", self.collector.__file__],
            env=env, capture_output=True, timeout=5,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"API_KEY is required when REQUIRE_API_KEY=1", result.stderr)

    def test_key_file_takes_precedence_and_fails_closed_if_unreadable(self):
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            env = {"API_KEY_FILE": str(key_file), "REQUIRE_API_KEY": "1",
                   "API_KEY": "fallback"}
            with patch.dict(os.environ, env):
                with self.assertRaisesRegex(RuntimeError, "API_KEY_FILE could not be read"):
                    self.collector.load_api_key()
                key_file.write_text("  file-key\n", encoding="utf-8")
                self.assertEqual(self.collector.load_api_key(), "file-key")


if __name__ == "__main__":
    unittest.main()
