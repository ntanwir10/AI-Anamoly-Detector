import json
import unittest
from unittest.mock import MagicMock

import redis

from detector import STATUS_KEY, alert_kind, consume, fit_model, parse_vector


def fingerprint(*, failures=0):
    vector = [0.0] * 20
    vector[0] = (4 - failures) / 4
    vector[1] = failures / 4
    vector[7] = (4 - failures) / 4
    vector[15] = failures / 4
    vector[-1] = 2.0
    return {
        "data": json.dumps(vector),
        "sample_count": "4",
        "schema_version": "1",
        "window_start_ms": "1000",
        "window_end_ms": "3000",
    }


def stream_response(entry, fields):
    return [("system-fingerprints", [(entry, fields)])]


class DetectorTests(unittest.TestCase):
    def test_parser_rejects_legacy_nonfinite_and_inconsistent_windows(self):
        fields = fingerprint()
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

    def test_real_model_scores_known_clean_and_incident_fixtures(self):
        baseline = parse_vector(fingerprint())
        model = fit_model([baseline] * 4)
        self.assertIsNone(alert_kind(model, baseline))
        self.assertEqual(alert_kind(model, parse_vector(fingerprint(failures=4))), "rule")
        scored = MagicMock()
        scored.score_samples.return_value = [-0.7]
        self.assertEqual(alert_kind((scored, -0.5), baseline), "model")

    def test_consumer_checkpoints_and_alerts_only_after_warmup(self):
        client = MagicMock()
        client.hgetall.return_value = {}
        pipe = client.pipeline.return_value.__enter__.return_value
        baseline = fingerprint()
        incident = fingerprint(failures=4)
        client.xread.side_effect = [
            [],
            stream_response("1-0", {"data": "[1,2,3,4,5]"}),
            stream_response("2-0", incident),
            *(stream_response(f"{n}-0", baseline) for n in range(3, 8)),
            stream_response("8-0", incident),
            redis.ConnectionError("fixture disconnect"),
        ]
        with self.assertRaises(redis.ConnectionError):
            consume(client, 4)

        self.assertEqual(pipe.execute.call_count, 8)
        pipe.xadd.assert_called_once()
        args, kwargs = pipe.xadd.call_args
        self.assertEqual(args[0], "anomaly-alerts")
        self.assertEqual(args[1]["source"], "model")
        self.assertEqual(args[1]["kind"], "rule")
        self.assertEqual(args[1]["fingerprint_id"], "8-0")
        self.assertNotIn("service", args[1])
        self.assertEqual(kwargs, {"maxlen": 100, "approximate": False})
        window = {"startMs": 1000, "endMs": 3000}
        self.assertEqual(pipe.hset.call_args.kwargs["mapping"], {
            "cursor": "8-0", "last_window": json.dumps(window),
        })
        self.assertEqual(client.set.call_count, 2)
        for write in client.set.call_args_list:
            self.assertEqual(write.args[0], STATUS_KEY)
            self.assertEqual(write.kwargs, {"ex": 30})
            self.assertEqual(json.loads(write.args[1]), {
                "cleanWindows": 0, "targetWindows": 4, "lastWindow": None,
            })
        statuses = [json.loads(write.args[1]) for write in pipe.set.call_args_list]
        self.assertIsNone(statuses[0]["lastWindow"])
        self.assertEqual([status["cleanWindows"] for status in statuses], [0, 0, 1, 2, 3, 4, 4, 4])
        self.assertEqual(statuses[-1]["lastWindow"], window)

        client.hgetall.return_value = {
            "cursor": "8-0",
            "last_window": json.dumps(window),
            "training": json.dumps([parse_vector(baseline)] * 4),
        }
        client.xread.reset_mock(side_effect=True)
        client.xread.side_effect = redis.ConnectionError("fixture disconnect")
        with self.assertRaises(redis.ConnectionError):
            consume(client, 4)
        client.xread.assert_called_once_with({"system-fingerprints": "8-0"}, count=1, block=10_000)
        self.assertEqual(json.loads(client.set.call_args.args[1]), statuses[-1])
