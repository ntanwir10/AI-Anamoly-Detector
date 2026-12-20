import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

import anomaly_check as check

STEADY = [(10, 1000)] * 15


def verdict(before, after, min_requests=100):
    return check.judge("errors", before, after, min_requests)


class JudgeTests(unittest.TestCase):
    def test_healthy_and_improved_deploys_pass(self):
        for before, after in (
            (STEADY, (50, 5000)), (STEADY, (0, 5000)), ([(0, 1000)] * 15, (0, 5000)),
            ([(400, 1000)] * 15, (50, 5000)),  # A fix shipped during an incident.
            ([(0, 1000)] * 12 + [(400, 1000)] * 3, (40, 5000)),  # A short spike, now over.
            ([(50, 1000)] * 15, (10, 100)),  # 10% instead of 5% can be chance in 100 requests.
        ):
            with self.subTest(after=after):
                self.assertEqual(verdict(before, after)["result"], "pass")

    def test_worse_deploys_fail(self):
        for before, after in (
            (STEADY, (250, 5000)), (STEADY, (10, 100)), (STEADY, (5000, 5000)),
            ([(50, 1000)] * 15, (1000, 5000)), ([(450, 1000)] * 15, (5000, 5000)),
        ):
            with self.subTest(after=after):
                self.assertEqual(verdict(before, after)["result"], "fail")

    def test_outage_fails_even_with_little_or_uneven_data(self):
        self.assertEqual(verdict([], (5, 5))["result"], "fail")
        self.assertEqual(verdict(STEADY, (6, 6))["result"], "fail")
        self.assertEqual(verdict([(0, 100), (90, 100)] * 5, (500, 500))["result"], "fail")
        self.assertEqual(verdict([(0, 1000)] * 12 + [(400, 1000)] * 3, (900, 1000))["result"], "fail")

    def test_says_so_when_it_cannot_tell(self):
        for before, after, reason in (
            (STEADY, (0, 0), "may be down"),
            (STEADY, (4, 99), "fewer than 100 requests after"),
            (STEADY, (4, 10), "fewer than 100 requests after"),
            ([(0, 99)], (0, 5000), "fewer than 100 requests before"),
            ([], (0, 5000), "fewer than 100 requests before"),
            ([], (0, 0), "check the selector"),
            ([(0, 50)], (0, 0), "fewer than 100 requests after"),
            ([(0, 1000)] * 12 + [(400, 1000)] * 3, (1500, 5000), "too uneven"),
        ):
            with self.subTest(reason=reason, after=after):
                result = verdict(before, after)
                self.assertEqual(result["result"], "unsure")
                self.assertIn(reason, result["reason"])

    def test_a_pass_never_hides_a_large_rise(self):
        for spike in range(0, 1001, 50):
            for failing in range(20, 101, 5):
                before = [(10, 1000)] * 12 + [(spike, 1000)] * 3
                normal = check.usual(before)[0]
                result = verdict(before, (failing * 50, 5000))
                if result["result"] == "pass":
                    self.assertLessEqual(failing / 100, max(normal, 0.01) + check.WIDEST_MARGIN + 1e-9)

    def test_uneven_history_widens_the_limit_but_chance_does_not(self):
        quiet = [(0, 12), (1, 12), (0, 12), (0, 12), (1, 12)] * 6
        self.assertAlmostEqual(check.usual(quiet)[1], 0.0)
        self.assertGreater(check.usual([(0, 1000), (100, 1000)] * 5)[1], 0.04)


