import json
import os
import unittest
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import call, patch

import redis
import requests


class DemoForwardingTests(unittest.TestCase):
    def test_forwarding_requires_configured_demo_service(self):
        with patch.dict(os.environ, {"DEMO_UPSTREAM_URL": ""}), patch("redis.Redis"):
            collector = import_module("collector")

        client = collector.app.test_client()
        demo_route = "/forward/service-b/api/data"
        with patch.object(collector.requests, "request") as forward:
            self.assertEqual(client.get(demo_route).status_code, 404)
            forward.assert_not_called()

            with patch.object(collector, "DEMO_UPSTREAM_URL", "http://demo:3000"):
                self.assertEqual(client.get("/forward/unknown/api/data").status_code, 404)
                forward.assert_not_called()

                forward.return_value = SimpleNamespace(
                    status_code=200, content=b"fixture", headers={}
                )
                response = client.get(demo_route)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, b"fixture")
                self.assertEqual(forward.call_args.args, ("GET", "http://demo:3000/api/data"))
                self.assertIs(forward.call_args.kwargs["allow_redirects"], False)

    def test_enhanced_collector_never_forwards(self):
        with patch.dict(os.environ, {"DEMO_UPSTREAM_URL": "http://demo:3000"}), patch("redis.Redis"):
            collector = import_module("enhanced_collector")
        with patch("requests.request") as forward:
            response = collector.app.test_client().get("/forward/service-b/api/data")
        self.assertEqual(response.status_code, 404)
        forward.assert_not_called()

    def test_demo_counts_survive_topology_failure_and_include_transport_errors(self):
        with patch("redis.Redis"):
            collector = import_module("collector")
        client = collector.app.test_client()
        with patch.object(collector, "DEMO_UPSTREAM_URL", "http://demo:3000"), \
             patch.object(collector, "redis_client") as client_redis, \
             patch.object(collector.requests, "request") as forward:
            counts = client_redis.pipeline.return_value.__enter__.return_value
            client_redis.execute_command.side_effect = redis.ResponseError("fixture topology failure")
            forward.return_value = SimpleNamespace(
                status_code=200, content=b"fixture", headers={
                    "Content-Type": "application/json", "Cache-Control": "no-store",
                    "Connection": "X-Internal", "X-Internal": "fixture",
                },
            )
            route = "/forward/service-b/api/users"
            response = client.delete(route + "?id=1&id=2", data=b"{}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertNotIn("X-Internal", response.headers)
            self.assertEqual(forward.call_args.kwargs["params"], b"id=1&id=2")
            self.assertEqual(forward.call_args.kwargs["data"], b"{}")
            self.assertEqual(counts.execute_command.call_args_list, [
                call("CMS.INCRBY", "endpoint-frequency", "DELETE:/api/users", 1),
                call("CMS.INCRBY", "status-codes", "200", 1),
            ])
            counts.execute.assert_called_once()

            forward.side_effect = requests.Timeout
            self.assertEqual(client.get(route).status_code, 502)
            counts.execute_command.assert_called_with("CMS.INCRBY", "status-codes", "599", 1)

    def test_enhanced_rule_alerts_retain_safe_summaries(self):
        with patch("redis.Redis"):
            collector = import_module("enhanced_collector")
        client = collector.app.test_client()
        with patch.object(collector, "API_KEY", None), patch.object(collector, "redis_client") as client_redis:
            client_redis.eval.side_effect = lambda *args: ["success", args[-3]]
            response = client.post("/api/business-metrics", json={
                "metric_name": "fixture-revenue", "value": 545, "expected_range": [0, 99],
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json["anomaly_detected"])
            response = client.post("/api/logs", json={
                "log_level": "ERROR", "service": "fixture-service", "message": "fixture-private-content",
            })
            self.assertEqual(response.status_code, 200)
            alerts = []
            for invocation in client_redis.eval.call_args_list:
                for command in json.loads(invocation.args[-2]):
                    if command[:2] == ["XADD", "anomaly-alerts"]:
                        self.assertEqual(command[2:5], ["MAXLEN", 100, "*"])
                        alerts.append(dict(zip(command[5::2], command[6::2])))
            self.assertEqual(alerts, [
                {"message": "Business metric outside expected range", "severity": "high",
                 "kind": "rule", "source": "business-rule"},
                {"message": "Critical application log detected", "severity": "high",
                 "kind": "rule", "source": "log-rule", "service": "fixture-service"},
            ])


if __name__ == "__main__":
    unittest.main()
