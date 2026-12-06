import json
import unittest
from unittest.mock import MagicMock, Mock

from aggregator import IMPORTANT_ENDPOINTS, STATUS_CODES, read_snapshot, write_window


class WindowTests(unittest.TestCase):
    def test_reads_sketch_snapshot_in_one_transaction(self):
        redis = MagicMock()
        pipe = redis.pipeline.return_value.__enter__.return_value
        endpoints = [1] * len(IMPORTANT_ENDPOINTS)
        statuses = [2] * len(STATUS_CODES)
        pipe.execute.return_value = (["width", 100000, "count", 42], endpoints, statuses)
        _, counts = read_snapshot(redis)
        self.assertEqual(counts, (42, *endpoints, *statuses))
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
