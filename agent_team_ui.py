"""Local browser interface for the complete One Desk CLI.

Start with ``python -B -u agent_team_ui.py``. The server binds only to loopback
and delegates every analysis step to the existing ``one_desk.py`` entry point.
"""

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from one_desk import ORDER, compose


ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "ui"
SYMBOL = re.compile(r"[A-Za-z][A-Za-z0-9.-]{0,19}\Z")
JOB_ID = re.compile(r"[a-f0-9]{32}\Z")
STAGE_START = re.compile(r"^\[desk\] (Seeker|Selection|Agent team|Worksheet|Numeric hook|Final report)$")
STAGE_DONE = re.compile(
    r"^\[desk\] (Seeker|Selection|Agent team|Worksheet|Numeric hook|Final report) "
    r"elapsed seconds: ([0-9]+(?:\.[0-9]+)?)$"
)
ERROR_STAGE = re.compile(
    r"^Error:\s*(?:Initialization:\s*)?(Seeker|Selection|Agent team|Worksheet|Numeric hook|Final report)\b"
)
RUN_ROOTS = {"analysis": Path("runs/desk"), "live": Path("runs/live")}
ASSET_ROUTES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


class InputError(ValueError):
    """A safe, user-correctable run-form error."""


class ReportValidationError(ValueError):
    """Saved One Desk outputs are incomplete, changed, or outside the run root."""


def output_root_for(mode, root=ROOT):
    if mode not in RUN_ROOTS:
        raise InputError("Choose Standard analysis or Live earnings mode.")
    return (Path(root) / RUN_ROOTS[mode]).resolve()


def command_for(payload, root=ROOT):
    """Build fixed argv for One Desk; form values never become a shell command."""
    if not isinstance(payload, dict) or set(payload) != {"ticker", "mode"}:
        raise InputError("Enter a ticker and choose a run mode.")
    ticker, mode = payload["ticker"], payload["mode"]
    if not isinstance(ticker, str) or not SYMBOL.fullmatch(ticker):
        raise InputError("Enter a ticker beginning with a letter, using letters, numbers, dots, or hyphens.")
    ticker = ticker.upper()
    if ticker.casefold() == "screen":
        raise InputError("Enter a company ticker; screen is not a ticker.")
    run_root = output_root_for(mode, root)
    return [sys.executable, "-B", "-u", str(Path(root).resolve() / "one_desk.py"),
            ticker, "--output-root", str(run_root)]


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_completed_run(report_path, run_root, ticker):
    """Validate a completed run and return report text without exposing its path."""
    try:
        allowed_root = Path(run_root).resolve()
        path = Path(report_path)
        path = (path if path.is_absolute() else ROOT / path).resolve()
        if not path.is_relative_to(allowed_root) or path.name != "desk_report.md":
            raise ReportValidationError("The completed report is outside the selected run folder.")
        folder = path.parent
        manifest_path = folder / "desk_manifest.json"
        if (not manifest_path.is_file()
                or not manifest_path.resolve().is_relative_to(folder)):
            raise ReportValidationError("The completed run manifest is missing.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (not isinstance(manifest, dict) or manifest.get("status") != "completed"
                or manifest.get("ticker") != ticker
                or manifest.get("order") != list(ORDER)):
            raise ReportValidationError("The One Desk run is not marked complete for this ticker.")

        evidence = manifest.get("evidence")
        worksheet = manifest.get("worksheet")
        if (not isinstance(evidence, dict) or "verified_report.md" not in evidence
                or not isinstance(worksheet, str) or worksheet not in evidence):
            raise ReportValidationError("Required verified-report or worksheet evidence is not in the manifest.")
        for relative, expected in evidence.items():
            if (not isinstance(relative, str) or "\\" in relative or ":" in relative
                    or not re.fullmatch(r"[a-f0-9]{64}", str(expected))):
                raise ReportValidationError("The run contains an invalid evidence reference.")
            candidate = PurePosixPath(relative)
            if candidate.is_absolute() or ".." in candidate.parts or not candidate.parts:
                raise ReportValidationError("The run contains an unsafe evidence reference.")
            source = folder.joinpath(*candidate.parts).resolve()
            if not source.is_relative_to(folder) or not source.is_file() or _sha256(source) != expected:
                raise ReportValidationError("Saved run evidence is missing or has changed.")

        verified_path = folder / "verified_report.md"
        if not verified_path.is_file() or not path.is_file():
            raise ReportValidationError("A required completed report is missing.")
        final_bytes = path.read_bytes()
        if not final_bytes.strip() or final_bytes != compose(folder, manifest):
            raise ReportValidationError("The final report does not match its verified report and worksheet evidence.")
        return {
            "verified_report": verified_path.read_text(encoding="utf-8"),
            "desk_report": final_bytes.decode("utf-8"),
        }
    except ReportValidationError:
        raise
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise ReportValidationError("The saved One Desk report could not be validated.") from None