class CommandTests(unittest.TestCase):
    def run_check(self, *arguments, **environment):
        clean = {key: value for key, value in os.environ.items() if not key.startswith("PROMETHEUS_")}
        return subprocess.run(
            [sys.executable, check.__file__, *arguments], env={**clean, **environment},
            capture_output=True, text=True, timeout=20,
        )

    def test_exit_codes_tell_a_bad_deploy_from_a_broken_check(self):
        for arguments, code, text in (
            (("--before", "1000/100000", "--after", "9/900"), 0, "PASS"),
            (("--before", "1000/100000", "--after", "45/900"), 1, "FAIL"),
            (("--before", "10/1000", "--after", "1/40"), 2, "UNSURE"),
            (("--before", "3/900", "400/900", "2/900", "--after", "300/900"), 2, "uneven"),
            (("--unknown",), 3, "unrecognized"),
            ((), 3, "give --prometheus"),
            (("--before", "1/10"), 3, "give --prometheus"),
            (("--before", "1/10", "--after", "11/10"), 3, "not errors/requests"),
            (("--before", "1/10", "--after", "-1/10"), 3, "ERROR"),
            (("--before", "1/10", "--after", "1/10", "--min-requests", "0"), 3, "at least 1"),
            (("--before", "1/10", "--after", "1/10", "--min-requests", "x"), 3, "invalid int"),
            (("--before", "1/10", "--after", "1/10", "--listen", "127.0.0.1:0"), 3, "needs --prometheus"),
            (("--prometheus", "http://127.0.0.1:1"), 3, "could not reach"),
            (("--prometheus", "file:///etc/passwd"), 3, "http(s) address"),
            (("--prometheus", "https://user:pw@example.test"), 3, "http(s) address"),
            (("--prometheus", "http://example.test", "--before", "5x"), 3, "not a duration"),
            (("--prometheus", "http://example.test", "--before", "5m"), 3, "at least 10m"),
            (("--prometheus", "http://example.test", "--after", "119s"), 3, "at least 2m"),
            (("--prometheus", "http://example.test", "--metric", "a{}"), 3, "not a Prometheus name"),
            (("--prometheus", "http://example.test", "--listen", "8080"), 3, "--listen must look like"),
        ):
            with self.subTest(arguments=arguments):
                done = self.run_check(*arguments)
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertIn(text, done.stdout + done.stderr)

    def test_a_crash_is_not_reported_as_a_bad_deploy(self):
        script = (
            "import json, runpy, sys; json.dumps = None; "
            f"sys.argv = ['x', '--before', '1/900', '--after', '1/900', '--json']; runpy.run_path({check.__file__!r}, run_name='__main__')"
        )
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 3)
        self.assertIn("unexpected TypeError", done.stderr)

    def test_json_has_the_numbers_behind_the_verdict(self):
        done = self.run_check("--before", "1000/100000", "--after", "45/900", "--json")
        body = json.loads(done.stdout)
        self.assertEqual((done.returncode, body["result"]), (1, "fail"))
        self.assertEqual(body["checks"][0]["after"], {"errors": 45, "requests": 900, "share": 0.05})
        self.assertAlmostEqual(body["checks"][0]["fails_above"], 0.03)

    def test_token_is_refused_over_http_and_never_printed(self):
        done = self.run_check("--prometheus", "http://example.test", PROMETHEUS_TOKEN="private-value")
        self.assertEqual(done.returncode, 3)
        self.assertIn("needs an https address", done.stderr)
        self.assertNotIn("private-value", done.stdout + done.stderr)
        done = self.run_check("--prometheus", "https://example.test", PROMETHEUS_TOKEN_FILE="/nonexistent")
        self.assertIn("could not be read", done.stderr)
        done = self.run_check("--prometheus", "https://example.test", PROMETHEUS_TOKEN="a\nb")
        self.assertIn("invalid characters", done.stderr)


class FakePrometheus(BaseHTTPRequestHandler):
    """Answers by status matcher: (errors, requests) per step before, and in total after."""

    before = {"total": 1000, "5..": 10, "4..": 20}
    after = {"total": 5000, "5..": 50, "4..": 100}
    raw = None
    seen = []

    def do_GET(self):
        url = urlsplit(self.path)
        params = {key: values[0] for key, values in parse_qs(url.query).items()}
        self.seen.append((url.path, params, self.headers.get("Authorization")))
        if self.raw:
            status, headers, body = self.raw
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
            return
        kind = next((name for name in ("5..", "4..") if f'"{name}"' in params["query"]), "total")
        if url.path.endswith("query_range"):
            times = range(int(params["start"]), int(params["end"]) + 1, int(params["step"]))
            result = [{"metric": {}, "values": [[at, str(self.before[kind])] for at in times]}]
            empty = self.before[kind] is None
        else:
            result = [{"metric": {}, "value": [float(params["time"]), f"{self.after[kind]}.3"]}]
            empty = self.after[kind] is None
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"status": "success", "data": {"result": [] if empty else result}}).encode())

    def log_message(self, *_):
        pass


