import json
import math
import os
import statistics
import time

import redis
from sklearn.ensemble import IsolationForest

REDIS_HOST = os.getenv("REDIS_HOST", "redis-stack")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
# A hosted Redis supplies REDIS_URL with its password, and rediss:// for TLS.
REDIS_URL = os.getenv("REDIS_URL") or f"redis://{REDIS_HOST}:{REDIS_PORT}"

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
CLIENT_ERROR_FEATURES = slice(9, 15)  # HTTP 4xx.
FAILURE_FEATURES = slice(15, 19)  # HTTP 5xx and upstream transport failure (599).
MIN_ERRORS = 5
WARM_UP_FAILURES = (0.1, 0.0)  # With no baseline yet, assume at most 10% server errors is normal.
ALERTS = {
    "outage": ("rule", "Server errors: at least half of requests are failing."),
    "server": ("rule", "Server errors are well above normal."),
    "client": ("rule", "Client errors are well above normal."),
    "traffic": ("model", "Traffic pattern is unlike recent traffic."),
}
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


def error_share(vector, features):
    return min(1.0, sum(vector[features]))


def learn_errors(training):
    """Usual share of server and of client errors, and how much each varies between windows."""
    shares = (
        [error_share(vector, features) for vector in training]
        for features in (FAILURE_FEATURES, CLIENT_ERROR_FEATURES)
    )
    return [(statistics.median(values), statistics.pstdev(values)) for values in shares]


def elevated(share, samples, usual):
    normal, spread = usual
    normal = max(normal, 0.01)
    margin = max(4 * math.sqrt(normal * (1 - normal) / samples), 4 * spread, 0.02)
    return round(share * samples) >= MIN_ERRORS and share > normal + margin


def fit_model(training_vectors):
    model = IsolationForest(contamination="auto", random_state=42).fit(training_vectors)
    cutoff = min(-0.5, float(min(model.score_samples(training_vectors))))
    return model, cutoff


def unusual(vector, samples, usual_errors, fitted_model):
    """Name what stands out in one window, if anything."""
    failures = error_share(vector, FAILURE_FEATURES)
    if failures >= 0.5:
        return "outage"
    if elevated(failures, samples, usual_errors[0] if usual_errors else WARM_UP_FAILURES):
        return "server"
    if fitted_model is None:
        return None
    if elevated(error_share(vector, CLIENT_ERROR_FEATURES), samples, usual_errors[1]):
        return "client"
    model, cutoff = fitted_model
    score = model.score_samples([vector])[0]
    if score < cutoff and not math.isclose(score, cutoff, abs_tol=1e-9):
        return "traffic"
    return None


def consume(r: redis.Redis, training_target: int):
    state = r.hgetall(STATE_KEY)
    last_id = state.get("cursor", "0-0")
    training = json.loads(state.get("training", "[]"))[-training_target:]
    usual_errors = model = None
    if len(training) == training_target:
        # Checkpoints from before error baselines were stored learn one from their training windows.
        saved = state.get("usual_errors")
        usual_errors = json.loads(saved) if saved else learn_errors(training)
        model = fit_model(training)
    recent = []  # Accepted windows since the last baseline update.
    failed_requests = streak = 0
    last_window = state.get("last_window")
    status = {
        "cleanWindows": len(training),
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
                samples = int(fields["sample_count"])
                cause = unusual(vector, samples, usual_errors, model)
                if cause == "outage":
                    # One failed request on a quiet service is not an outage. Add up consecutive windows.
                    failed_requests += round(error_share(vector, FAILURE_FEATURES) * samples)
                    alert = failed_requests >= MIN_ERRORS
                    streak = streak + 1 if alert else 0
                else:
                    failed_requests = 0
                    alert = cause is not None and streak > 0
                    streak = streak + 1 if cause else 0
                if alert:
                    kind, message = ALERTS[cause]
                    pipe.xadd(
                        ALERT_STREAM,
                        {
                            "message": message,
                            "severity": "high",
                            "kind": kind,
                            "source": "model",
                            "fingerprint_id": entry_id,
                        },
                        maxlen=100,
                        approximate=False,
                    )
                # Follow traffic and client errors as they change, but keep the first server error
                # baseline. Otherwise a slowly failing service would become the new normal.
                if cause in (None, "client", "traffic"):
                    if usual_errors is None:
                        training = [*training, vector]
                        updated = True
                        if len(training) == training_target:
                            usual_errors = learn_errors(training)
                            model = fit_model(training)
                            print("AI service entered detection mode.")
                    else:
                        recent = [*recent, vector][-training_target:]
                        # A new pattern must last a full batch before it counts as normal.
                        updated = len(recent) == training_target and not 0 < streak < training_target
                        if updated:
                            training, recent = recent, []
                            usual_errors = [usual_errors[0], learn_errors(training)[1]]
                            model = fit_model(training)
                    if updated:
                        status["cleanWindows"] = len(training)
                        state_update["training"] = json.dumps(training)
                        if usual_errors is not None:
                            state_update["usual_errors"] = json.dumps(usual_errors)
            pipe.hset(STATE_KEY, mapping=state_update)
            pipe.set(STATUS_KEY, json.dumps(status), ex=STATUS_TTL_SECONDS)
            pipe.execute()
        last_id = entry_id


def main():
    r = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    training_target = min(600, max(4, int(os.getenv("TRAINING_TARGET", "8"))))
    while True:
        try:
            consume(r, training_target)
        except redis.RedisError as exc:
            print(f"AI service waiting for Redis: {exc}")
            time.sleep(2)


if __name__ == "__main__":
    main()
