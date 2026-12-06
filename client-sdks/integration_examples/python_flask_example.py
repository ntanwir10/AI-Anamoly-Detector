#!/usr/bin/env python3

import os
import sys
import time
from pathlib import Path

from flask import Flask, g, request
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from anomaly_client import AnomalyClient, AnomalyMiddleware


app = Flask(__name__)
SERVICE = "flask-demo-app"
collector_url = os.getenv("ANOMALY_COLLECTOR_URL") or os.getenv("ANOMALY_DETECTOR_URL")
tracker = (
    AnomalyMiddleware(
        AnomalyClient(collector_url, api_key=os.getenv("ANOMALY_API_KEY"), timeout=5),
        SERVICE,
    )
    if collector_url
    else None
)


@app.before_request
def start_timer():
    g.started = time.perf_counter()


@app.after_request
def track_request(response):
    if tracker and request.url_rule and request.endpoint != "health":
        tracker.track_request(
            request.method,
            request.url_rule.rule,
            response.status_code,
            (time.perf_counter() - g.started) * 1000,
        )
    return response


@app.get("/health")
def health():
    return {"status": "healthy", "service": SERVICE, "telemetry": "configured" if tracker else "disabled"}


@app.get("/api/users")
def users():
    return {"users": [{"id": 1, "name": "Sample user"}]}


@app.get("/api/orders")
@app.get("/api/orders/<order_id>")
def orders(order_id=None):
    return {"orders": [{"id": 1, "status": "shipped"}]}


@app.get("/api/timed-operation")
def timed_operation():
    if request.args.get("outcome") == "fail":
        return {"error": "Simulated processing error"}, 500
    if request.args.get("outcome") == "slow":
        time.sleep(0.25)
    return {"message": "Timed operation completed"}


if __name__ == "__main__":
    server = make_server("127.0.0.1", int(os.getenv("PORT", "5000")), app, threaded=True)
    print(f"Listening on http://127.0.0.1:{server.server_port}", flush=True)
    server.serve_forever()
