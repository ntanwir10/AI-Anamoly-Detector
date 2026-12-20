const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const { pipeline } = require("node:stream");

const files = "/fixture/files/";
const token = fs.readFileSync(files + "prometheus-token", "utf8").trim();
let success = 100;
let failure = 0;

http.createServer((request, response) => {
  if (request.url !== "/metrics") return response.writeHead(404).end();
  const phase = fs.readFileSync(files + "mode", "utf8").trim();
  if (phase === "baseline") success += 20;
  if (phase === "incident") failure += 20;
  response.writeHead(200, { "Content-Type": "text/plain; version=0.0.4" });
  response.end([
    "# TYPE http_requests_total counter",
    'http_requests_total{method="GET",route="/api/data",status="200"} ' + success,
    'http_requests_total{method="GET",route="/api/error",status="500"} ' + failure,
    "",
  ].join("\n"));
}).listen(9330, "0.0.0.0");

https.createServer({
  key: fs.readFileSync(files + "privkey.pem"),
  cert: fs.readFileSync(files + "fullchain.pem"),
}, (request, response) => {
  if (request.headers.authorization !== "Bearer " + token) return response.writeHead(401).end();
  const url = new URL(request.url, "https://traffic-fixture");
  if (request.method !== "GET" || url.pathname !== "/api/v1/query") {
    return response.writeHead(404).end();
  }
  const upstream = http.get("http://prometheus:9090" + url.pathname + url.search, { timeout: 2500 }, (result) => {
    response.writeHead(result.statusCode, { "Content-Type": "application/json" });
    pipeline(result, response, () => {});
  });
  upstream.on("timeout", () => upstream.destroy(new Error("timeout")));
  upstream.on("error", () => { if (!response.headersSent) response.writeHead(502).end(); });
}).listen(9443, "0.0.0.0");