def asset_for_request(path):
    """Return an allowlisted static asset; never map a request path to disk."""
    return ASSET_ROUTES.get(path)


def valid_host(host, port):
    return host == f"127.0.0.1:{port}"


def valid_origin(origin, port):
    return origin == f"http://127.0.0.1:{port}"


def valid_token(supplied, expected):
    return isinstance(supplied, str) and hmac.compare_digest(supplied, expected)


class RunService:
    """One active One Desk subprocess; only progress and validated reports leave it."""

    def __init__(self, root=ROOT, popen=None):
        self.root = Path(root).resolve()
        self._popen = popen or subprocess.Popen
        self._lock = threading.RLock()
        self._jobs = {}
        self._private = {}
        self._active = None

    def submit(self, payload):
        command = command_for(payload, self.root)
        ticker = payload["ticker"].strip().upper()
        mode = payload["mode"]
        with self._lock:
            if self._active is not None:
                raise InputError("A One Desk run is already active. Wait for it to finish.")
            job_id = uuid.uuid4().hex
            now = time.monotonic()
            job = {
                "id": job_id, "ticker": ticker, "mode": mode, "status": "running",
                "stage": None, "stages": [], "elapsed_seconds": 0.0,
                "stage_elapsed_seconds": 0.0, "error": "", "report_available": False,
                "_started": now, "_stage_started": None,
            }
            self._jobs[job_id] = job
            self._active = job_id
            self._prune_jobs()
            worker = threading.Thread(target=self._execute, args=(job_id, command), daemon=True)
            try:
                worker.start()
            except Exception:
                self._active = None
                del self._jobs[job_id]
                raise
            return job_id

    def _prune_jobs(self):
        while len(self._jobs) > 8:
            old_id = next(iter(self._jobs))
            if old_id == self._active:
                break
            self._jobs.pop(old_id, None)
            self._private.pop(old_id, None)

    def _consume_line(self, job_id, line):
        now = time.monotonic()
        start = STAGE_START.fullmatch(line)
        done = STAGE_DONE.fullmatch(line)
        with self._lock:
            job = self._jobs[job_id]
            if start:
                stage = start.group(1)
                job["stage"] = stage
                job["_stage_started"] = now
                if not job["stages"] or job["stages"][-1]["name"] != stage:
                    job["stages"].append({"name": stage, "status": "running", "elapsed_seconds": None})
            elif done:
                stage, seconds = done.group(1), float(done.group(2))
                for row in reversed(job["stages"]):
                    if row["name"] == stage:
                        row["status"] = "complete"
                        row["elapsed_seconds"] = seconds
                        break
                if job["stage"] == stage:
                    job["stage"] = None
                    job["_stage_started"] = None
            job["elapsed_seconds"] = round(now - job["_started"], 3)

    @staticmethod
    def _error_stage(line):
        match = ERROR_STAGE.match(line)
        return match.group(1) if match else None

    def _execute(self, job_id, command):
        with self._lock:
            job = self._jobs[job_id]
            mode, ticker = job["mode"], job["ticker"]
        report_path = None
        error_line = ""
        process_error = False
        environment = dict(os.environ)
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUNBUFFERED"] = "1"
        try:
            with self._popen(
                command, cwd=self.root, env=environment, shell=False,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process:
                for raw in process.stdout:
                    line = raw.rstrip("\r\n")
                    self._consume_line(job_id, line)
                    if line.startswith("Error:"):
                        error_line = line
                    elif line.startswith("Desk report: "):
                        report_path = line.removeprefix("Desk report: ").strip()
                return_code = process.wait()
            if return_code != 0:
                stage = self._error_stage(error_line)
                if stage is None:
                    with self._lock:
                        stage = self._jobs[job_id]["stage"]
                detail = f"One Desk failed during {stage}." if stage else "One Desk could not complete."
                raise RuntimeError(detail + " No verified report is available; sensitive CLI details are not shown here.")
            if not report_path:
                raise RuntimeError("One Desk exited without publishing a final report.")
            expected_root = output_root_for(mode, self.root)
            validate_completed_run(report_path, expected_root, ticker)
            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "completed"
                job["stage"] = None
                job["_stage_started"] = None
                job["report_available"] = True
                job["elapsed_seconds"] = round(time.monotonic() - job["_started"], 3)
                self._private[job_id] = (Path(report_path).resolve(), expected_root, ticker)
        except Exception as exc:
            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "failed"
                job["stage"] = job["stage"] or self._error_stage(error_line)
                job["_stage_started"] = None
                if isinstance(exc, ReportValidationError):
                    message = str(exc)
                elif isinstance(exc, RuntimeError) and str(exc).startswith("One Desk "):
                    message = str(exc)
                elif isinstance(exc, OSError):
                    message = "One Desk could not start or read its local output. Check the local Python environment."
                else:
                    message = "One Desk failed before a validated report was available. Sensitive details are not shown."
                job["error"] = message
                job["elapsed_seconds"] = round(time.monotonic() - job["_started"], 3)
        finally:
            with self._lock:
                if self._active == job_id:
                    self._active = None

    def snapshot(self, job_id=None):
        now = time.monotonic()
        with self._lock:
            if job_id is None:
                job_id = self._active or next(reversed(self._jobs), None)
            job = self._jobs.get(job_id)
            if job is None:
                return None
            result = {key: value for key, value in job.items() if not key.startswith("_")}
            if job["status"] == "running":
                result["elapsed_seconds"] = round(now - job["_started"], 3)
                if job["_stage_started"] is not None:
                    result["stage_elapsed_seconds"] = round(now - job["_stage_started"], 3)
            return json.loads(json.dumps(result))

    def report(self, job_id):
        with self._lock:
            job = self._jobs.get(job_id)
            private = self._private.get(job_id)
            if job is None or job["status"] != "completed" or private is None:
                raise ReportValidationError("A validated completed report is not available.")
        path, run_root, ticker = private
        return validate_completed_run(path, run_root, ticker)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, service):
        if address[0] != "127.0.0.1":
            raise ValueError("The GUI server may bind only to 127.0.0.1.")
        super().__init__(address, Handler)
        self.service = service
        self.form_token = secrets.token_urlsafe(32)


