#!/usr/bin/env python3
"""Did errors go up after a deploy?

Exit codes: 0 pass, 1 fail, 2 can't tell, 3 the check itself could not run.
"""

import argparse
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PASS, FAIL, UNSURE, ERROR = range(4)
NAMES = ("pass", "fail", "unsure", "error")
HTTP_STATUS = (200, 409, 503, 503)
MIN_ERRORS = 5
UNKNOWN_NORMAL = 0.1  # Without enough history, assume at most 10% errors is normal.
WIDEST_MARGIN = 0.15  # A pass must mean less than this much above normal.
STEP_SECONDS = 120  # Long enough for two samples at a one-minute scrape interval.
REMEMBER_SECONDS = 1800  # How far back to look for a counter that was briefly missing.
MAX_RESPONSE_BYTES = 1024 * 1024
QUIET_CHECKS = 100  # At most this many checks of times when nothing was deployed.


class CheckError(Exception):
    """The check could not run. Says nothing about the deploy."""


def usual(before):
    """Normal error share, and how much it varies beyond what chance explains."""
    before = [(errors, requests) for errors, requests in before if requests > 0]
    total = sum(requests for _, requests in before)
    if not total:
        return 0.0, 0.0, 0
    share = sum(errors for errors, _ in before) / total
    observed = sum(requests * (errors / requests - share) ** 2 for errors, requests in before) / total
    chance = share * (1 - share) * len(before) / total
    return share, math.sqrt(max(0.0, observed - chance)), total


def judge(kind, before, after, min_requests):
    errors, requests = after
    normal, spread, history = usual(before)
    known = history >= min_requests
    share = errors / requests if requests else 0.0
    base, base_spread = (normal, spread) if known else (UNKNOWN_NORMAL, 0.0)
    base = max(base, 0.01)
    noise = 4 * math.sqrt(base * (1 - base) / requests) if requests else 1.0
    limit = base + max(noise, 4 * base_spread, 0.02)
    limit = min(limit, max(0.5, base + WIDEST_MARGIN))

    reason = None
    if errors >= MIN_ERRORS and share > limit:
        result = FAIL
    elif not requests and not history:
        result = UNSURE
        reason = "no requests found before or after, so check the selector, metric and status label"
    elif not requests and known:
        result = UNSURE
        reason = "no requests after the deploy, so the service may be down or not reporting"
    elif requests < min_requests:
        result, reason = UNSURE, f"fewer than {min_requests} requests after the deploy"
    elif not known:
        result, reason = UNSURE, f"fewer than {min_requests} requests before the deploy"
    elif limit - base > WIDEST_MARGIN and share > normal:
        result, reason = UNSURE, "errors were too uneven before the deploy to compare"
    else:
        result = PASS
    return {
        "kind": kind, "result": NAMES[result], "reason": reason,
        "before": {"errors": sum(e for e, _ in before), "requests": history, "share": round(normal, 6)},
        "after": {"errors": errors, "requests": requests, "share": round(share, 6)},
        "fails_above": round(limit, 6),
    }


def describe(check):
    before, after = check["before"], check["after"]
    text = (
        f"{check['result'].upper()}: {check['kind']} were {after['share']:.1%} of {after['requests']:,} "
        f"requests after the deploy, {before['share']:.1%} of {before['requests']:,} before."
    )
    if check["reason"]:
        return f"{text} Can't tell: {check['reason']}."
    return f"{text} Fails above {check['fails_above']:.1%}."


class NoRedirect(HTTPRedirectHandler):
    """A redirect would send the bearer token to another address."""

    def redirect_request(self, *_):
        return None


