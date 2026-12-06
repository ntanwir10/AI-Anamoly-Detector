import hashlib
import hmac
import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, request, Response
import requests
import redis
from tenacity import retry, stop_after_attempt, wait_exponential
import logging

# Enhanced Data Collector with Real-World Integration Support

REDIS_HOST = os.getenv("REDIS_HOST", "redis-stack")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
DEMO_UPSTREAM_URL = os.getenv("DEMO_UPSTREAM_URL", "").rstrip("/")


def load_api_key():
    key = os.getenv("API_KEY")
    if key_file := os.getenv("API_KEY_FILE"):
        try:
            key = Path(key_file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            raise RuntimeError("API_KEY_FILE could not be read as UTF-8") from None
    if not (key and key.strip()):
        if os.getenv("REQUIRE_API_KEY") == "1":
            raise RuntimeError("API_KEY is required when REQUIRE_API_KEY=1")
        return None
    return key


API_KEY = load_api_key()

MAX_BODY_BYTES = 256 * 1024
MAX_BATCH_RECORDS = 100
IDEMPOTENCY_TTL = 24 * 60 * 60
SKETCHES = {
    "service-calls": "CF.INFO",
    "endpoint-frequency": "CMS.INFO",
    "status-codes": "CMS.INFO",
    "response-times": "CMS.INFO",
    "business-metrics": "CMS.INFO",
}
STREAM_LIMITS = {
    "detailed-metrics": 10_000,
    "business-metrics-stream": 10_000,
    "log-metrics-stream": 10_000,
    "anomaly-alerts": 100,
}
REDIS_CHECKS = {**SKETCHES, **dict.fromkeys(STREAM_LIMITS, "XLEN")}
SUCCESS_MESSAGES = {
    "application": "Metrics received and processed",
    "business": "Business metrics received and processed",
    "log": "Log metrics received and processed",
}

# Redis scripts serialize concurrent requests. A digest-only marker precedes
# writes so a script error after a partial write cannot admit the same retry.
INGEST_SCRIPT = """
local digest = ARGV[1]
local cached_key
if digest ~= '' then
    cached_key = KEYS[#KEYS]
    local cached = redis.call('GET', cached_key)
    if cached then
        if cached:sub(1, #digest) ~= digest then
            return {'conflict'}
        end
        if #cached == #digest then
            return {'unavailable'}
        end
        return {'success', cached:sub(#digest + 1)}
    end
end

if ARGV[4] == '' then
    return {'invalid', ARGV[3]}
end
local commands = cjson.decode(ARGV[4])
for index, check in ipairs(cjson.decode(ARGV[5])) do
    redis.call(check, KEYS[index])
end
if cached_key then
    redis.call('SET', cached_key, digest, 'EX', ARGV[2])
end
for _, command in ipairs(commands) do
    redis.call(unpack(command))
end
if cached_key then
    redis.call('SET', cached_key, digest .. ARGV[3], 'KEEPTTL')
end
return {'success', ARGV[3]}
"""

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES + 1
logging.basicConfig(level=logging.INFO)
started_at = time.monotonic()


def get_redis_client() -> redis.Redis:
    return redis.Redis(
        host=REDIS_HOST, port=REDIS_PORT, decode_responses=True,
        socket_connect_timeout=2, socket_timeout=2,
    )


@app.before_request
def authorize():
    if API_KEY and request.endpoint in {"ingest", "get_config", "prometheus_metrics", "forward"}:
        auth = request.headers.get("Authorization", "")
        expected = hashlib.sha256(f"Bearer {API_KEY}".encode()).digest()
        actual = hashlib.sha256(auth.encode()).digest()
        if not hmac.compare_digest(actual, expected):
            return {"error": "Invalid API key"}, 401


@app.errorhandler(413)
def oversized_request(_):
    return {"error": "JSON payload exceeds 256 KiB"}, 413


@retry(
    stop=stop_after_attempt(5), wait=wait_exponential(multiplier=0.5, min=0.5, max=5)
)
def init_structures(r: redis.Redis) -> None:
    for key, info in SKETCHES.items():
        try:
            if info == "CF.INFO":
                r.execute_command("CF.RESERVE", key, 1_000_000)
            else:
                r.execute_command("CMS.INITBYDIM", key, 100_000, 10)
        except redis.ResponseError:
            r.execute_command(info, key)


redis_client = get_redis_client()
try:
    init_structures(redis_client)
except Exception:
    app.logger.warning("Failed to initialize Redis structures")


@app.route("/")
def root():
    return {
        "service": "Enhanced Data Collector",
        "version": "2.0.0",
        "status": "running",
        "endpoints": {
            "metrics": "POST /api/metrics - Send custom application metrics",
            "business_metrics": "POST /api/business-metrics - Send business KPI metrics",
            "logs": "POST /api/logs - Send log-based metrics",
            "batch": "POST /api/batch - Send multiple metrics at once",
            "forward": "GET /forward/<target_service>/<target_path> - Legacy forwarding (replace placeholders, e.g., /forward/service-b/api/data)",
            "health": "GET /health - Health check",
            "metrics_endpoint": "GET /metrics - Prometheus metrics",
            "config": "GET /config - View current configuration",
        },
        "description": "Enhanced data collection service for AI Anomaly Detector with real-world integration support",
        "authentication": (
            "Bearer token required" if API_KEY else "No authentication required"
        ),
    }


@app.route("/health")
def health_check():
    try:
        with redis_client.pipeline(transaction=False) as checks:
            for key, command in REDIS_CHECKS.items():
                checks.execute_command(command, key)
            checks.execute()
        return {
            "status": "healthy",
            "redis": "connected",
            "timestamp": time.time(),
            "version": "2.0.0",
        }
    except redis.RedisError:
        return {
            "status": "unhealthy",
            "redis": "unavailable",
            "error": "Redis ingestion structures are unavailable",
            "timestamp": time.time(),
        }, 503


@app.route("/config")
def get_config():
    """Get current system configuration"""
    try:
        connected = bool(redis_client.ping())
    except redis.RedisError:
        return {"error": "Redis unavailable"}, 503
    return {
        "redis": {
            "host": REDIS_HOST,
            "port": REDIS_PORT,
            "connected": connected,
        },
        "security": {"api_key_required": API_KEY is not None},
        "structures": {
            "service_calls": "Cuckoo Filter (1M capacity)",
            "endpoint_frequency": "Count-Min Sketch (100K x 10)",
            "status_codes": "Count-Min Sketch (100K x 10)",
            "response_times": "Count-Min Sketch (100K x 10)",
            "business_metrics": "Count-Min Sketch (100K x 10)",
        },
    }


def json_number(value):
    # Both JSON numeric overflow and nonstandard NaN/Infinity tokens come through here.
    if not math.isfinite(float(value)):
        raise ValueError("JSON numbers must be finite")
    return int(value) if value.lstrip("-").isdigit() else float(value)


def json_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("JSON object keys must be unique")
    return data


def object_field(record, name):
    value = record.get(name, {})
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def text_field(record, name, *, default=None, limit=128):
    value = record.get(name, default)
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or not value.isprintable()):
        raise ValueError(f"{name} must be printable text of 1 to {limit} characters")
    return value