class PrometheusTests(unittest.TestCase):
    def start(self, **settings):
        handler = type("Handler", (FakePrometheus,), {"seen": [], **settings})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return handler, f"http://127.0.0.1:{server.server_port}"

    def run_check(self, url, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with patch.dict(os.environ), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            for name in ("PROMETHEUS_TOKEN", "PROMETHEUS_TOKEN_FILE"):
                os.environ.pop(name, None)
            code = check.main(["--prometheus", url, *arguments])
        return code, output.getvalue() + errors.getvalue()

    def test_healthy_deploy_passes_both_kinds_of_error(self):
        _, url = self.start()
        code, text = self.run_check(url)
        self.assertEqual(code, check.PASS)
        self.assertEqual(text.count("PASS"), 2)
        self.assertIn("15,000 before", text)

    def test_server_or_client_errors_alone_fail_the_deploy(self):
        for kind, name in (("5..", "FAIL: server errors"), ("4..", "FAIL: client errors")):
            with self.subTest(kind=kind):
                _, url = self.start(after={**FakePrometheus.after, kind: 1500})
                code, text = self.run_check(url)
                self.assertEqual(code, check.FAIL)
                self.assertIn(name, text)
                self.assertEqual(text.count("FAIL"), 1)
        self.assertEqual(self.run_check(url, "--server-errors-only")[0], check.PASS)

    def test_no_errors_at_all_is_zero_but_a_wrong_label_is_not_a_pass(self):
        _, url = self.start(before={"total": 1000, "5..": None, "4..": None},
                            after={"total": 5000, "5..": None, "4..": None})
        self.assertEqual(self.run_check(url)[0], check.PASS)
        nothing = {"total": None, "5..": None, "4..": None}
        _, url = self.start(before=nothing, after=nothing)
        self.assertEqual(self.run_check(url)[0], check.UNSURE)

    def test_estimated_errors_never_exceed_the_requests(self):
        _, url = self.start(after={**FakePrometheus.after, "5..": 5003})
        self.assertIn("100.0% of 5,000", self.run_check(url)[1])

    def test_queries_cover_the_right_time_and_only_labelled_requests(self):
        handler, url = self.start()
        with patch.object(check.time, "time", return_value=1_000_000.0):
            self.run_check(
                url + "/prometheus/", "--before", "1h", "--after", "10m", "--rollout", "3m",
                "--selector", 'job="checkout"', "--server-errors-only",
                "--metric", "http_server_request_duration_seconds_count",
                "--status-label", "http_response_status_code")
        history = [params for path, params, _ in handler.seen if path == "/prometheus/api/v1/query_range"]
        recent = [params for path, params, _ in handler.seen if path == "/prometheus/api/v1/query"]
        name = "http_server_request_duration_seconds_count"
        def counted(match, window):
            series = f'{name}{{job="checkout",http_response_status_code{match}}}'
            return (
                f"(sum(increase({series}[{window}]) and {series} offset {window}) or vector(0))"
                f" + (sum(last_over_time({series}[{window}]) unless {series} offset {window}) or vector(0))"
            )

        for queries, window in ((history, "120s"), (recent, "600s")):
            self.assertEqual([params["query"] for params in queries],
                             [counted('!=""', window), counted('=~"5.."', window)])
        end = 1_000_000 - 600 - 180
        self.assertEqual({(int(p["start"]), int(p["end"]), int(p["step"])) for p in history},
                         {(end - 3600 + 120, end, 120)})
        self.assertEqual({int(params["time"]) for params in recent}, {1_000_000})

    def test_history_always_runs_up_to_the_rollout(self):
        # Whole two-minute steps. An uneven length drops its oldest minute, never the newest.
        for before, steps in (("10m", 5), ("11m", 5), ("12m", 6), ("725s", 6)):
            with self.subTest(before=before):
                handler, url = self.start()
                with patch.object(check.time, "time", return_value=1_000_000.0):
                    self.run_check(url, "--before", before, "--rollout", "3m", "--server-errors-only")
                for path, params, _ in handler.seen:
                    if path.endswith("query_range"):
                        times = range(int(params["start"]), int(params["end"]) + 1, int(params["step"]))
                        self.assertEqual((times[-1], len(times)), (1_000_000 - 300 - 180, steps))

    def test_unusable_answers_mean_the_check_could_not_run(self):
        ok = b'{"status":"success","data":{"result":'
        for raw, text in (
            ((500, {}, b"oops"), "HTTP 500"),
            ((400, {}, b'{"status":"error","error":"parse error near x"}'), "parse error near x"),
            ((401, {}, b""), "HTTP 401"),
            ((200, {}, b"<html>"), "unexpected response"),
            ((200, {}, b'{"status":"error"}'), "reported an error"),
            ((200, {}, b"[]"), "unexpected response"),
            ((200, {}, ok + b'[{"metric":{}}]}}'), "unexpected response"),
            ((200, {}, ok + b'[{"values":[[1,"x"]],"value":[1,"x"]}]}}'), "unexpected response"),
            ((200, {}, b" " * (check.MAX_RESPONSE_BYTES + 1)), "more than 1 MiB"),
        ):
            with self.subTest(text=text):
                _, url = self.start(raw=raw)
                code, output = self.run_check(url)
                self.assertEqual(code, check.ERROR)
                self.assertIn(text, output)

    def test_token_is_sent_but_never_follows_a_redirect(self):
        target, elsewhere = self.start()
        _, url = self.start(raw=(302, {"Location": elsewhere + "/"}, b""))
        source = check.Prometheus(url, "", "m", "status", "")
        source.token = "private-value"
        with self.assertRaisesRegex(check.CheckError, "HTTP 302"):
            source.get("query", query="m")
        self.assertEqual(target.seen, [])
        source.url = elsewhere
        source.get("query", query="m", time=1)
        self.assertEqual(target.seen[0][2], "Bearer private-value")

    def test_http_mode_answers_for_rollout_tools(self):
        for after, status, result in ((50, 200, "pass"), (2500, 409, "fail"), (None, 503, "unsure")):
            with self.subTest(result=result):
                _, source = self.start(after={"total": after and 5000, "5..": after, "4..": 100 if after else None})
                run = check.prepare(check.parse(["--prometheus", source]))
                servers = []
                create = check.ThreadingHTTPServer
                with patch.object(check, "ThreadingHTTPServer", lambda *a: servers.append(create(*a)) or servers[0]), \
                     contextlib.redirect_stderr(io.StringIO()):
                    thread = threading.Thread(target=check.serve, args=("127.0.0.1:0", run), daemon=True)
                    thread.start()
                    while not servers:
                        time.sleep(0.01)
                server = servers[0]
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                address = f"http://127.0.0.1:{server.server_port}"
                with contextlib.redirect_stderr(io.StringIO()):
                    for body in (None, b'{"name":"checkout","prometheus":"http://elsewhere.test"}'):
                        try:
                            reply = urlopen(Request(address + "/", data=body), timeout=10)
                        except HTTPError as error:
                            reply = error
                        self.assertEqual(reply.status if hasattr(reply, "status") else reply.code, status)
                        self.assertEqual(json.load(reply)["result"], result)
                    self.assertEqual(urlopen(address + "/healthz", timeout=10).status, 200)
                    with self.assertRaises(HTTPError) as missing:
                        urlopen(address + "/other", timeout=10)
                    self.assertEqual(missing.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
