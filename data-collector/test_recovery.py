import unittest
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

import redis

APPLICATION = {"service": "web", "endpoint": "GET:/api/data", "metrics": {"status_code": 200}}


class SketchStore:
    """Redis that can lose its data. Only the commands the collectors use."""

    def __init__(self):
        self.sketches = {}
        self.error = None

    def execute_command(self, command, key, *args):
        if self.error:
            raise self.error
        if command in ("CF.RESERVE", "CMS.INITBYDIM"):
            if key in self.sketches:
                raise redis.ResponseError("key already exists")
            self.sketches[key] = 0
        elif key not in self.sketches and command != "XLEN":
            raise redis.ResponseError("key does not exist")
        elif command == "CMS.INCRBY":
            self.sketches[key] += args[-1]

    def eval(self, _, count, *args):
        for key in args[:count]:
            self.execute_command("XLEN" if "stream" in key or key in (
                "detailed-metrics", "anomaly-alerts") else "CMS.INFO", key)
        return ["success", "{}"]

    def pipeline(self, **_):
        return Batch(self)


class Batch:
    def __init__(self, store):
        self.store = store
        self.commands = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute_command(self, *command):
        self.commands.append(command)

    def execute(self):
        for command in self.commands:
            self.store.execute_command(*command)


class RecoveryTests(unittest.TestCase):
    def start(self, name):
        with patch("redis.Redis"):
            collector = import_module(name)
        store = SketchStore()
        self.enterContext(patch.object(collector, "redis_client", store))
        collector.init_structures(store)
        return collector, store, collector.app.test_client()

    def test_health_check_restores_counters_lost_by_redis(self):
        for name in ("collector", "enhanced_collector"):
            with self.subTest(collector=name):
                _, store, client = self.start(name)
                expected = set(store.sketches)
                self.assertEqual(client.get("/health").status_code, 200)
                store.sketches.clear()
                self.assertEqual(client.get("/health").status_code, 503)
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(set(store.sketches), expected)

    def test_relay_counts_again_after_the_first_lost_write(self):
        collector, store, client = self.start("collector")
        upstream = SimpleNamespace(status_code=200, content=b"", headers={})
        with patch.object(collector, "DEMO_UPSTREAM_URL", "http://demo:3000"), \
             patch.object(collector.requests, "request", return_value=upstream):
            store.sketches.clear()
            for _ in range(3):
                self.assertEqual(client.get("/forward/service-b/api/data").status_code, 200)
        self.assertEqual(store.sketches["status-codes"], 2)

    def test_ingestion_works_again_after_one_retryable_failure(self):
        collector, store, client = self.start("enhanced_collector")
        with patch.object(collector, "API_KEY", None):
            store.sketches.clear()
            self.assertEqual(client.post("/api/metrics", json=APPLICATION).status_code, 503)
            self.assertEqual(client.post("/api/metrics", json=APPLICATION).status_code, 200)

    def test_existing_counts_are_never_reset(self):
        for name in ("collector", "enhanced_collector"):
            with self.subTest(collector=name):
                _, store, client = self.start(name)
                store.sketches["status-codes"] = 42
                del store.sketches["endpoint-frequency"]
                client.get("/health")
                self.assertEqual(store.sketches["status-codes"], 42)
                self.assertEqual(store.sketches["endpoint-frequency"], 0)

    def test_unreachable_or_loading_redis_is_left_alone(self):
        for name in ("collector", "enhanced_collector"):
            for error in (redis.ConnectionError("down"), redis.exceptions.BusyLoadingError("loading")):
                with self.subTest(collector=name, error=error):
                    collector, store, client = self.start(name)
                    store.error = error
                    with patch.object(collector, "init_structures") as init:
                        self.assertEqual(client.get("/health").status_code, 503)
                        init.assert_not_called()


if __name__ == "__main__":
    unittest.main()