def is_number(value):
    return type(value) in (int, float)


def stream_add(key, fields):
    flattened = [value for item in fields.items() for value in item]
    return ["XADD", key, "MAXLEN", STREAM_LIMITS[key], "*", *flattened]


def prepare_record(kind, record):
    if not isinstance(record, dict):
        raise ValueError("record must be an object")
    timestamp = text_field(
        record, "timestamp", default=datetime.now(timezone.utc).isoformat(), limit=64
    )
    try:
        if timestamp[10:11] != "T":
            raise ValueError
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        timestamp = parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        raise ValueError("timestamp must be an ISO 8601 datetime") from None

    if kind == "application":
        service = text_field(record, "service")
        endpoint = text_field(record, "endpoint", limit=512).split("?", 1)[0].split("#", 1)[0]
        if not endpoint.strip():
            raise ValueError("endpoint must contain a route label")
        metrics = object_field(record, "metrics")
        if "metrics" not in record or len(metrics) > 32:
            raise ValueError("metrics must contain at most 32 measurements")
        status = metrics.get("status_code", 200)
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError("status_code must be an integer from 100 to 599")
        for name in ("response_time", "payload_size"):
            value = metrics.get(name, 0)
            if not is_number(value) or value < 0:
                raise ValueError(f"{name} must be a non-negative number")
        response_time = metrics.get("response_time", 0)
        measurements = {
            name: value for name, value in metrics.items()
            if 0 < len(name) <= 64 and name.isprintable() and is_number(value)
        }

        commands = []
        if "source_service" in record:
            source = text_field(record, "source_service")
            commands.append(["CF.ADDNX", "service-calls", f"{source}:{service}"])
        bucket = "fast" if response_time < 100 else "medium" if response_time < 500 else "slow"
        commands.extend([
            ["CMS.INCRBY", "endpoint-frequency", endpoint, 1],
            ["CMS.INCRBY", "status-codes", str(status), 1],
            ["CMS.INCRBY", "response-times", bucket, 1],
            stream_add("detailed-metrics", {
                "service": service, "endpoint": endpoint,
                "metrics": json.dumps(measurements), "timestamp": timestamp,
            }),
        ])
        return commands, {}

    if kind == "business":
        name = text_field(record, "metric_name")
        service = text_field(record, "service") if "service" in record else None
        value = record.get("value")
        if not is_number(value):
            raise ValueError("value must be a number")
        expected = record.get("expected_range", [])
        if (not isinstance(expected, list) or len(expected) not in (0, 2)
                or (expected and (not all(map(is_number, expected)) or expected[0] > expected[1]))):
            raise ValueError("expected_range must be empty or contain an ordered numeric pair")
        object_field(record, "metadata")
        anomaly = bool(expected and not expected[0] <= value <= expected[1])
        commands = [
            ["CMS.INCRBY", "business-metrics", name, 1],
            stream_add("business-metrics-stream", {
                "metric_name": name, "value": str(value),
                "expected_range": json.dumps(expected), "timestamp": timestamp,
            }),
        ]
        if anomaly:
            commands.append(stream_add("anomaly-alerts", {
                "message": "Business metric outside expected range",
                "severity": "high", "kind": "rule", "source": "business-rule",
                **({"service": service} if service is not None else {}),
            }))
        return commands, {"anomaly_detected": anomaly}

    if kind == "log":
        level = text_field(record, "log_level", limit=16).upper()
        if level not in {"TRACE", "DEBUG", "INFO", "NOTICE", "WARN", "WARNING", "ERROR",
                         "FATAL", "CRITICAL", "ALERT", "EMERGENCY"}:
            raise ValueError("log_level is invalid")
        service = text_field(record, "service")
        message = record.get("message", "")
        if not isinstance(message, str) or len(message) > 8192:
            raise ValueError("message must be text of at most 8192 characters")
        object_field(record, "context")
        commands = [
            ["CMS.INCRBY", "endpoint-frequency", f"{service}:{level}", 1],
            stream_add("log-metrics-stream", {
                "log_level": level, "service": service, "timestamp": timestamp,
            }),
        ]
        if level in {"ERROR", "FATAL", "CRITICAL", "ALERT", "EMERGENCY"}:
            commands.append(stream_add("anomaly-alerts", {
                "message": "Critical application log detected",
                "severity": "high", "kind": "rule", "source": "log-rule", "service": service,
            }))
        return commands, {}

    raise ValueError("type must be application, business, or log")


