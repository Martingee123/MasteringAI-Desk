import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
from datetime import date
from unittest.mock import patch

from lseg_process_reader import IsolatedLSEGReader
from lseg_closes_reader import LSEGReadError


class IsolatedReaderTests(unittest.TestCase):
    def test_forwards_normalized_result_and_uses_stdin(self):
        output = {"ok": True, "data": {"ticker": "FICT", "observations": []}}
        with patch("lseg_process_reader.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(output), "")) as run:
            result = IsolatedLSEGReader("fake-python").daily_closes("FICT", date(2026, 1, 1), date(2026, 1, 2))
        self.assertEqual(result, output["data"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["ticker"], "FICT")
        self.assertNotIn("FICT", run.call_args.args[0])

    def test_worker_protocol_runs_in_a_separate_python_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("lseg_worker.py").write_text(Path("lseg_worker.py").read_text(encoding="utf-8"), encoding="utf-8")
            root.joinpath("lseg_closes_reader.py").write_text(
                "class LSEGReadError(Exception): pass\n"
                "class LSEGClosesReader:\n"
                " def daily_closes(self, ticker, start, end): return {'ticker': ticker, 'observations': []}\n",
                encoding="utf-8")
            with patch("lseg_process_reader.ROOT", root):
                result = IsolatedLSEGReader(sys.executable).daily_closes("FICT", "2026-01-01", "2026-01-02")
        self.assertEqual(result, {"ticker": "FICT", "observations": []})

    def test_failure_is_sanitized_and_fail_closed(self):
        with patch("lseg_process_reader.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "private detail", "secret")):
            with self.assertRaises(LSEGReadError) as caught:
                IsolatedLSEGReader("fake-python").daily_closes("FICT", "2026-01-01", "2026-01-02")
        self.assertEqual(caught.exception.category, "LSEG_WORKER_UNAVAILABLE")
        self.assertNotIn("secret", str(caught.exception))

    def test_worker_error_keeps_category(self):
        response = json.dumps({"ok": False, "category": "APP_KEY_CONFIGURATION", "phase": "SESSION"})
        with patch("lseg_process_reader.subprocess.run", return_value=subprocess.CompletedProcess([], 0, response, "")):
            with self.assertRaises(LSEGReadError) as caught:
                IsolatedLSEGReader("fake-python").daily_closes("FICT", "2026-01-01", "2026-01-02")
        self.assertEqual(caught.exception.category, "APP_KEY_CONFIGURATION")


if __name__ == "__main__":
    unittest.main()
