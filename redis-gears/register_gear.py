import os
import redis

REDIS_HOST = os.getenv("REDIS_HOST", "redis-stack")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

SCRIPT_FILE = os.path.join(os.path.dirname(__file__), "script.py")


def main():
    print(f"Connecting to Redis at {REDIS_HOST}:{REDIS_PORT}")
    r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)

    with open(SCRIPT_FILE, encoding="utf-8") as f:
        code = f.read()
    response = r.execute_command("RG.PYEXECUTE", code)
    print("RedisGears demo script executed:", response)


if __name__ == "__main__":
    main()