@app.post("/api/metrics", defaults={"kind": "application"})
@app.post("/api/business-metrics", defaults={"kind": "business"})
@app.post("/api/logs", defaults={"kind": "log"})
@app.post("/api/batch", defaults={"kind": "batch"})
def ingest(kind):
    if not request.is_json:
        return {"error": "Content-Type must be application/json"}, 415

    idempotency_key = request.headers.get("Idempotency-Key")
    if idempotency_key is not None and (
        not 1 <= len(idempotency_key) <= 128
        or not all(33 <= ord(char) <= 126 for char in idempotency_key)
    ):
        return {"error": "Idempotency-Key must have 1 to 128 visible ASCII characters"}, 400

    try:
        raw = request.stream.read(MAX_BODY_BYTES + 1)
        if len(raw) > MAX_BODY_BYTES:
            return {"error": "JSON payload exceeds 256 KiB"}, 413
        data = json.loads(
            raw.decode("utf-8"), parse_float=json_number, parse_int=json_number,
            parse_constant=json_number, object_pairs_hook=json_object,
        )
        canonical = json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    except (ValueError, RecursionError, OverflowError):
        return {"error": "Malformed JSON payload"}, 400

    try:
        if not isinstance(data, dict):
            raise ValueError("JSON payload must be an object")
        if kind == "batch":
            records = data.get("metrics")
            if not isinstance(records, list) or not 1 <= len(records) <= MAX_BATCH_RECORDS:
                raise ValueError("metrics must be an array with 1 to 100 records")
            commands = []
            for index, record in enumerate(records):
                try:
                    record_kind = record.get("type", "application") if isinstance(record, dict) else None
                    writes, _ = prepare_record(record_kind, record)
                except ValueError as error:
                    raise ValueError(f"metrics[{index}]: {error}") from None
                commands.extend(writes)
            result = {"processed": len(records), "errors": []}
        else:
            commands, result = prepare_record(kind, data)
            result["message"] = SUCCESS_MESSAGES[kind]
        result.update(status="success", timestamp=time.time())
    except ValueError as error:
        result = {"error": str(error)}
        if idempotency_key is None:
            return result, 400
        commands = None

    keys = list(REDIS_CHECKS)
    digest = ""
    if idempotency_key is not None:
        keys.append("collector:ingest:" + hashlib.sha256(idempotency_key.encode()).hexdigest())
        digest = hashlib.sha256(f"{kind}\0".encode() + canonical).hexdigest()
    try:
        response = redis_client.eval(
            INGEST_SCRIPT, len(keys), *keys, digest, IDEMPOTENCY_TTL,
            json.dumps(result),
            json.dumps(commands, ensure_ascii=False) if commands is not None else "",
            json.dumps(list(REDIS_CHECKS.values())),
        )
        if response[0] == "conflict":
            return {"error": "Idempotency-Key already used with a different payload"}, 409
        if response[0] == "success":
            return Response(response[1], mimetype="application/json")
        if response[0] == "invalid":
            return Response(response[1], status=400, mimetype="application/json")
    except redis.RedisError:
        app.logger.warning("Redis ingestion unavailable")
        if commands is None:
            return result, 400
    return {"error": "Ingestion unavailable"}, 503