class Prometheus:
    def __init__(self, url, token, metric, status_label, selector):
        try:
            parts = urlsplit(url)
            valid = parts.scheme in ("http", "https") and parts.hostname and parts.username is None
            valid = valid and not (parts.query or parts.fragment)
        except ValueError:
            valid = False
        if not valid:
            raise CheckError("--prometheus must be an http(s) address without credentials or a query")
        if token and parts.scheme != "https":
            raise CheckError("a Prometheus token needs an https address")
        self.url, self.token = url.rstrip("/"), token
        self.metric, self.status_label, self.selector = metric, status_label, selector

    def get(self, path, **params):
        request = Request(f"{self.url}/api/v1/{path}?{urlencode(params)}")
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with build_opener(NoRedirect).open(request, timeout=15) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise CheckError("Prometheus sent more than 1 MiB")
            payload = json.loads(body)
            if payload["status"] != "success":
                raise CheckError("Prometheus reported an error")
            return payload["data"]["result"]
        except HTTPError as error:
            raise CheckError(f"Prometheus answered HTTP {error.code}{self.detail(error)}") from None
        except (URLError, OSError) as error:
            raise CheckError(f"could not reach Prometheus: {getattr(error, 'reason', error)}") from None
        except (ValueError, KeyError, TypeError):
            raise CheckError("Prometheus sent an unexpected response") from None

    @staticmethod
    def detail(error):
        try:
            return ": " + json.loads(error.read(4096))["error"][:300]
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    def query(self, status, seconds):
        matchers = ",".join(filter(None, (self.selector, f"{self.status_label}{status}")))
        series, window = f"{self.metric}{{{matchers}}}", f"{seconds}s"
        # increase() ignores the first value of a new series. New instances start every counter afresh,
        # so on its own it can miss most errors right after a deploy. Count new series from zero instead.
        # One failed scrape also makes a series look new, so first subtract the last value it had, if any.
        # A lower value than before, at any point, means the instance restarted, so count from zero too.
        appeared = f"(last_over_time({series}[{window}]) unless {series} offset {window})"
        earlier = f"last_over_time({series}[{REMEMBER_SECONDS}s] offset {window})"
        unbroken = f"min_over_time({series}[{window}]) >= {earlier}"
        return (
            f"(sum(increase({series}[{window}]) and {series} offset {window}) or vector(0))"
            f" + (sum((({appeared} - {earlier}) and ({unbroken})) or {appeared}) or vector(0))"
        )

    @staticmethod
    def counts(series, field):
        """Request counts by time. The queries sum everything, so there is at most one series."""
        if not series:
            return {}
        try:
            samples = series[0][field]
            samples = [samples] if field == "value" else samples
            counts = {float(at): float(count) for at, count in samples}
        except (KeyError, IndexError, TypeError, ValueError):
            raise CheckError("Prometheus sent an unexpected response") from None
        return {at: round(count) for at, count in counts.items() if math.isfinite(count)}

    def read(self, status, before, after, rollout, now):
        # Requests only count if they carry the status label. Otherwise a wrong label would look like zero errors.
        end = now - after - rollout
        start = end - (before // STEP_SECONDS - 1) * STEP_SECONDS
        totals, errors = (
            self.counts(self.get(
                "query_range", query=self.query(match, STEP_SECONDS), step=STEP_SECONDS, start=start, end=end,
            ), "values")
            for match in ('!=""', f'=~"{status}"')
        )
        total, failed = (
            sum(self.counts(self.get("query", query=self.query(match, after), time=now), "value").values())
            for match in ('!=""', f'=~"{status}"')
        )
        history = [(min(errors.get(at, 0), count), count) for at, count in totals.items()]
        return history, (min(failed, total), total)


def duration(text):
    match = re.fullmatch(r"(\d{1,6})([smh])", text)
    if not match:
        raise CheckError(f"{text!r} is not a duration such as 5m")
    return int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]]


def counts(text):
    match = re.fullmatch(r"(\d{1,15})/(\d{1,15})", text)
    if not match or int(match[1]) > int(match[2]):
        raise CheckError(f"{text!r} is not errors/requests such as 45/900")
    return int(match[1]), int(match[2])


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(ERROR, f"ERROR: {message}. See --help.\n")


def parse(argv):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--before", nargs="+", metavar="VALUE",
                        help="history length with Prometheus (default 30m), or one or more errors/requests pairs")
    parser.add_argument("--after", metavar="VALUE",
                        help="time since the deploy with Prometheus (default 5m), or errors/requests")
    parser.add_argument("--rollout", default="0s", help="time the deploy took, left out of both sides")
    parser.add_argument("--prometheus", default=os.getenv("PROMETHEUS_URL"), metavar="URL")
    parser.add_argument("--selector", default="", help="""which requests, for example 'job="checkout"'""")
    parser.add_argument("--metric", default="http_requests_total", help="request counter (default %(default)s)")
    parser.add_argument("--status-label", default="status", help="label with the HTTP status (default %(default)s)")
    parser.add_argument("--server-errors-only", action="store_true", help="ignore 4xx responses")
    parser.add_argument("--min-requests", type=int, default=100, help="needed on each side (default %(default)s)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--replay", metavar="FILE",
                        help="judge past deploys: one time per line, then optionally good or bad and a name; - for stdin")
    parser.add_argument("--listen", metavar="HOST:PORT", help="answer over HTTP: 200 pass, 409 fail, 503 can't tell")
    return parser.parse_args(argv)


