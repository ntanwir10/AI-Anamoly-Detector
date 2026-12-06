import json
import math
import os
import time

import redis
from sklearn.ensemble import IsolationForest

REDIS_HOST = os.getenv("REDIS_HOST", "redis-stack")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

DEFAULT_STREAM = "system-fingerprints"
STREAM_KEY = os.getenv("FINGERPRINT_STREAM", DEFAULT_STREAM)
ALERT_STREAM = "anomaly-alerts"
STATE_KEY = "anomaly-detector:v1"
if STREAM_KEY != DEFAULT_STREAM:
    STATE_KEY += f":{STREAM_KEY}"
STATUS_KEY = f"{STATE_KEY}:status"
READ_BLOCK_MS = 10_000
STATUS_TTL_SECONDS = 30
SCHEMA_VERSION = "1"
FEATURE_COUNT = 20
FAILURE_FEATURES = slice(15, 19)  # HTTP 500, 502, 503 and upstream transport failure (599).
MAX_REDIS_INTEGER = 2**63 - 1


def parse_vector(fields):
    try:
        if fields.get("schema_version") != SCHEMA_VERSION:
            return None
        start_ms = int(fields["window_start_ms"])
        end_ms = int(fields["window_end_ms"])
        sample_count = int(fields["sample_count"])
        vector = json.loads(fields["data"])
        if not 0 <= start_ms < end_ms <= MAX_REDIS_INTEGER:
            return None
        if not 1 <= sample_count <= MAX_REDIS_INTEGER:
            return None
        if not isinstance(vector, list) or len(vector) != FEATURE_COUNT or not all(
            type(value) in (int, float) and math.isfinite(value) and value >= 0
            for value in vector
        ):
            return None
        if any(value > 1 for value in vector[:-1]) or not math.isclose(
            vector[-1], sample_count * 1000 / (end_ms - start_ms)
        ):
            return None
        return vector
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def failure_rate(vector):
    return min(1.0, sum(vector[FAILURE_FEATURES]))


def fit_model(training_vectors):
    model = IsolationForest(contamination="auto", random_state=42).fit(training_vectors)
    cutoff = min(-0.5, float(min(model.score_samples(training_vectors))))
    return model, cutoff


def alert_kind(fitted_model, vector):
    # A constant clean baseline cannot teach IsolationForest a split on failures.
    if failure_rate(vector) >= 0.5:
        return "rule"
    model, cutoff = fitted_model
    score = model.score_samples([vector])[0]
    if score < cutoff and not math.isclose(score, cutoff, abs_tol=1e-9):
        return "model"


def consume(r: redis.Redis, training_target: int):
    state = r.hgetall(STATE_KEY)
    last_id = state.get("cursor", "0-0")
    training = json.loads(state.get("training", "[]"))
    model = fit_model(training) if len(training) >= training_target else None
    last_window = state.get("last_window")
    status = {
        "cleanWindows": min(len(training), training_target),
        "targetWindows": training_target,
        "lastWindow": json.loads(last_window) if last_window else None,
    }
    if model is None:
        print(f"AI service warming up ({len(training)}/{training_target} clean windows).")

    r.set(STATUS_KEY, json.dumps(status), ex=STATUS_TTL_SECONDS)
    while True:
        result = r.xread({STREAM_KEY: last_id}, count=1, block=READ_BLOCK_MS)
        if not result:
            r.set(STATUS_KEY, json.dumps(status), ex=STATUS_TTL_SECONDS)
            continue
        _, entries = result[0]
        entry_id, fields = entries[0]
        vector = parse_vector(fields)
        state_update = {"cursor": entry_id}
        with r.pipeline(transaction=True) as pipe:
            if vector is not None:
                status["lastWindow"] = {
                    "startMs": int(fields["window_start_ms"]),
                    "endMs": int(fields["window_end_ms"]),
                }
                state_update["last_window"] = json.dumps(status["lastWindow"])
                if model is None and failure_rate(vector) == 0:
                    training.append(vector)
                    state_update["training"] = json.dumps(training)
                    status["cleanWindows"] = len(training)
                    if len(training) >= training_target:
                        model = fit_model(training)
                        print("AI service entered detection mode.")
                elif model is not None and (kind := alert_kind(model, vector)):
                    pipe.xadd(
                        ALERT_STREAM,
                        {
                            "message": "Anomaly detected in a traffic window.",
                            "severity": "high",
                            "kind": kind,
                            "source": "model",
                            "fingerprint_id": entry_id,
                        },
                        maxlen=100,
                        approximate=False,
                    )
            pipe.hset(STATE_KEY, mapping=state_update)
            pipe.set(STATUS_KEY, json.dumps(status), ex=STATUS_TTL_SECONDS)
            pipe.execute()
        last_id = entry_id


def main():
    r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)
    training_target = min(600, max(4, int(os.getenv("TRAINING_TARGET", "8"))))
    while True:
        try:
            consume(r, training_target)
        except redis.RedisError as exc:
            print(f"AI service waiting for Redis: {exc}")
            time.sleep(2)


if __name__ == "__main__":
    main()
