const routes = [
  ["/api/data", 30],
  ["/api/users", 20],
  ["/api/orders", 15],
  ["/api/admin", 5],
  ["/api/gateway", 10],
  ["/api/nonexistent", 5],
];
const totalWeight = routes.reduce((sum, [, weight]) => sum + weight, 0);

export function trafficGenerator(env) {
  const mode = env.ERROR_ONLY === "1" ? "incident" : env.DEMO_MODE || "mixed";
  const errorProbability = Number(env.ERROR_PROB ?? 0.3);
  const seed = env.DEMO_SEED ? Number(env.DEMO_SEED) : null;
  const modulus = 2147483647;

  if (!["baseline", "incident", "mixed"].includes(mode)) {
    throw new Error("DEMO_MODE must be baseline, incident, or mixed");
  }
  if (!Number.isFinite(errorProbability) || errorProbability < 0 || errorProbability > 1) {
    throw new Error("ERROR_PROB must be between 0 and 1");
  }
  if (seed !== null && (!Number.isInteger(seed) || seed < 1 || seed >= modulus)) {
    throw new Error("DEMO_SEED must be a positive integer below 2147483647");
  }

  let state = seed;
  const random = seed === null
    ? Math.random
    : () => {
        state = (16807 * state) % modulus;
        return state / modulus;
      };

  return () => {
    if (mode === "baseline") return { endpoint: "/api/data", method: "GET" };
    if (mode === "incident" || random() < errorProbability) {
      return { endpoint: "/api/error", method: "GET" };
    }
    let draw = random() * totalWeight;
    const [endpoint] = routes.find(([, weight]) => (draw -= weight) < 0);
    if (endpoint === "/api/users" && random() < 0.3) {
      const id = Math.floor(random() * 1000);
      return {
        endpoint,
        method: "POST",
        body: JSON.stringify({ name: `user_${id}`, email: `user${id}@example.com` }),
      };
    }
    return { endpoint, method: "GET" };
  };
}