def prepare(options):
    """Check every setting up front and return a function that runs the check."""
    if options.min_requests < 1:
        raise CheckError("--min-requests must be at least 1")
    if not options.prometheus:
        if not options.before or not options.after:
            raise CheckError("give --prometheus, or both --before and --after as errors/requests")
        if options.listen or options.replay:
            raise CheckError("--listen or --replay needs --prometheus")
        before, after = [counts(value) for value in options.before], counts(options.after)
        return lambda: [judge("errors", before, after, options.min_requests)]

    if options.listen and options.replay:
        raise CheckError("give --listen or --replay, not both")
    if options.before and len(options.before) > 1:
        raise CheckError("give --before one duration with --prometheus")
    before, after = duration((options.before or ["30m"])[0]), duration(options.after or "5m")
    rollout = duration(options.rollout)
    if before < 5 * STEP_SECONDS or after < STEP_SECONDS:
        raise CheckError("--before must be at least 10m and --after at least 2m")
    for name in (options.metric, options.status_label):
        if not re.fullmatch(r"[a-zA-Z_:][a-zA-Z0-9_:]*", name):
            raise CheckError(f"{name!r} is not a Prometheus name")
    token = os.getenv("PROMETHEUS_TOKEN")
    if token_file := os.getenv("PROMETHEUS_TOKEN_FILE"):
        try:
            token = Path(token_file).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise CheckError("PROMETHEUS_TOKEN_FILE could not be read") from None
    token = (token or "").strip()
    if any(not 33 <= ord(character) <= 126 for character in token):
        raise CheckError("the Prometheus token has invalid characters")
    source = Prometheus(options.prometheus, token, options.metric, options.status_label, options.selector)
    kinds = [("server errors", "5..")] + ([] if options.server_errors_only else [("client errors", "4..")])

    def run(now=None):
        now = int(time.time()) if now is None else now
        return [
            judge(kind, *source.read(status, before, after, rollout, now), options.min_requests)
            for kind, status in kinds
        ]
    return run


def overall(checks):
    results = {check["result"] for check in checks}
    return FAIL if "fail" in results else UNSURE if "unsure" in results else PASS


def report(run):
    try:
        checks = run()
    except CheckError as error:
        return ERROR, {"result": "error", "reason": str(error), "checks": []}
    code = overall(checks)
    return code, {"result": NAMES[code], "checks": checks}


def read_deploys(path):
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise CheckError(f"{path} could not be read") from None
    deploys = []
    for number, line in enumerate(text.splitlines(), 1):
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        if re.fullmatch(r"\d{9,11}", words[0]):
            at = int(words[0])
        else:
            try:
                moment = datetime.fromisoformat(words[0].replace("Z", "+00:00"))
            except ValueError:
                raise CheckError(f"line {number} must start with a time such as 2026-12-01T10:00:00Z") from None
            if moment.tzinfo is None:
                raise CheckError(f"the time on line {number} needs a time zone, such as Z for UTC")
            at = int(moment.timestamp())
        outcome = words[1].lower() if len(words) > 1 and words[1].lower() in ("good", "bad") else None
        label = " ".join(words[2 if outcome else 1:])
        label = "".join(character if character.isprintable() else "?" for character in label)
        deploys.append({"at": at, "label": label, "outcome": outcome})
    if not deploys:
        raise CheckError(f"no deploys in {path}")
    return sorted(deploys, key=lambda deploy: deploy["at"])


