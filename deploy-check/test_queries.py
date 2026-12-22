"""Runs the check's own query through Prometheus. Needs Docker, so it is off unless CHECK_QUERIES=1."""

import json
import os
import subprocess
import unittest

from anomaly_check import Prometheus

IMAGE = "prom/prometheus:v3.5.0"
# One sample a minute from minute 0, counted over the five minutes up to minute 40.
CASES = {
    "steady traffic": (["1000000+60x40"], 300),
    "a new instance counts from zero": (["_x36 7+60x3"], 187),
    "a single error on a new instance": (["_x37 1x2"], 1),
    "one failed scrape as the window opens": (["1000000+60x34 stale 1002160+60x4"], 360),
    "a failed scrape, then a restart: counts from the restart": (["1000000+60x34 stale 1002160 5+60x3"], 185),
    "a longer gap as the window opens": (["1000000+60x29 _x6 1002160+60x4"], 660),
    "restarted in place": (["1000000+60x34 stale 5+60x4"], 245),
    "restarted, then passed its old value": (["240x34 stale 5+60x4"], 245),
    "an instance that stopped before the window": (["1000000+60x30 stale"], 0),
    "old and new instances together": (["1000000+60x33 stale", "_x36 7+60x3"], 187),
    "no data": ([], 0),
}


@unittest.skipUnless(os.getenv("CHECK_QUERIES") == "1", "set CHECK_QUERIES=1 to run with Docker")
class QueryTests(unittest.TestCase):
    def test_query_counts_what_really_happened(self):
        query = Prometheus("http://unused", "", "http_requests_total", "status", 'job="shop"').query('=~"5.."', 300)
        tests = [{
            "name": name, "interval": "1m",
            "input_series": [
                {"series": f'http_requests_total{{job="shop",status="500",pod="{pod}"}}', "values": values}
                for pod, values in enumerate(series)
            ],
            "promql_expr_test": [{
                "expr": query, "eval_time": "40m", "exp_samples": [{"labels": "{}", "value": expected}],
            }],
        } for name, (series, expected) in CASES.items()]
        done = subprocess.run(
            ["docker", "run", "--rm", "-i", "--network", "none", "--entrypoint", "sh", IMAGE, "-c",
             "cat > /tmp/tests.yml && promtool test rules /tmp/tests.yml"],
            input=json.dumps({"fuzzy_compare": True, "tests": tests}), capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
