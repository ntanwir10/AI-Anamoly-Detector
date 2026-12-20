import json
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class GearsDemoTests(unittest.TestCase):
    def test_writes_one_bounded_demo_fingerprint(self):
        execute = Mock(side_effect=[[3, 1], [6, 2, 0], "1-0"])
        redisgears = SimpleNamespace(executeCommand=execute, log=Mock())
        with patch.dict(sys.modules, {"redisgears": redisgears}):
            runpy.run_path(str(Path(__file__).with_name("script.py")))

        self.assertEqual(execute.call_count, 3)
        command = execute.call_args.args
        self.assertEqual(
            command[:-1], ("XADD", "gears-demo-fingerprints", "MAXLEN", "100", "*", "data")
        )
        self.assertEqual(json.loads(command[-1]), [0.75, 0.25, 0.75, 0.25, 0.0])
