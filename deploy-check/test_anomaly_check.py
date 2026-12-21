import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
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
            (("--before", "1/10", "--after", "1/10", "--replay", "x"), 3, "needs --prometheus"),
            (("--prometheus", "http://example.test", "--replay", "/nonexistent"), 3, "could not be read"),
            (("--prometheus", "http://example.test", "--replay", "x", "--listen", "a:1"), 3, "not both"),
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
    since = 0  # No data before this moment.
    idle = staticmethod(lambda at: False)  # Moments without any traffic.
    bad = staticmethod(lambda at: False)  # Moments at which 30% of recent requests had failed.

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
            count = 1500 if kind == "5.." and self.bad(float(params["time"])) else self.after[kind]
            result = [{"metric": {}, "value": [float(params["time"]), f"{count}.3"]}]
            empty = self.after[kind] is None
        moment = float(params.get("time", params.get("end")))
        empty = empty or moment < self.since or self.idle(moment)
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
            appeared = f"(last_over_time({series}[{window}]) unless {series} offset {window})"
            earlier = f"last_over_time({series}[1800s] offset {window})"
            return (
                f"(sum(increase({series}[{window}]) and {series} offset {window}) or vector(0))"
                f" + (sum((({appeared} - {earlier}) and (min_over_time({series}[{window}]) >= {earlier}))"
                f" or {appeared}) or vector(0))"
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

    def replay(self, url, lines, *arguments, now=2_000_000_000):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as deploys:
            deploys.write(lines)
            deploys.flush()
            with patch.object(check.time, "time", return_value=float(now)):
                return self.run_check(url, "--replay", deploys.name, "--rollout", "2m", *arguments)

    def test_replay_judges_each_deploy_as_if_run_right_after_it(self):
        first, second = 1_900_000_000, 1_900_090_000
        handler, url = self.start(bad=staticmethod(lambda at: at == second + 420))
        code, text = self.replay(url, (
            "# production deploys\n\n"
            f"{second} bad v2 checkout broken\n"
            "2030-03-17T17:46:40Z good v1\n"
        ))
        self.assertEqual(code, check.PASS)
        lines = text.splitlines()
        self.assertEqual(lines[0], "2030-03-17 17:46 UTC  PASS    v1")
        self.assertEqual(lines[1], "2030-03-18 18:46 UTC  FAIL    v2 checkout broken  (server errors 1.0% -> 30.0%)")
        self.assertIn("2 deploys: 1 pass, 1 fail, 0 can't tell.", text)
        self.assertIn("Known bad: 1 of 1 caught. Known good: 0 of 1 wrongly failed.", text)
        # Two minutes of rollout and five after it, with history ending when the deploy began.
        self.assertIn(first + 420, {int(params["time"]) for path, params, _ in handler.seen if path.endswith("/query")})
        self.assertIn(first, {int(params["end"]) for path, params, _ in handler.seen if path.endswith("query_range")})

    def test_replay_measures_false_alarms_when_nothing_was_deployed(self):
        start, day = 1_900_000_000, 86_400
        deploys = [start, start + day, start + 2 * day]
        _, url = self.start(bad=staticmethod(lambda at: start + 40_000 < at < start + 45_000))
        code, text = self.replay(url, "\n".join(map(str, deploys)), "--json")
        body = json.loads(text)
        self.assertEqual(code, check.PASS)
        self.assertLessEqual(len(body["quiet"]), check.QUIET_CHECKS)
        self.assertGreater(len(body["quiet"]), check.QUIET_CHECKS / 2)
        for quiet in body["quiet"]:
            # The whole window lies between two deploys, after the earlier one has settled.
            self.assertTrue(any(
                earlier + 420 <= quiet["at"] - 1800 and quiet["at"] + 420 <= later
                for earlier, later in zip(deploys, deploys[1:])))
        failed = [quiet for quiet in body["quiet"] if quiet["result"] == "fail"]
        self.assertTrue(failed)
        self.assertEqual(body["summary"]["quiet"]["fail"], len(failed))
        text = self.replay(url, "\n".join(map(str, deploys)))[1]
        self.assertIn(f"With no deploy: {len(failed)} of {len(body['quiet'])} failed", text)

    def test_quiet_times_are_spread_over_a_long_history(self):
        deploys = [{"at": 1_900_000_000 + week * 604_800} for week in range(5)]
        times = check.quiet_times(deploys, 1800, 420)
        self.assertEqual(len(times), check.QUIET_CHECKS)
        self.assertEqual(times, sorted(set(times)))
        for earlier, later in zip(deploys, deploys[1:]):
            self.assertEqual(sum(earlier["at"] < at < later["at"] for at in times), 25)

    def test_quiet_windows_never_touch_a_deploy(self):
        start, before, settle = 1_900_000_000, 1800, 420
        for gap in range(0, 9000, 30):
            times = check.quiet_times([{"at": start}, {"at": start + gap}], before, settle)
            self.assertEqual(bool(times), gap >= before + 2 * settle)
            for at in times:
                self.assertGreaterEqual(at - before, start + settle)
                self.assertLessEqual(at + settle, start + gap)

    def test_no_false_alarms_in_a_small_sample_is_not_a_promise_of_none(self):
        _, url = self.start()
        text = self.replay(url, "1900000000\n1900086400\n")[1]
        self.assertRegex(text, r"With no deploy: 0 of 3\d failed.*probably under (8|9)%")

    def test_deploys_older_than_the_data_do_not_use_up_the_quiet_checks(self):
        start = 1_900_000_000
        _, url = self.start(since=start - 7200)
        body = json.loads(self.replay(url, f"{start - 5_000_000}\n{start}\n{start + 86_400}\n", "--json")[1])
        self.assertEqual([deploy["result"] for deploy in body["deploys"]], ["unsure", "pass", "pass"])
        self.assertGreater(len(body["quiet"]), 30)
        self.assertTrue(all(quiet["at"] > start for quiet in body["quiet"]))

    def test_a_deploy_while_idle_is_not_quiet_time(self):
        start, day = 1_900_000_000, 86_400
        middle = start + day
        _, url = self.start(idle=staticmethod(lambda at: abs(at - middle) < 1000))
        body = json.loads(self.replay(url, f"{start}\n{middle}\n{start + 2 * day}\n", "--json")[1])
        self.assertEqual([deploy["result"] for deploy in body["deploys"]], ["pass", "unsure", "pass"])
        self.assertTrue(body["quiet"])
        for quiet in body["quiet"]:
            self.assertFalse(quiet["at"] - 1800 < middle + 420 and middle < quiet["at"] + 420)

    def test_replay_with_close_deploys_has_no_quiet_time(self):
        _, url = self.start()
        code, text = self.replay(url, "1900000000\n1900001800\n")
        self.assertEqual(code, check.PASS)
        self.assertIn("No quiet time", text)
        self.assertNotIn("Known", text)

    def test_replay_skips_deploys_that_are_too_recent(self):
        _, url = self.start()
        text = self.replay(url, "1900000000 old\n1999999700 new\n")[1]
        self.assertIn("SKIPPED new  (less than 7 minutes ago)", text)
        self.assertIn("1 deploy: 1 pass", text)
        code, text = self.replay(url, "1999999700\n")
        self.assertEqual(code, check.ERROR)
        self.assertIn("no deploys old enough", text)

    def test_replay_rejects_unclear_times(self):
        _, url = self.start()
        for line, problem in (
            ("yesterday v1", "line 1"), ("2026-12-01T10:00:00 v1", "time zone"),
            ("2026-12-01", "time zone"), ("99999999999999999999 v1", "line 1"), ("# only a comment", "no deploys"),
        ):
            with self.subTest(line=line):
                code, text = self.replay(url, line)
                self.assertEqual(code, check.ERROR)
                self.assertIn(problem, text)

    def test_replay_stops_if_prometheus_fails_and_hides_control_characters(self):
        _, url = self.start(raw=(500, {}, b""))
        code, text = self.replay(url, "1900000000 v1\n")
        self.assertEqual(code, check.ERROR)
        self.assertIn("HTTP 500", text)
        _, url = self.start()
        self.assertNotIn("\x1b", self.replay(url, "1900000000 v1\x1b[31m\n")[1])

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
