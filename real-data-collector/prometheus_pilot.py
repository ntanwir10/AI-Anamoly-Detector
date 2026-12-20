"""Poll one Prometheus HTTP request counter and publish measured fingerprint windows."""

import http.client
import json
import logging
import math
import os
from pathlib import Path
import ssl
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit

import redis


STREAM_KEY = "prometheus-system-fingerprints"
HEALTH_KEY = "prometheus-source-health"
MAX_INTEGER = 2**63 - 1
MAX_RESPONSE_BYTES = 1024 * 1024
QUERY = "http_requests_total"
LOGGER = logging.getLogger(__name__)

# Feature order matches aggregator/aggregator.py and the detector's failure slice.
ENDPOINTS = (
    "GET:/api/data", "GET:/api/error", "GET:/api/users", "POST:/api/users",
    "GET:/api/orders", "GET:/api/admin", "GET:/api/gateway",
)
STATUSES = ("200", "201", "400", "401", "403", "404", "409", "429", "500", "502", "503", "599")


@dataclass(frozen=True)
class Snapshot:
    timestamp_ms: int
    counters: dict[tuple[tuple[str, str], ...], int]


def query_url(value):
    message = "PROMETHEUS_URL must be an HTTP(S) /api/v1/query URL without credentials, query, or fragment"
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError(message) from None
    if (
        any(character.isspace() for character in value)
        or url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or not url.path.endswith("/api/v1/query")
        or port == 0
    ):
        raise ValueError(message)
    return url


def seconds(env, default):
    try:
        value = float(os.getenv(env, default))
    except ValueError as exc:
        raise ValueError(f"{env} must be a number in (0, 60]") from exc
    if not math.isfinite(value) or not 0 < value <= 60:
        raise ValueError(f"{env} must be a number in (0, 60]")
    return value


def parse_snapshot(body):
    payload = json.loads(body, parse_float=Decimal)
    if not isinstance(payload, dict) or payload.get("status") != "success" or payload.get("warnings"):
        raise ValueError("Expected a successful Prometheus response without warnings")
    data = payload.get("data")
    if not isinstance(data, dict) or data.get("resultType") != "vector" or not isinstance(data.get("result"), list):
        raise ValueError("Expected a Prometheus instant vector")

    timestamp = None
    counters = {}
    for sample in data["result"]:
        if not isinstance(sample, dict):
            raise ValueError("Invalid vector sample")
        labels, value = sample.get("metric"), sample.get("value")
        if (
            not isinstance(labels, dict)
            or labels.get("__name__", QUERY) != QUERY
            or not all(isinstance(label, str) for label in labels.values())
            or not isinstance(value, list)
            or len(value) != 2
            or type(value[0]) not in (int, Decimal)
            or not isinstance(value[1], str)
        ):
            raise ValueError("Expected a labeled float counter sample")

        sample_timestamp, counter = Decimal(value[0]), Decimal(value[1])
        if not sample_timestamp.is_finite() or not 0 <= sample_timestamp <= MAX_INTEGER // 1000:
            raise ValueError("Invalid sample timestamp")
        if timestamp is not None and sample_timestamp != timestamp:
            raise ValueError("Samples must share a query timestamp")
        if not counter.is_finite() or not 0 <= counter <= MAX_INTEGER or counter != counter.to_integral_value():
            raise ValueError("Expected a nonnegative whole request count")

        key = tuple(sorted((name, label) for name, label in labels.items() if name != "__name__"))
        if key in counters:
            raise ValueError("Duplicate counter series")
        timestamp = sample_timestamp
        counters[key] = int(counter)

    if timestamp is None:
        return None
    return Snapshot(int(timestamp * 1000), counters)


def poll_snapshot(url, timeout, *, job="", token=None, tls=None):
    if token and url.scheme != "https":
        raise ValueError("Prometheus bearer authentication requires HTTPS")
    if url.scheme == "https":
        connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=timeout, context=tls)
    else:
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    query = f"{QUERY}{{job={json.dumps(job, ensure_ascii=False)}}}" if job else QUERY
    try:
        connection.request("GET", f"{url.path}?{urlencode({'query': query})}", headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"Prometheus HTTP status {response.status}")
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError("Prometheus response exceeds 1 MiB")
        return parse_snapshot(body)
    finally:
        connection.close()