def quiet_times(deploys, before, settle):
    """Times whose whole window lies between two deploys, spread evenly."""
    times = []
    for earlier, later in zip(deploys, deploys[1:]):
        times.extend(range(earlier["at"] + settle + before, later["at"] - settle + 1, before + settle))
    count = min(len(times), QUIET_CHECKS)
    return [times[index * len(times) // count] for index in range(count)]


def replay(options, run):
    """Show what the check would have said about past deploys, and at times without one."""
    after, rollout = duration(options.after or "5m"), duration(options.rollout)
    before, settle = duration((options.before or ["30m"])[0]), rollout + after
    now = int(time.time())
    say = (lambda text: None) if options.json else (lambda text: print(text, flush=True))

    def show(item, result, detail):
        when = datetime.fromtimestamp(item["at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return f"{when}  {result.upper():<7} {item.get('label', '')}{f'  ({detail})' if detail else ''}".rstrip()

    def look(item):
        checks = run(item["at"] + settle)
        item.update(result=NAMES[overall(checks)], checks=checks)
        failed = [check for check in checks if check["result"] == "fail"]
        changes = (f"{c['kind']} {c['before']['share']:.1%} -> {c['after']['share']:.1%}" for c in failed)
        reasons = (check["reason"] for check in checks if item["result"] == "unsure" and check["reason"])
        return show(item, item["result"], ", ".join(changes) or next(reasons, ""))

    def tally(items):
        return {name: sum(item["result"] == name for item in items) for name in NAMES[:3]}

    deploys = read_deploys(options.replay)
    ready = [deploy for deploy in deploys if deploy["at"] + settle <= now]
    if not ready:
        raise CheckError("no deploys old enough to judge")
    for deploy in ready:
        say(look(deploy))
    for deploy in deploys[len(ready):]:
        say(show(deploy, "skipped", f"less than {settle / 60:g} minutes ago"))

    results = tally(ready)
    say(f"\n{len(ready)} deploy{'s' * (len(ready) != 1)}: {results['pass']} pass, {results['fail']} fail, "
        f"{results['unsure']} can't tell.")
    bad, good = ([d for d in ready if d["outcome"] == outcome] for outcome in ("bad", "good"))
    if bad or good:
        say(f"Known bad: {tally(bad)['fail']} of {len(bad)} caught. "
            f"Known good: {tally(good)['fail']} of {len(good)} wrongly failed.")

    # Skip deploys from before the data starts. Later ones without traffic were still deploys, so keep them.
    first = next((i for i, d in enumerate(ready) if any(c["before"]["requests"] for c in d["checks"])), len(ready))
    quiet = [{"at": at} for at in quiet_times(ready[first:], before, settle)]
    lines = [look(moment) for moment in quiet]
    calm = tally(quiet)
    judged = calm["pass"] + calm["fail"]
    if not quiet:
        say("No quiet time between these deploys to measure false alarms.")
    else:
        meaning = ""
        if calm["fail"]:
            meaning = " Each one is a false alarm, unless something else broke then:"
        elif judged:  # Seeing none in n checks still allows a true rate of about 3/n.
            meaning = f" The real rate is probably under {min(1, 3 / judged):.0%}."
        say(f"With no deploy: {calm['fail']} of {judged} failed, {calm['unsure']} can't tell.{meaning}")
        for line, moment in zip(lines, quiet):
            if moment["result"] == "fail":
                say(f"  {line}")
    if options.json:
        print(json.dumps({"deploys": ready, "quiet": quiet, "summary": {
            "deploys": results, "known_bad": tally(bad), "known_good": tally(good), "quiet": calm}}))
    return PASS


def serve(address, run):
    """Settings come only from the command line. Nothing in a request changes what is checked."""
    host, _, port = address.rpartition(":")
    if not host or not port.isdecimal() or int(port) > 65535:
        raise CheckError("--listen must look like 0.0.0.0:8080")
    one_at_a_time = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/healthz":
                return self.reply(200, {"status": "ok"})
            if self.path != "/":
                return self.reply(404, {"error": "not found"})
            with one_at_a_time:
                code, body = report(run)
            self.reply(HTTP_STATUS[code], body)

        def do_POST(self):
            length = self.headers.get("Content-Length", "0")
            self.rfile.read(min(int(length) if length.isdecimal() else 0, MAX_RESPONSE_BYTES))
            self.do_GET()

    try:
        server = ThreadingHTTPServer((host, int(port)), Handler)
    except OSError as error:
        raise CheckError(f"could not listen on {address}: {error.strerror}") from None
    print(f"Listening on {address}", file=sys.stderr, flush=True)
    server.serve_forever()


def main(argv=None):
    options = parse(argv)
    try:
        run = prepare(options)
        if options.replay:
            return replay(options, run)
        if options.listen:
            serve(options.listen, run)
    except CheckError as error:
        print(f"ERROR: {error}.", file=sys.stderr)
        return ERROR
    code, body = report(run)
    if options.json:
        print(json.dumps(body))
    elif code == ERROR:
        print(f"ERROR: {body['reason']}.", file=sys.stderr)
    else:
        print("\n".join(describe(check) for check in body["checks"]))
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as problem:  # Python would exit 1, which means the deploy failed.
        print(f"ERROR: unexpected {type(problem).__name__}: {problem}.", file=sys.stderr)
        sys.exit(ERROR)
