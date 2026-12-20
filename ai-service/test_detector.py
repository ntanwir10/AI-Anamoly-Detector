import contextlib
import io
import json
import random
import unittest
from unittest.mock import MagicMock

import redis

from detector import STATE_KEY, STATUS_KEY, consume, parse_vector

ENDPOINTS = 7
USUAL_ROUTES = (7, 0, 5, 1, 4, 1, 2)
STATUSES = ("200", "201", "400", "401", "403", "404", "409", "429", "500", "502", "503", "599")


def window(requests=50, routes=(1,), **errors):
    """One 5-second fingerprint, for example window(50, s500=10)."""
    vector = [0.0] * 20
    for index, share in enumerate(routes):
        vector[index] = share / sum(routes)
    vector[ENDPOINTS] = (requests - sum(errors.values())) / requests
    for status, count in errors.items():
        vector[ENDPOINTS + STATUSES.index(status[1:])] = count / requests
    vector[-1] = requests / 5
    return {
        "data": json.dumps(vector), "sample_count": str(requests), "schema_version": "1",
        "window_start_ms": "1000", "window_end_ms": "6000",
    }


class FakeRedis:
    """Replays windows through the real consumer and keeps what it stores."""

    def __init__(self, state=None):
        self.state = dict(state or {})
        self.alerts = []
        self.statuses = []

    def run(self, *windows, target=8):
        self.pending = list(windows)
        self.alerts = []
        with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(redis.ConnectionError):
            consume(self, target)
        return [alert["fingerprint_id"] for alert in self.alerts]

    def hgetall(self, _):
        return dict(self.state)

    def xread(self, streams, **_):
        if not self.pending:
            raise redis.ConnectionError("fixture disconnect")
        (last_id,) = streams.values()
        entry_id = f"{int(last_id.split('-')[0]) + 1}-0"
        return [("stream", [(entry_id, self.pending.pop(0))])]

    def pipeline(self, **_):
        return contextlib.nullcontext(self)

    def xadd(self, stream, fields, **options):
        assert (stream, options) == ("anomaly-alerts", {"maxlen": 100, "approximate": False})
        self.alerts.append(fields)

    def hset(self, key, mapping):
        assert key == STATE_KEY
        self.state.update(mapping)

    def set(self, _, value, **__):
        self.statuses.append(json.loads(value))

    def execute(self):
        pass


def trained(*normal, target=8):
    """A detector that has just finished warming up. With 8 windows, the next one is number 9."""
    store = FakeRedis()
    assert store.run(*(normal or [window()] * target), target=target) == []
    assert store.statuses[-1]["cleanWindows"] == target
    return store


def traffic(chance, *weights):
    """About 50 requests spread over routes by weight."""
    hits = chance.choices(range(len(weights)), weights, k=chance.randint(45, 55))
    return window(len(hits), routes=[hits.count(route) for route in range(len(weights))])


class ParserTests(unittest.TestCase):
    def test_parser_rejects_legacy_nonfinite_and_inconsistent_windows(self):
        fields = window()
        self.assertIsNotNone(parse_vector(fields))
        for update in (
            {"schema_version": "0"},
            {"data": "[1,2,3,4,5]"},
            {"data": fields["data"].replace("0.0", "NaN", 1)},
            {"sample_count": "0"},
            {"sample_count": "3"},
            {"window_end_ms": "999"},
        ):
            self.assertIsNone(parse_vector({**fields, **update}))


