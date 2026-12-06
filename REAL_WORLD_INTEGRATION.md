# Integration scenarios

These are example applications of the supported HTTP, business-rule, log-rule, and Prometheus paths. Use a synthetic fixture first and validate expected behavior with representative, approved data before relying on alerts operationally.

| Scenario | Measurements to send | What to verify |
| --- | --- | --- |
| E-commerce checkout | Completed responses on stable order and checkout route templates. Send order failures as a numeric business metric with an expected range. | A deliberately out-of-range value produces a business-rule alert with a checkout service label. The alert omits the business value and customer details. |
| Transaction service | Final response status, duration, and an aggregate rejection count. Use safe service labels and discard account IDs and transaction references at the application boundary. | Completed requests generate one measurement per instrumented response. Latency remains available for inspection. Version 1 HTTP failure detection uses observed status shares. |
| SaaS API | Increment cumulative `http_requests_total` counters with a job label, a status code, and a stable method and route label. Send error-level events from a test handler independently. | The Prometheus overlay warms on valid clean windows, reports source failures, and recovers after rebaselining. The independent log rule uses a generic alert summary. |

## Turn a scenario into a reproducible check

1. Start an isolated collector and use the [integration guide](INTEGRATION_GUIDE.md) to exercise accepted and rejected inputs.
2. Confirm that the expected measurements reach the intended Redis streams or counters, and that raw content and identifying data are absent from the stored records.
3. For HTTP detector tests, record clean windows and a controlled incident. Use observed requests and verify model or rule attribution rather than assuming that changing an arbitrary metric affects detection.
4. Inspect the dashboard and its history API during an incident and a BFF interruption. Verify that the same retained event appears once after reconnect.
5. Record fixture size, true and false alerts, missed incidents, and the time interval used for latency measurements. Establish external throughput, accuracy, and recovery targets using representative data and the intended deployment topology.

Use the [testing guide](docs/TESTING.md) for repository checks and the [deployment guide](deployments/README.md#disposable-qualification) for the isolated HTTPS drill.
