import json
import os
import time

import redis

REDIS_HOST = os.getenv("REDIS_HOST", "redis-stack")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
# A hosted Redis supplies REDIS_URL with its password, and rediss:// for TLS.
REDIS_URL = os.getenv("REDIS_URL") or f"redis://{REDIS_HOST}:{REDIS_PORT}"
INTERVAL_SECONDS = max(1, int(os.getenv("INTERVAL_SECONDS", "5")))

IMPORTANT_ENDPOINTS = (
    "GET:/api/data",
    "GET:/api/error",
    "GET:/api/users",
    "POST:/api/users",
    "GET:/api/orders",
    "GET:/api/admin",
    "GET:/api/gateway",
)
STATUS_CODES = (
    "200", "201", "400", "401", "403", "404", "409", "429", "500", "502", "503", "599",
)
# These have no feature of their own, so they count toward 400 or 500.
OTHER_ERRORS = tuple(str(code) for code in range(400, 600) if str(code) not in STATUS_CODES)
STREAM_KEY = "system-fingerprints"
SCHEMA_VERSION = "1"
STREAM_LIMIT = 600


def read_snapshot(r: redis.Redis):
    with r.pipeline(transaction=True) as pipe:
        pipe.execute_command("CMS.INFO", "status-codes")
        pipe.execute_command("CMS.QUERY", "endpoint-frequency", *IMPORTANT_ENDPOINTS)
        pipe.execute_command("CMS.QUERY", "status-codes", *STATUS_CODES, *OTHER_ERRORS)
        info, endpoints, statuses = pipe.execute()

    sample_count = int(dict(zip(info[::2], info[1::2]))["count"])
    outcomes = dict.fromkeys(STATUS_CODES, 0)
    for code, count in zip(STATUS_CODES + OTHER_ERRORS, statuses, strict=True):
        outcomes[code if code in outcomes else code[0] + "00"] += int(count)
    counts = (sample_count, *map(int, endpoints), *outcomes.values())
    if len(counts) != 1 + len(IMPORTANT_ENDPOINTS) + len(STATUS_CODES):
        raise ValueError("Unexpected Redis sketch response")
    return time.time_ns() // 1_000_000, counts


def write_window(r: redis.Redis, previous, current):
    start_ms, before = previous
    end_ms, after = current
    sample_count, *counts = (new - old for old, new in zip(before, after))
    if end_ms <= start_ms or any(count < 0 for count in (sample_count, *counts)):
        return  # Restart/reset detected. Rebaseline from the current snapshot.
    if sample_count == 0:
        return

    # CMS counts are estimates. Bound each share by the measured number of outcomes.
    vector = [min(count, sample_count) / sample_count for count in counts]
    vector.append(sample_count * 1000 / (end_ms - start_ms))
    r.xadd(
        STREAM_KEY,
        {
            "schema_version": SCHEMA_VERSION,
            "window_start_ms": start_ms,
            "window_end_ms": end_ms,
            "sample_count": sample_count,
            "data": json.dumps(vector, allow_nan=False),
        },
        maxlen=STREAM_LIMIT,
        approximate=False,
    )


def main():
    r = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    previous = None
    print("Aggregator waiting for two valid Redis sketch snapshots.")
    while True:
        try:
            current = read_snapshot(r)
            if previous is not None:
                write_window(r, previous, current)
            previous = current
        except (redis.RedisError, ValueError, KeyError, TypeError) as exc:
            previous = None
            print(f"Aggregator skipped a window: {exc}")
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