class DetectionTests(unittest.TestCase):
    def test_total_outage_alerts_at_once_for_every_server_error(self):
        for status in ("s500", "s502", "s503", "s599"):
            with self.subTest(status=status):
                store = trained()
                self.assertEqual(store.run(window(), window(**{status: 50})), ["10-0"])
                alert = store.alerts[0]
                self.assertEqual(
                    (alert["kind"], alert["source"], alert["severity"]), ("rule", "model", "high"))
                self.assertIn("Server errors", alert["message"])

    def test_outage_during_warm_up_alerts_and_is_not_learned(self):
        store = FakeRedis()
        outage = window(s500=50)
        self.assertEqual(store.run(window(), window(), outage, outage), ["3-0", "4-0"])
        self.assertEqual(store.statuses[-1]["cleanWindows"], 2)
        # From the very first window, with no normal traffic ever seen.
        self.assertEqual(FakeRedis().run(*[outage] * 10), [f"{n}-0" for n in range(1, 11)])

    def test_heavy_partial_failure_alerts_during_warm_up(self):
        store = FakeRedis()
        self.assertEqual(store.run(window(), *[window(s500=20)] * 3), ["3-0", "4-0"])
        self.assertEqual(store.statuses[-1]["cleanWindows"], 1)

    def test_partial_server_failures_alert_on_the_second_window(self):
        for failures in (5, 10, 15):
            with self.subTest(failures=failures):
                self.assertEqual(
                    trained().run(window(), *[window(s503=failures)] * 3), ["11-0", "12-0"])

    def test_client_error_flood_alerts_and_names_the_cause(self):
        for status in ("s400", "s401", "s404", "s429"):
            with self.subTest(status=status):
                store = trained()
                self.assertEqual(store.run(*[window(**{status: 25})] * 2), ["10-0"])
                self.assertEqual(store.alerts[0]["kind"], "rule")
                self.assertIn("Client errors", store.alerts[0]["message"])

    def test_one_odd_window_is_not_an_alert(self):
        odd = window(s500=10)
        self.assertEqual(trained().run(odd, window(), odd, window(), odd), [])

    def test_alerts_stop_when_the_service_recovers(self):
        store = trained()
        self.assertEqual(store.run(window(s500=50), window(s500=20), *[window()] * 5), ["9-0", "10-0"])

    def test_quiet_service_needs_five_failed_requests(self):
        quiet, failed = window(1), window(1, s500=1)
        self.assertEqual(trained(*[quiet] * 8).run(failed, quiet, failed, failed, quiet), [])
        self.assertEqual(trained(*[quiet] * 8).run(*[failed] * 6), ["13-0", "14-0"])
        starting = FakeRedis()
        self.assertEqual(starting.run(*[failed] * 5), ["5-0"])
        self.assertEqual(starting.statuses[-1]["cleanWindows"], 0)

    def test_background_errors_are_learned_and_a_rise_is_still_detected(self):
        chance = random.Random(7)

        def busy(rate):
            return window(500, s500=sum(chance.random() < rate for _ in range(500)))

        for usual, worse in ((0.01, 0.08), (0.05, 0.2)):
            with self.subTest(usual=usual):
                store = trained(*[busy(usual) for _ in range(20)], target=20)
                store.run(*[busy(usual) for _ in range(40)], target=20)
                self.assertNotIn("rule", [alert["kind"] for alert in store.alerts])
                self.assertIn("62-0", store.run(busy(worse), busy(worse), target=20))
                self.assertEqual(store.alerts[-1]["kind"], "rule")

    def test_error_rate_that_always_jumps_around_is_normal(self):
        bursty = [window(500, s500=failed) for failed in (0, 60, 5, 45, 20, 60, 0, 30)]
        self.assertEqual(trained(*bursty).run(*bursty, *[window(500, s500=60)] * 3), [])

    def test_steady_client_errors_are_normal(self):
        usual = window(200, s404=60)
        self.assertEqual(trained(*[usual] * 8).run(*[usual] * 10), [])

    def test_client_errors_that_drift_over_the_day_are_normal(self):
        # 5% to 25% of requests return 404, one more percent every eight windows.
        drift = [window(200, s404=10 + 2 * (step // 8)) for step in range(160)]
        self.assertEqual(trained(*[window(200, s404=10)] * 8).run(*drift), [])

    def test_lasting_rise_in_client_errors_alerts_then_becomes_normal(self):
        store = trained()
        alerts = store.run(*[window(s404=25)] * 30)
        self.assertEqual(alerts[0], "10-0")
        self.assertLess(len(alerts), 16)
        self.assertEqual(store.run(*[window(s404=25)] * 10), [])
        # Server errors never become normal this way.
        self.assertEqual(len(trained().run(*[window(s500=20)] * 30)), 29)

    def test_incident_is_reported_whenever_it_starts_between_baseline_updates(self):
        for target in (4, 8):
            for earlier in range(2 * target + 1):
                with self.subTest(target=target, earlier=earlier):
                    alerts = trained(target=target).run(
                        *[window()] * earlier, *[window(s404=25)] * 3 * target, target=target)
                    first = target + earlier + 2
                    # Every window alerts until the change has lasted a full batch.
                    self.assertEqual(alerts, [f"{n}-0" for n in range(first, first + target - 1)])

    def test_traffic_change_is_reported_whenever_it_starts_between_baseline_updates(self):
        chance = random.Random(3)
        usual = [traffic(chance, *USUAL_ROUTES) for _ in range(20)]
        moved = [traffic(chance, 1) for _ in range(5)]
        for earlier in (0, 10, 18, 19, 20, 39):
            with self.subTest(earlier=earlier):
                alerts = trained(*usual, target=20).run(
                    *(usual * 2)[:earlier], *moved, target=20)
                self.assertEqual(alerts, [f"{20 + earlier + n}-0" for n in range(2, 6)])

    def test_failures_that_creep_up_are_not_learned_as_normal(self):
        # One more failed request in every hundred, every four windows.
        alerts = trained(*[window(100)] * 8).run(*[window(100, s500=step // 4) for step in range(160)])
        self.assertTrue(alerts)
        failing_percent = (int(alerts[0].split("-")[0]) - 9) // 4
        self.assertLess(failing_percent, 12)

    def test_traffic_moving_to_one_route_alerts_then_becomes_normal(self):
        chance = random.Random(3)

        store = trained(*[traffic(chance, *USUAL_ROUTES) for _ in range(20)], target=20)
        alerts = store.run(*[traffic(chance, 1) for _ in range(40)], target=20)
        self.assertEqual(alerts[0], "22-0")
        self.assertEqual({alert["kind"] for alert in store.alerts}, {"model"})
        self.assertLess(int(alerts[-1].split("-")[0]), 50, "should accept the new pattern")


class StateTests(unittest.TestCase):
    def test_invalid_windows_only_move_the_cursor(self):
        store = FakeRedis()
        self.assertEqual(store.run({"data": "[1,2,3,4,5]"}, {**window(), "data": "{"}), [])
        self.assertEqual(store.state, {"cursor": "2-0"})
        self.assertIsNone(store.statuses[-1]["lastWindow"])

    def test_baselines_survive_a_restart(self):
        usual = window(s404=10)
        restarted = FakeRedis(trained(*[usual] * 8).state)
        self.assertEqual(restarted.run(*[usual] * 3), [])
        self.assertEqual(restarted.statuses[0]["cleanWindows"], 8)
        # A restart in the middle of an incident costs at most one window of confirmation.
        partial = window(s500=10, s404=10)
        self.assertEqual(restarted.run(partial), [])
        self.assertEqual(FakeRedis(restarted.state).run(partial, partial), ["14-0"])
        self.assertEqual(FakeRedis(restarted.state).run(window(s500=50)), ["13-0"])

    def test_restart_during_a_traffic_change_does_not_hide_it(self):
        chance = random.Random(3)
        store = trained(*[traffic(chance, *USUAL_ROUTES) for _ in range(20)], target=20)
        moved = [traffic(chance, 1) for _ in range(6)]
        self.assertEqual(store.run(*moved[:3], target=20), ["22-0", "23-0"])
        self.assertEqual(FakeRedis(store.state).run(*moved[3:], target=20), ["25-0", "26-0"])

    def test_error_baseline_is_not_relearned_after_a_restart(self):
        store = trained(*[window(100)] * 8)
        self.assertEqual(store.run(*[window(100, s500=3)] * 20), [])
        self.assertEqual(FakeRedis(store.state).run(*[window(100, s500=9)] * 2), ["30-0"])

    def test_checkpoint_from_the_previous_version_still_works(self):
        previous = {"cursor": "8-0", "training": json.dumps([parse_vector(window())] * 8)}
        self.assertEqual(FakeRedis(previous).run(window(), window(s500=50)), ["10-0"])
        # A larger target resumes warm-up with what was learned. A smaller one keeps the newest windows.
        larger = FakeRedis(previous)
        self.assertEqual(larger.run(*[window()] * 4, target=12), [])
        self.assertEqual([status["cleanWindows"] for status in larger.statuses], [8, 9, 10, 11, 12])
        smaller = FakeRedis(previous)
        self.assertEqual(smaller.run(window(), window(s500=50), target=4), ["10-0"])
        self.assertEqual(
            smaller.statuses[0], {"cleanWindows": 4, "targetWindows": 4, "lastWindow": None})

    def test_training_never_exceeds_the_target(self):
        store = trained()
        store.run(*[window()] * 20)
        self.assertEqual(len(json.loads(store.state["training"])), 8)
        self.assertEqual(store.statuses[-1], {
            "cleanWindows": 8, "targetWindows": 8, "lastWindow": {"startMs": 1000, "endMs": 6000},
        })

    def test_idle_stream_keeps_the_status_alive(self):
        client = MagicMock()
        client.hgetall.return_value = {}
        client.xread.side_effect = [[], redis.ConnectionError("fixture disconnect")]
        with self.assertRaises(redis.ConnectionError), contextlib.redirect_stdout(io.StringIO()):
            consume(client, 4)
        self.assertEqual(client.set.call_count, 2)
        for write in client.set.call_args_list:
            self.assertEqual((write.args[0], write.kwargs), (STATUS_KEY, {"ex": 30}))
            self.assertEqual(json.loads(write.args[1]), {
                "cleanWindows": 0, "targetWindows": 4, "lastWindow": None,
            })


if __name__ == "__main__":
    unittest.main()
