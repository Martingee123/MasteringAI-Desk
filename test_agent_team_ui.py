"""Fictional, fully offline tests for the local complete-One-Desk UI."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import requests

import agent_team_ui as ui


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_completed_run(run_root, ticker="MRVL"):
    folder = Path(run_root) / f"{ticker}_fictional"
    folder.mkdir(parents=True)
    verified = b"# Fictional verified report\n\nFictional claims only.\n"
    worksheet = b"# Fictional worksheet\n\n## Final View and Conviction\nFictional view.\n"
    filing = b"Fictional saved filing text.\n"
    (folder / "verified_report.md").write_bytes(verified)
    worksheet_name = "spinoff_worksheet_fictional.md"
    (folder / worksheet_name).write_bytes(worksheet)
    (folder / "10-K.txt").write_bytes(filing)
    manifest = {
        "ticker": ticker,
        "command_start": "2026-01-02T12:00:00-05:00",
        "order": list(ui.ORDER),
        "worksheet": worksheet_name,
        "filings": ["10-K.txt (10-K 0000000000-26-000001)"],
        "evidence": {
            "verified_report.md": sha(verified),
            worksheet_name: sha(worksheet),
            "10-K.txt": sha(filing),
        },
        "status": "completed",
    }
    (folder / "desk_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    final_path = folder / "desk_report.md"
    final_path.write_bytes(ui.compose(folder, manifest))
    return final_path


class FakeProcess:
    def __init__(self, command, *, root, return_code=0, block=None, fail_line=None, **_kwargs):
        self.command = command
        self.returncode = return_code
        self.root = Path(root)
        self.block = block
        self.fail_line = fail_line
        output_index = command.index("--output-root") + 1
        run_root = Path(command[output_index])
        if return_code == 0:
            self.final_path = make_completed_run(run_root, command[4])
            lines = []
            for name in ui.ORDER:
                lines.extend([f"[desk] {name}\n", f"[desk] {name} elapsed seconds: 0.125\n"])
            lines.append(f"Desk report: {self.final_path}\n")
            self._lines = lines
        else:
            self.final_path = None
            self._lines = ["[desk] Agent team\n", "Error: Agent team: fictional secret response body\n",
                           "[desk] Agent team elapsed seconds: 0.250\n"]
        self.stdout = self._iter_lines()

    def _iter_lines(self):
        for index, line in enumerate(self._lines):
            if self.block is not None and index == 1:
                self.block[0].set()
                self.block[1].wait(timeout=2)
            yield line

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def wait(self):
        return self.returncode


class OneDeskUITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.network_guard = patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("GUI tests must not make network requests"),
        )
        self.network_guard.start()

    def tearDown(self):
        self.network_guard.stop()
        self.temp.cleanup()

    def test_valid_tickers_and_standard_live_commands(self):
        for ticker in ("MRVL", "NVDA", "BRK.B", "ABC-1"):
            with self.subTest(ticker=ticker):
                self.assertEqual(ui.command_for({"ticker": ticker, "mode": "analysis"}, self.root)[4], ticker)
        standard = ui.command_for({"ticker": "mrvl", "mode": "analysis"}, self.root)
        live = ui.command_for({"ticker": "mrvl", "mode": "live"}, self.root)
        self.assertEqual(standard[:4], live[:4])
        self.assertEqual(standard[4], "MRVL")
        self.assertEqual(standard[5:], ["--output-root", str((self.root / "runs/desk").resolve())])
        self.assertEqual(live[5:], ["--output-root", str((self.root / "runs/live").resolve())])
        self.assertEqual(standard[1:3], ["-B", "-u"])

    def test_invalid_tickers_modes_and_extra_fields_rejected(self):
        for ticker in ("", "screen", "../MRVL", "MRVL;whoami", "$(cmd)", "A" * 21, " A "):
            with self.subTest(ticker=ticker):
                with self.assertRaises(ui.InputError):
                    ui.command_for({"ticker": ticker, "mode": "analysis"}, self.root)
        with self.assertRaises(ui.InputError):
            ui.command_for({"ticker": "MRVL", "mode": "anything"}, self.root)
        with self.assertRaises(ui.InputError):
            ui.command_for({"ticker": "MRVL", "mode": "analysis", "command": "whoami"}, self.root)

    def test_complete_run_uses_fixed_subprocess_and_reports_progress(self):
        calls = []
        def fake_popen(command, **kwargs):
            calls.append((command, kwargs))
            return FakeProcess(command, root=self.root, **kwargs)

        service = ui.RunService(self.root, popen=fake_popen)
        job_id = service.submit({"ticker": "MRVL", "mode": "analysis"})
        job = self.wait_for(service, job_id)
        self.assertEqual(job["status"], "completed")
        self.assertEqual([row["name"] for row in job["stages"]], list(ui.ORDER))
        self.assertTrue(all(row["status"] == "complete" for row in job["stages"]))
        self.assertTrue(all(row["elapsed_seconds"] == 0.125 for row in job["stages"]))
        self.assertGreaterEqual(job["elapsed_seconds"], 0)
        command, kwargs = calls[0]
        self.assertEqual(command, ui.command_for({"ticker": "MRVL", "mode": "analysis"}, self.root))
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["cwd"], self.root.resolve())
        self.assertEqual(kwargs["stderr"], ui.subprocess.STDOUT)
        self.assertTrue(job["report_available"])
        reports = service.report(job_id)
        self.assertIn("Fictional verified report", reports["verified_report"])
        self.assertIn("Fictional verified report", reports["desk_report"])

    def test_failed_run_reports_safe_stage_error_without_raw_output(self):
        def fake_popen(command, **kwargs):
            return FakeProcess(command, root=self.root, return_code=2, **kwargs)

        service = ui.RunService(self.root, popen=fake_popen)
        job_id = service.submit({"ticker": "MRVL", "mode": "analysis"})
        job = self.wait_for(service, job_id)
        self.assertEqual(job["status"], "failed")
        self.assertIn("Agent team", job["error"])
        self.assertNotIn("fictional secret response body", job["error"])
        self.assertFalse(job["report_available"])

    def test_duplicate_simultaneous_run_is_rejected(self):
        entered, release = threading.Event(), threading.Event()
        def fake_popen(command, **kwargs):
            return FakeProcess(command, root=self.root, block=(entered, release), **kwargs)

        service = ui.RunService(self.root, popen=fake_popen)
        job_id = service.submit({"ticker": "MRVL", "mode": "analysis"})
        self.assertTrue(entered.wait(timeout=2))
        try:
            with self.assertRaisesRegex(ui.InputError, "already active"):
                service.submit({"ticker": "NVDA", "mode": "live"})
        finally:
            release.set()
        self.assertEqual(self.wait_for(service, job_id)["status"], "completed")

    def test_completed_report_requires_manifest_hashes_and_exact_composition(self):
        run_root = self.root / "runs/desk"
        final_path = make_completed_run(run_root)
        reports = ui.validate_completed_run(final_path, run_root, "MRVL")
        self.assertIn("Fictional verified report", reports["verified_report"])
        self.assertIn("Final View and Conviction", reports["desk_report"])

        (final_path.parent / "verified_report.md").write_text("changed", encoding="utf-8")
        with self.assertRaises(ui.ReportValidationError):
            ui.validate_completed_run(final_path, run_root, "MRVL")

    def test_missing_or_changed_manifest_and_report_are_rejected(self):
        run_root = self.root / "runs/desk"
        final_path = make_completed_run(run_root)
        manifest_path = final_path.parent / "desk_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["status"] = "running"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ui.ReportValidationError):
            ui.validate_completed_run(final_path, run_root, "MRVL")

        final_path = make_completed_run(self.root / "other-run-root")
        with self.assertRaises(ui.ReportValidationError):
            ui.validate_completed_run(final_path, run_root, "MRVL")

    def test_path_traversal_and_request_security_helpers(self):
        self.assertIsNone(ui.asset_for_request("/../README.md"))
        self.assertIsNone(ui.asset_for_request("/%2e%2e/README.md"))
        self.assertIsNotNone(ui.asset_for_request("/app.js"))
        self.assertTrue(ui.valid_host("127.0.0.1:8501", 8501))
        self.assertFalse(ui.valid_host("localhost:8501", 8501))
        self.assertFalse(ui.valid_host("0.0.0.0:8501", 8501))
        self.assertTrue(ui.valid_origin("http://127.0.0.1:8501", 8501))
        self.assertFalse(ui.valid_origin("https://attacker.example", 8501))
        self.assertTrue(ui.valid_token("token", "token"))
        self.assertFalse(ui.valid_token("wrong", "token"))
        self.assertFalse(ui.JOB_ID.fullmatch("../" + "a" * 32))

    def test_server_refuses_non_loopback_bind(self):
        with self.assertRaisesRegex(ValueError, "127.0.0.1"):
            ui.LocalServer(("0.0.0.0", 0), ui.RunService(self.root))

    def test_evidence_path_traversal_is_rejected(self):
        run_root = self.root / "runs/desk"
        final_path = make_completed_run(run_root)
        manifest_path = final_path.parent / "desk_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["evidence"]["../outside.txt"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ui.ReportValidationError):
            ui.validate_completed_run(final_path, run_root, "MRVL")

    @staticmethod
    def wait_for(service, job_id):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            job = service.snapshot(job_id)
            if job["status"] != "running":
                return job
            time.sleep(0.01)
        raise AssertionError("fake One Desk subprocess did not finish")


if __name__ == "__main__":
    unittest.main()
