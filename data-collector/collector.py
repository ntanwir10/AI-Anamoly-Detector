import os
import json
import time
from flask import Flask, request, Response
import requests
import redis
from tenacity import retry, stop_after_attempt, wait_exponential

REDIS_HOST = os.getenv("REDIS_HOST", "redis-stack")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
# A hosted Redis supplies REDIS_URL with its password, and rediss:// for TLS.
REDIS_URL = os.getenv("REDIS_URL") or f"redis://{REDIS_HOST}:{REDIS_PORT}"
DEMO_UPSTREAM_URL = os.getenv("DEMO_UPSTREAM_URL", "").rstrip("/")

app = Flask(__name__)

HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade", "content-length",
}


def get_redis_client() -> redis.Redis:
    return redis.Redis.from_url(
        REDIS_URL, decode_responses=True,
        socket_connect_timeout=2, socket_timeout=2,
    )


def init_structures(r: redis.Redis) -> None:
    """Create missing sketches. Existing ones keep their counts."""
    try:
        r.execute_command("CF.RESERVE", "service-calls", 1000000)
    except redis.ResponseError:
        pass
    try:
        r.execute_command("CMS.INITBYDIM", "endpoint-frequency", 100000, 10)
    except redis.ResponseError:
        pass
    try:
        r.execute_command("CMS.INITBYDIM", "status-codes", 100000, 10)
    except redis.ResponseError:
        pass


redis_client = get_redis_client()
try:
    retry(
        stop=stop_after_attempt(5), wait=wait_exponential(multiplier=0.5, min=0.5, max=5)
    )(init_structures)(redis_client)
except Exception as e:
    print(f"Failed to initialize Redis structures: {e}")


def restore_sketches(error: redis.RedisError) -> None:
    """Redis loses its sketches when it loses its data. Only act if it answered."""
    if isinstance(error, redis.ResponseError):
        try:
            init_structures(redis_client)
        except redis.RedisError:
            app.logger.warning("Redis sketch recovery failed")


@app.route("/")
def root():
    return {
        "service": "Data Collector",
        "status": "running",
        "endpoints": {
            "forward": "/forward/<target_service>/<target_path> (replace placeholders with actual values, e.g., /forward/service-b/api/data)",
            "health": "/health",
            "metrics": "/metrics",
        },
        "description": "Data collection service for AI Anomaly Detector - forwards requests and tracks metrics",
    }


@app.route("/health")
def health_check():
    try:
        with redis_client.pipeline(transaction=False) as checks:
            checks.execute_command("CMS.INFO", "endpoint-frequency")
            checks.execute_command("CMS.INFO", "status-codes")
            checks.execute()
        return {"status": "healthy", "redis": "connected", "timestamp": time.time()}
    except redis.RedisError as error:
        restore_sketches(error)
        return {
            "status": "unhealthy",
            "redis": "unavailable",
            "error": "Redis metrics sketches are unavailable",
            "timestamp": time.time(),
        }, 503


@app.route("/test-debug")
def test_debug():
    print("DEBUG: Test endpoint called successfully!")
    return {"message": "Debug endpoint working", "timestamp": time.time()}


@app.route("/metrics")
def get_metrics():
    try:
        # Get basic metrics from Redis
        endpoint_count = redis_client.execute_command("CMS.INFO", "endpoint-frequency")[
            5
        ]  # count field
        status_count = redis_client.execute_command("CMS.INFO", "status-codes")[5]
        return {
            "endpoint_requests": endpoint_count,
            "status_code_events": status_count,
            "timestamp": time.time(),
        }
    except Exception as e:
        return {"error": str(e), "timestamp": time.time()}, 500


def forward_headers(headers, exclude):
    connection_options = {name.strip().lower() for name in headers.get("Connection", "").split(",")}
    blocked = HOP_HEADERS | exclude | connection_options
    return {key: value for key, value in headers.items() if key.lower() not in blocked}


@app.route(
    "/forward/<target_service>/<path:target_path>",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
)
def forward(target_service: str, target_path: str):
    # Validate that template placeholders weren't used literally
    if (
        target_service in ["<target_service>", "target_service"]
        or target_path in ["<target_path>", "target_path"]
        or target_service.startswith("<")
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
    target_url = f"{DEMO_UPSTREAM_URL}/{target_path}"
    try:
        upstream = requests.request(
            method, target_url, params=request.query_string, data=request.get_data(),
            headers=forward_headers(request.headers, {"host"}),
            timeout=5, allow_redirects=False,
        )
        status_code = upstream.status_code
        response = Response(
            upstream.content, status=status_code,
            headers=forward_headers(upstream.headers, {"content-encoding"}),
            content_type=upstream.headers.get("Content-Type", "text/plain"),
        )
    except requests.RequestException:
        status_code = 599
        response = Response(
            json.dumps({"error": "Upstream request failed"}),
            status=502, content_type="application/json",
        )

    endpoint_key = f"{method}:/{target_path.strip('/')}"
    try:
        with redis_client.pipeline() as counts:
            counts.execute_command("CMS.INCRBY", "endpoint-frequency", endpoint_key, 1)
            counts.execute_command("CMS.INCRBY", "status-codes", str(status_code), 1)
            counts.execute()
    except redis.RedisError as error:
        app.logger.warning("Redis request count update failed")
        restore_sketches(error)

    if status_code != 599:
        try:
            call = f"service-a:{target_service}"
            if not redis_client.execute_command("CF.EXISTS", "service-calls", call):
                redis_client.execute_command("CF.ADD", "service-calls", call)
        except redis.RedisError:
            app.logger.warning("Redis service topology update failed")

    return response


# Handle the specific case where someone uses template syntax literally
@app.errorhandler(404)
def handle_template_syntax_error(e):
    # Check if the path contains template syntax
    if request.path.startswith("/forward/") and (
        "<" in request.path or ">" in request.path
    ):
        return Response(
            json.dumps(
                {
                    "error": "Invalid service or path format",
                    "message": "Replace '<target_service>' with actual service name (e.g., 'service-b') and '<target_path>' with actual path (e.g., 'api/data')",
                    "received_path": request.path,
                    "example": "GET /forward/service-b/api/data",
                    "documentation": "See README.md for correct usage examples",
                }
            ),
            status=400,
            content_type="application/json",
        )
    # Return default 404 for other cases
    return Response(
        json.dumps({"error": "Not Found", "path": request.path}),
        status=404,
        content_type="application/json",
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=4000)