@app.route("/metrics")
def prometheus_metrics():
    """Prometheus-compatible metrics endpoint"""
    try:
        # Get metrics from Redis
        endpoint_info = redis_client.execute_command("CMS.INFO", "endpoint-frequency")
        status_info = redis_client.execute_command("CMS.INFO", "status-codes")

        endpoint_count = endpoint_info[5] if len(endpoint_info) > 5 else 0
        status_count = status_info[5] if len(status_info) > 5 else 0

        # Get stream lengths
        fingerprints_count = redis_client.xlen("system-fingerprints")
        detailed_metrics_count = redis_client.xlen("detailed-metrics")

        metrics_text = f"""# HELP anomaly_detector_endpoint_events_total Total application requests and log events counted in the endpoint sketch
# TYPE anomaly_detector_endpoint_events_total counter
anomaly_detector_endpoint_events_total {endpoint_count}

# HELP anomaly_detector_status_events_total Total status code events processed
# TYPE anomaly_detector_status_events_total counter
anomaly_detector_status_events_total {status_count}

# HELP anomaly_detector_fingerprints_entries Current system fingerprint stream length
# TYPE anomaly_detector_fingerprints_entries gauge
anomaly_detector_fingerprints_entries {fingerprints_count}

# HELP anomaly_detector_detailed_metrics_entries Current application metrics stream length
# TYPE anomaly_detector_detailed_metrics_entries gauge
anomaly_detector_detailed_metrics_entries {detailed_metrics_count}

# HELP anomaly_detector_uptime_seconds Uptime in seconds
# TYPE anomaly_detector_uptime_seconds gauge
anomaly_detector_uptime_seconds {time.monotonic() - started_at}
"""

        return Response(metrics_text, mimetype="text/plain")

    except redis.RedisError:
        return Response("# Redis metrics unavailable\n", mimetype="text/plain"), 503


# Legacy endpoint for backward compatibility
@app.route("/forward/<target_service>/<path:target_path>", methods=["GET"])
def forward(target_service: str, target_path: str):
    """Legacy forwarding endpoint for backward compatibility"""
    # Validate that template placeholders weren't used literally
    if (
        target_service.startswith("<")
        or target_service.endswith(">")
        or target_path.startswith("<")
        or target_path.endswith(">")
    ):
        return Response(
            json.dumps(
                {
                    "error": "Invalid service or path format",
                    "message": f"Replace '<target_service>' with actual service name (e.g., 'service-b') and '<target_path>' with actual path (e.g., 'api/data')",
                    "received": f"service='{target_service}', path='{target_path}'",
                    "example": "GET /forward/service-b/api/data",
                    "documentation": "See README.md for correct usage examples",
                }
            ),
            status=400,
            content_type="application/json",
        )

    if not DEMO_UPSTREAM_URL or target_service != "service-b":
        return {"error": "Demo upstream unavailable for this service"}, 404

    method = request.method
    source_service = "service-a"
    target_url = f"{DEMO_UPSTREAM_URL}/{target_path}"

    try:
        upstream = requests.request(method, target_url, timeout=5, allow_redirects=False)
        status_code = upstream.status_code
        endpoint_key = f"{method}:{'/' + target_path.strip('/')}"

        try:
            # Update probabilistic structures
            redis_client.execute_command(
                "CF.ADD", "service-calls", f"{source_service}:{target_service}"
            )
            redis_client.execute_command(
                "CMS.INCRBY", "endpoint-frequency", endpoint_key, 1
            )
            redis_client.execute_command(
                "CMS.INCRBY", "status-codes", str(status_code), 1
            )
        except Exception as e:
            print(f"Redis update failed: {e}")

        return Response(
            upstream.content,
            status=status_code,
            content_type=upstream.headers.get("Content-Type", "text/plain"),
        )
    except requests.RequestException as e:
        try:
            redis_client.execute_command("CMS.INCRBY", "status-codes", "599", 1)
        except Exception:
            pass
        return Response(
            json.dumps({"error": str(e)}), status=502, content_type="application/json"
        )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=4000)
