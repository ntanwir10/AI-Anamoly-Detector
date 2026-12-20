import json
import unittest
from unittest.mock import MagicMock, Mock

from aggregator import IMPORTANT_ENDPOINTS, OTHER_ERRORS, STATUS_CODES, read_snapshot, write_window


class WindowTests(unittest.TestCase):
    def test_reads_sketch_snapshot_in_one_transaction(self):
        redis = MagicMock()
        pipe = redis.pipeline.return_value.__enter__.return_value
        endpoints = [1] * len(IMPORTANT_ENDPOINTS)
        statuses = dict.fromkeys(STATUS_CODES + OTHER_ERRORS, 0) | {"200": 30, "400": 1, "500": 2}
        statuses |= {"422": 3, "501": 1, "504": 5}
        pipe.execute.return_value = (
            ["width", 100000, "count", 42], endpoints, list(statuses.values()),
        )
        _, counts = read_snapshot(redis)
        self.assertEqual(len(counts), 20)
        self.assertEqual(counts[:8], (42, *endpoints))
        # Error codes without their own feature count toward 400 or 500.
        shares = dict(zip(STATUS_CODES, counts[8:]))
        self.assertEqual({code: n for code, n in shares.items() if n}, {"200": 30, "400": 4, "500": 8})
        self.assertEqual(pipe.execute_command.call_args.args[2:], STATUS_CODES + OTHER_ERRORS)
        redis.pipeline.assert_called_once_with(transaction=True)
        self.assertEqual(pipe.execute_command.call_count, 3)

    def test_window_uses_observed_deltas_and_bounds_the_stream(self):
        redis = Mock()
        endpoints = len(IMPORTANT_ENDPOINTS)
        statuses = len(STATUS_CODES)
        before = (10, *([5] * endpoints), *([1] * statuses))
        after = (14, before[1] + 3, *before[2:-1], before[-1] + 1)
        write_window(redis, (1000, before), (3000, after))
        (stream, fields), options = redis.xadd.call_args
        self.assertEqual(stream, "system-fingerprints")
        self.assertEqual(options, {"maxlen": 600, "approximate": False})
        self.assertEqual(fields["sample_count"], 4)
        self.assertEqual(fields["schema_version"], "1")
        vector = json.loads(fields["data"])
        self.assertEqual(vector[0], 0.75)
        self.assertEqual(vector[-2:], [0.25, 2.0])
        self.assertEqual(sum(vector[1:-2]), 0)

        redis.reset_mock()
        write_window(redis, (3000, after), (4000, after))
        write_window(redis, (3000, after), (4000, before))
        redis.xadd.assert_not_called()