class Handler(BaseHTTPRequestHandler):
    server: LocalServer

    def log_message(self, *_args):
        # Do not log request bodies, reports, or environment values.
        return

    def send(self, status, body, content_type="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'none'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def local_request(self):
        return valid_host(self.headers.get("Host", ""), self.server.server_port)

    def do_GET(self):
        if not self.local_request():
            return self.send(403, {"error": "Use the printed 127.0.0.1 address."})
        path = urlsplit(self.path).path
        asset = asset_for_request(path)
        if asset:
            filename, mime = asset
            try:
                return self.send(200, (ASSETS / filename).read_bytes(), mime)
            except OSError:
                return self.send(500, {"error": "A local interface asset is unavailable."})
        if path == "/api/session":
            return self.send(200, {"token": self.server.form_token,
                                   "run": self.server.service.snapshot()})
        match = re.fullmatch(r"/api/runs/([a-f0-9]{32})", path)
        if match:
            job = self.server.service.snapshot(match.group(1))
            return self.send(200, job) if job else self.send(404, {"error": "Run not found."})
        match = re.fullmatch(r"/api/runs/([a-f0-9]{32})/report", path)
        if match:
            try:
                return self.send(200, self.server.service.report(match.group(1)))
            except ReportValidationError as exc:
                return self.send(409, {"error": str(exc)})
        self.send(404, {"error": "Not found."})

    def do_POST(self):
        if (not self.local_request()
                or not valid_origin(self.headers.get("Origin", ""), self.server.server_port)
                or not valid_token(self.headers.get("X-Run-Token", ""), self.server.form_token)):
            return self.send(403, {"error": "Reload the local page before starting a run."})
        if self.path != "/api/runs":
            return self.send(404, {"error": "Not found."})
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            return self.send(415, {"error": "Send the run form as JSON."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2048:
                raise InputError("The run form is empty or too large.")
            payload = json.loads(self.rfile.read(length))
            job_id = self.server.service.submit(payload)
        except InputError as exc:
            return self.send(400, {"error": str(exc)})
        except (ValueError, UnicodeError):
            return self.send(400, {"error": "Enter a valid ticker and run mode."})
        self.send(202, {"id": job_id})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8501,
                        help="Loopback TCP port; use 0 to choose an available port.")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535.")
    service = RunService()
    with LocalServer(("127.0.0.1", args.port), service) as server:
        address = f"http://127.0.0.1:{server.server_port}"
        print(f"One Desk local GUI: {address}", flush=True)
        try:
            webbrowser.open(address)
        except Exception:
            pass
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