def publish_window(client, previous, current):
    if current is None:
        return "empty"
    if previous is None:
        return "baseline"
    if current.timestamp_ms == previous.timestamp_ms and current.counters == previous.counters:
        return "idle"
    # shortcut: series reassignment discards the whole interval, upgrade with per-series start timestamps.
    if current.timestamp_ms <= previous.timestamp_ms or current.counters.keys() != previous.counters.keys():
        return "reset"

    endpoint_counts = dict.fromkeys(ENDPOINTS, 0)
    status_counts = dict.fromkeys(STATUSES, 0)
    sample_count = 0
    for series, count in current.counters.items():
        delta = count - previous.counters[series]
        sample_count += delta
        if delta < 0 or sample_count > MAX_INTEGER:
            return "reset"
        labels = dict(series)
        route = labels.get("route", labels.get("path"))
        endpoint = f"{labels.get('method')}:{route}"
        status = labels.get("status", labels.get("code"))
        if status and status[0] in "45" and status not in status_counts:
            status = status[0] + "00"  # Other error codes, and labels such as 5xx.
        if endpoint in endpoint_counts:
            endpoint_counts[endpoint] += delta
        if status in status_counts:
            status_counts[status] += delta

    if not sample_count:
        return "idle"

    duration_ms = current.timestamp_ms - previous.timestamp_ms
    vector = [count / sample_count for count in (*endpoint_counts.values(), *status_counts.values())]
    vector.append(sample_count * 1000 / duration_ms)
    client.xadd(
        STREAM_KEY,
        {
            "schema_version": "1",
            "window_start_ms": previous.timestamp_ms,
            "window_end_ms": current.timestamp_ms,
            "sample_count": sample_count,
            "data": json.dumps(vector, allow_nan=False),
        },
        maxlen=600,
        approximate=False,
    )
    return "published"


def collect(client, url, timeout, interval, **query_options):
    previous = None
    delay = interval
    while True:
        detail = ""
        try:
            current = poll_snapshot(url, timeout, **query_options)
            status = publish_window(client, previous, current)
            previous = current
            delay = interval
        except (OSError, http.client.HTTPException, ValueError, InvalidOperation, RecursionError) as exc:
            previous, status, detail = None, "provider_error", type(exc).__name__
        except redis.RedisError as exc:
            previous, status, detail = None, "redis_error", type(exc).__name__

        try:
            client.set(HEALTH_KEY, status, ex=math.ceil(max(3 * interval, delay + timeout + interval)))
        except redis.RedisError:
            LOGGER.warning("Could not update Prometheus source health in Redis.")
        LOGGER.info("prometheus_source status=%s error=%s retry_in_seconds=%g", status, detail or "none", delay)
        time.sleep(delay)
        if detail:
            delay = min(60, delay * 2)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        url = query_url(os.getenv("PROMETHEUS_URL", ""))
        interval = seconds("PROMETHEUS_POLL_SECONDS", "5")
        timeout = seconds("PROMETHEUS_TIMEOUT_SECONDS", "3")
        job = os.getenv("PROMETHEUS_JOB", "")
        if len(job) > 128 or any(not character.isprintable() for character in job):
            raise ValueError("PROMETHEUS_JOB must be at most 128 printable characters")
        token_path = os.getenv("PROMETHEUS_TOKEN_FILE")
        ca_path = os.getenv("PROMETHEUS_CA_FILE")
        if (token_path or ca_path) and url.scheme != "https":
            raise ValueError("PROMETHEUS_TOKEN_FILE and PROMETHEUS_CA_FILE require HTTPS")
        token = Path(token_path).read_text(encoding="utf-8").strip() if token_path else None
        if token_path and (not token or any(not 33 <= ord(c) <= 126 for c in token)):
            raise ValueError("The Prometheus token file must contain an ASCII bearer token")
        tls = ssl.create_default_context(cafile=ca_path) if url.scheme == "https" else None
        port = int(os.getenv("REDIS_PORT", "6379"))
        if not 1 <= port <= 65535:
            raise ValueError("REDIS_PORT must be in [1, 65535]")
    except (OSError, UnicodeError):
        raise SystemExit("Prometheus pilot could not load its TLS or token file") from None
    except ValueError as exc:
        raise SystemExit(f"Prometheus pilot configuration error: {exc}") from None

    client = redis.Redis(
        host=os.getenv("REDIS_HOST", "redis-stack"), port=port,
        socket_connect_timeout=timeout, socket_timeout=timeout,
    )
    collect(client, url, timeout, interval, job=job, token=token, tls=tls)


if __name__ == "__main__":
    main()
