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
        continued_candidate = ((folder/'human_correction_manifest.json').is_file()
                               or (folder/'verification_integration.json').is_file())
        if continued_candidate:
            from one_desk import CONTINUE_ORDER
        expected_order = list(CONTINUE_ORDER) if continued_candidate else list(ORDER)
        if (not isinstance(manifest, dict) or manifest.get("status") != "completed"
                or manifest.get("ticker") != ticker
                or manifest.get("order") != expected_order):
            raise ReportValidationError("The One Desk run is not marked complete for this ticker.")
        if continued_candidate:
            from qualitative_review import require_saved_review
            from desk_verifier import require_verified_completion
            from desk_continuation import validate_verification, validate_saved_worksheet
            require_saved_review(folder)
            require_verified_completion(folder)
            validate_verification(folder, manifest['continuation_verification'])
            validate_saved_worksheet(folder)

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


def validate_review_required_run(path, run_root, ticker):
    from review_required_report import validate_diagnostic
    try:
        return validate_diagnostic(path, run_root, ticker)
    except (OSError, ValueError, KeyError, TypeError):
        raise ReportValidationError('The diagnostic report or its saved evidence could not be validated.') from None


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
        diagnostic_path = None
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
                    elif line.startswith("Review required report: "):
                        diagnostic_path = line.removeprefix("Review required report: ").strip()
                return_code = process.wait()
            if return_code != 0:
                stage = self._error_stage(error_line)
                if stage is None:
                    with self._lock:
                        stage = self._jobs[job_id]["stage"]
                detail = f"One Desk failed during {stage}." if stage else "One Desk could not complete."
                raise RuntimeError(detail + " No verified report is available; sensitive CLI details are not shown here.")
            expected_root = output_root_for(mode, self.root)
            if diagnostic_path and report_path:
                raise ReportValidationError('Conflicting verified and diagnostic outputs.')
            if diagnostic_path:
                validate_review_required_run(diagnostic_path, expected_root, ticker)
                with self._lock:
                    job = self._jobs[job_id]
                    job.update(status='review_required', stage=None, _stage_started=None,
                               report_available=True, elapsed_seconds=round(time.monotonic()-job['_started'], 3))
                    self._private[job_id] = (Path(diagnostic_path).resolve(), expected_root, ticker)
                return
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
            if job is None or job["status"] not in {"completed", "review_required"} or private is None:
                raise ReportValidationError("A validated completed report is not available.")
            status = job['status']
        path, run_root, ticker = private
        if status == 'review_required':
            return validate_review_required_run(path, run_root, ticker)
        return validate_completed_run(path, run_root, ticker)


    def _revised_entries(self):
        """Load only the single, allowlisted, hash-bound VEEV draft."""
        registry = self.root / 'diagnostics/revised_reports_registry.json'
        try:
            data = json.loads(registry.read_text(encoding='utf-8'))
            rows = data['reports']
            if not isinstance(rows, list) or len(rows) != 1:
                raise ValueError
            row = rows[0]
            if (row.get('schema') != 'team9.revised-draft.v1' or row.get('ticker') != 'VEEV'
                    or row.get('status') != 'REVIEW_REQUIRED' or row.get('approval') != 'NOT_ESTABLISHED'
                    or row.get('verification') != 'PENDING'
                    or not str(row.get('title', '')).startswith('VEEV ')
                    or not str(row.get('title', '')).endswith('AI-assisted Revised Report')):
                raise ValueError
            paths = {}
            for field, digest_field, base in (
                ('report', 'report_sha256', self.root / 'diagnostics'),
                ('role_outputs', 'role_outputs_sha256', self.root / 'diagnostics'),
                ('source_run', None, self.root / 'runs/desk'),
            ):
                path = Path(row[field]).resolve(strict=True)
                if not path.is_relative_to(base.resolve()):
                    raise ValueError
                if field == 'source_run':
                    if not path.is_dir() or path.name != 'VEEV_2026-12-06_13-35-17_363875': raise ValueError
                elif not path.is_file() or not re.fullmatch(r'[a-f0-9]{64}', str(row.get(digest_field, ''))) or _sha256(path) != row[digest_field]:
                    raise ValueError
                paths[field] = path
            if paths['report'].name != 'veev_presentation_report.md' or paths['role_outputs'].name != 'veev_corrected_working_outputs.json':
                raise ValueError
            row = dict(row, **{key: str(value) for key, value in paths.items()})
            return [row]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
            raise ReportValidationError('Revised draft registry or content integrity validation failed.') from None

    def revised_report(self, key):
        entries = self._revised_entries()
        entry = entries[0]
        expected = hashlib.sha256(('revised:' + entry['report_sha256']).encode()).hexdigest()[:32]
        if not hmac.compare_digest(key, expected):
            raise ReportValidationError('Saved report not found.')
        historical = self.root / entry['source_run'] / 'review_required_findings.json'
        original_report = self.root / entry['source_run'] / 'review_required_report.md'
        findings = []
        if historical.is_file():
            try:
                record = json.loads(historical.read_text(encoding='utf-8'))
                findings = record if isinstance(record, list) else []
            except (OSError, ValueError, TypeError):
                findings = []
        try:
            roles = json.loads(Path(entry['role_outputs']).read_text(encoding='utf-8'))
            evidence_ids = []
            for role in roles.values():
                for blocks in role.get('sections', {}).values():
                    for block in blocks:
                        evidence_ids.extend(block.get('evidence_ids', []))
                evidence_ids.extend(role.get('insight', {}).get('evidence_ids', []))
                evidence_ids.extend(role.get('thesis_evidence_ids', []))
                evidence_ids.extend(role.get('reason_evidence_ids', []))
            evidence_ids = list(dict.fromkeys(evidence_ids))
            source_map = {}
            for role in roles.values():
                for evidence_id, source in role.get('cited_evidence', {}).items():
                    if isinstance(source, dict): source_map.setdefault(evidence_id, source)
            evidence_sources = [(evidence_id, source_map[evidence_id])
                                for evidence_id in evidence_ids if evidence_id in source_map]
            appendix = ['# Evidence and source appendix', '',
                        'These are the original evidence identifiers selected in the corrected saved role outputs. Historical source records are unchanged.', '']
            seen = set()
            for evidence_id, source in evidence_sources:
                if evidence_id in seen: continue
                seen.add(evidence_id)
                if source.get('kind') == 'limitation':
                    appendix.extend([f'- `{evidence_id}`: {source.get("statement", "Saved evidence limitation.")}', ''])
                else:
                    appendix.extend([f'- `{evidence_id}`: {source.get("source_id", "saved source")}; line {source.get("line", "not applicable")}.', ''])
            appendix.extend(['## Filing provenance', ''])
            sources = roles.get('Research Analyst', {}).get('evidence_sources', {})
            for source_id, source in sources.items():
                if source.get('form'):
                    appendix.append(f'- {source.get("form")} accession `{source.get("accession", "")}`; local file `{source.get("file", "")}`; saved SHA-256 `{source.get("text_sha256", "")}`.')
            technical_appendix = '\n'.join(appendix).rstrip() + '\n'
        except (OSError, ValueError, KeyError, TypeError):
            raise ReportValidationError('Corrected role outputs could not be rendered from the validated saved file.') from None
        return {'status':'REVIEW_REQUIRED','revised_draft':True,'approval':'NOT_ESTABLISHED',
                'verification':'PENDING','independent_verification':'PENDING',
                'historical_review_findings':findings,
                'technical_appendix':technical_appendix,
                'original_report':original_report.read_text(encoding='utf-8') if original_report.is_file() else '',
                'diagnostic_report':Path(entry['report']).read_text(encoding='utf-8')}

    def saved_reports(self, *, include_archived=False):
        """Discover saved reports without starting or resuming a workflow."""
        result = []
        for mode in RUN_ROOTS:
            root = output_root_for(mode, self.root)
            for manifest in list(root.glob('*/desk_manifest.json'))+list(root.glob('*/review_required_manifest.json')):
                try:
                    folder = manifest.parent.resolve()
                    if not folder.is_relative_to(root):
                        continue
                    value = json.loads(manifest.read_text(encoding='utf-8'))
                    if not isinstance(value, dict):
                        continue
                    status = str(value.get('status', '')).lower()
                    if status not in {'completed', 'review_required'} or not SYMBOL.fullmatch(value.get('ticker', '')):
                        continue
                    key = hashlib.sha256(str(folder.relative_to(self.root)).encode()).hexdigest()[:32]
                    result.append({'id':key, 'name':folder.name, 'status':status, 'mode':mode})
                except (OSError, ValueError, TypeError):
                    continue
            if include_archived:
                listed = {item['name'] for item in result if item['mode'] == mode}
                for run_file in root.glob('*/run.json'):
                    try:
                        folder = run_file.parent.resolve()
                        if not folder.is_relative_to(root) or folder.name in listed:
                            continue
                        # Do not turn a lone run identity stub into a library entry.
                        if not any(child.name != 'run.json' for child in folder.iterdir()):
                            continue
                        run = json.loads(run_file.read_text(encoding='utf-8'))
                        ticker = run.get('company', {}).get('ticker', '')
                        if not SYMBOL.fullmatch(ticker):
                            continue
                        key = hashlib.sha256(str(folder.relative_to(self.root)).encode()).hexdigest()[:32]
                        result.append({'id':key, 'name':folder.name, 'status':'archived',
                                       'mode':mode, 'archived':True})
                    except (OSError, ValueError, TypeError):
                        continue
        try:
            revised = self._revised_entries()[0]
            key = hashlib.sha256(('revised:' + revised['report_sha256']).encode()).hexdigest()[:32]
            if not any(item['id'] == key for item in result):
                result.append({'id':key,'name':'VEEV AI-assisted Revised Report',
                    'ticker':'VEEV','status':'review_required','mode':'analysis','revised_draft':True,
                    'label':'AI-assisted Revised Report'})
        except ReportValidationError:
            pass
        # Completed reports lead; review-pending records follow; archived failures
        # are appended only on explicit request.
        rank = {'completed':0, 'review_required':1, 'failed':2}
        by_recency = sorted(result, key=lambda item:item['name'], reverse=True)
        return sorted(by_recency, key=lambda item:rank.get(item['status'],3))

    def saved_source(self, key):
        match = next((item for item in self.saved_reports(include_archived=True) if item['id'] == key), None)
        if match is None:
            revised = self._revised_entries()[0]
            revised_key = hashlib.sha256(('revised:' + revised['report_sha256']).encode()).hexdigest()[:32]
            if hmac.compare_digest(key, revised_key):
                folder = Path(revised['source_run']).resolve()
                return folder, output_root_for('analysis', self.root), 'VEEV', 'revised_draft'
            raise ReportValidationError('Saved report not found.')
        if match.get('revised_draft'):
            revised = self._revised_entries()[0]
            folder = Path(revised['source_run']).resolve()
            return folder, output_root_for('analysis', self.root), 'VEEV', 'revised_draft'
        root = output_root_for(match['mode'], self.root)
        folder = (root/match['name']).resolve()
        if match.get('archived'):
            try:
                run = json.loads((folder/'run.json').read_text(encoding='utf-8'))
                return folder, root, run['company']['ticker'], 'failed'
            except (OSError, ValueError, KeyError, TypeError):
                raise ReportValidationError('Archived run metadata is unavailable.') from None
        filename = 'desk_manifest.json' if match['status'] == 'completed' else 'review_required_manifest.json'
        try:
            manifest = json.loads((folder/filename).read_text(encoding='utf-8'))
            return folder, root, manifest['ticker'], match['status']
        except (OSError, ValueError, KeyError, TypeError):
            raise ReportValidationError('The selected saved report metadata is unavailable.') from None

    def _historical_completed_bundle(self, folder, ticker):
        """Validate the preserved presentation snapshot for the legacy VEEV candidate.

        That candidate's historical completion proof pins adapter code that has
        since changed. Its frozen run and already-published presentation can
        still be served when every original run file and every derivative is
        content-bound and unchanged. This does not rerun or replace its gates.
        """
        if folder.name != 'VEEV_completion_candidate_20261204T202624Z' or ticker != 'VEEV':
            return None
        try:
            manifest_path = folder / 'desk_manifest.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            if (manifest.get('status') != 'completed' or manifest.get('ticker') != 'VEEV'
                    or not isinstance(manifest.get('evidence'), dict)):
                return None
            evidence = manifest['evidence']
            worksheet = manifest.get('worksheet')
            if not isinstance(worksheet, str) or worksheet not in evidence or 'verified_report.md' not in evidence:
                return None
            for relative, expected in evidence.items():
                if (not isinstance(relative, str) or '\\' in relative or ':' in relative
                        or not re.fullmatch(r'[a-f0-9]{64}', str(expected))):
                    return None
                candidate = PurePosixPath(relative)
                if candidate.is_absolute() or '..' in candidate.parts or not candidate.parts:
                    return None
                source = folder.joinpath(*candidate.parts).resolve(strict=True)
                if not source.is_relative_to(folder) or not source.is_file() or _sha256(source) != expected:
                    return None

            from presentation_reports import VERSION, inventory, read, validate
            source_hashes = inventory(folder)
            identity = hashlib.sha256(json.dumps([VERSION, source_hashes], sort_keys=True).encode()).hexdigest()
            output = self.root / 'presentations' / f'{folder.name}_{identity[:12]}'
            derivative = validate(output, folder)
            if derivative.get('identity') != identity or derivative.get('source_hashes') != source_hashes:
                return None
            saved = read(output, 'presentation_data.json').get('saved', {})
            if (saved.get('manifest') != manifest or saved.get('ticker') not in (None, 'VEEV')
                    or not (output / 'executive_report.md').is_file()
                    or not (output / 'verification_report.md').is_file()):
                return None
            return output
        except (OSError, ValueError, KeyError, TypeError, ReportValidationError):
            return None

    def saved_report(self, key):
        try:
            if any(hmac.compare_digest(key, hashlib.sha256(('revised:' + row['report_sha256']).encode()).hexdigest()[:32]) for row in self._revised_entries()):
                return self.revised_report(key)
        except ReportValidationError:
            # Existing official saved reports remain loadable if a separate draft
            # registry is damaged; draft lookup below still fails closed.
            if not any(item['id'] == key for item in self.saved_reports(include_archived=True)):
                raise
        match = next((item for item in self.saved_reports(include_archived=True) if item['id'] == key), None)
        if match and match.get('archived'):
            folder, _, ticker, _ = self.saved_source(key)
            diagnostics = {'Ticker':ticker, 'Run folder':folder.name}
            for filename in ('fresh_execution_error.json','execution_error.json','run_error.json'):
                path = folder/filename
                if not path.is_file():
                    continue
                try:
                    record = json.loads(path.read_text(encoding='utf-8'))
                    for source, label in (('stage','Stage'),('phase','Phase'),('error_type','Error type'),
                                          ('exception_class','Exception'),('category','Category'),('function','Function')):
                        value = record.get(source)
                        if isinstance(value, str) and value and len(value) <= 240:
                            diagnostics[label] = value
                    break
                except (OSError, ValueError, TypeError):
                    pass
            return {'status':'ARCHIVED','archived':True,'diagnostic_report':None,'diagnostics':diagnostics}
        folder, root, ticker, status = self.saved_source(key)
        if status == 'review_required':
            return validate_review_required_run(folder/'review_required_report.md', root, ticker)
        try:
            return validate_completed_run(folder/'desk_report.md', root, ticker)
        except ReportValidationError:
            # Keep this compatibility path limited to the one preserved legacy
            # candidate; all of its frozen inputs and saved presentation are
            # rehashed above before the historical report can be opened.
            if self._historical_completed_bundle(folder, ticker) is None:
                raise
            return {'status':'COMPLETED','historical_snapshot':True,
                    'verified_report':(folder/'verified_report.md').read_text(encoding='utf-8'),
                    'desk_report':(folder/'desk_report.md').read_text(encoding='utf-8')}

    def correction_workspace(self, key):
        folder, root, _, status = self.saved_source(key)
        if status != 'review_required':
            raise ReportValidationError('Manual correction is available only for a validated REVIEW_REQUIRED run.')
        try:
            import human_correction_v3
            return human_correction_v3.correction_workspace(folder)
        except (OSError, ValueError, KeyError, TypeError):
            raise ReportValidationError('Saved correction fields or evidence scope could not be validated.') from None

    def prepare_human_candidate(self, key, payload):
        folder, root, _, status = self.saved_source(key)
        if status != 'review_required':
            raise ReportValidationError('Manual correction is available only for a validated REVIEW_REQUIRED run.')
        try:
            import human_correction_v3
            candidate = human_correction_v3.prepare_candidate(folder, payload.get('edits'),
                payload.get('reviewer'), payload.get('reason'), output_root=root,
                authorization_acknowledged=payload.get('authorization_acknowledged') is True)
            budget = human_correction_v3.estimate_revalidation_budget(candidate)
            return {'status':'REVIEW_REQUIRED','approval':'NOT_ESTABLISHED','candidate':str(candidate),
                    'history':'original_attempt','revalidation_budget':budget,
                    'next_step':('No API was called. After separate authorization, run: '
                        'python -B -u human_correction.py review --candidate "'+str(candidate)+'". '
                        'Only after that gate passes, run: python -B -u one_desk.py --continue "'+str(candidate)+'".')}
        except (OSError, ValueError, KeyError, TypeError):
            raise ReportValidationError('Human correction was not prepared; the source run remains unchanged.') from None

    def presentation(self, key, *, saved=False, artifact=None):
        """Serve only hash-bound derivatives; drafts cannot enter this path."""
        from presentation_reports import generate, validate, read, ARTIFACTS
        try:
            if saved:
                folder, _, ticker, status = self.saved_source(key)
            else:
                with self._lock:
                    job, private = self._jobs.get(key), self._private.get(key)
                    if not job or not private:
                        raise ReportValidationError('Completed presentation not available.')
                    status = job['status']
                    folder = Path(private[0]).resolve().parent
            if saved and status == 'revised_draft':
                entry = self._revised_entries()[0]
                if artifact is not None:
                    if artifact != 'veev_revised_report.md':
                        raise ReportValidationError('Verified-only downloads are unavailable for a revised draft.')
                    return Path(entry['report']).read_bytes(), 'text/markdown; charset=utf-8'
                return {'status':'REVIEW_REQUIRED','revised_draft':True,'downloads':['veev_revised_report.md']}
            if saved and status == 'completed':
                historical = self._historical_completed_bundle(folder, ticker)
                if historical is not None:
                    if artifact is not None:
                        from presentation_reports import ARTIFACTS
                        if artifact not in ARTIFACTS:
                            raise ReportValidationError('Unknown presentation download.')
                        mime = ('application/pdf' if artifact.endswith('.pdf') else
                                'application/json; charset=utf-8' if artifact.endswith('.json') else
                                'text/markdown; charset=utf-8')
                        return (historical/artifact).read_bytes(), mime
                    from presentation_reports import ARTIFACTS, read
                    saved_data = read(historical, 'presentation_data.json')['saved']
                    from dashboard_views import dashboard_data
                    return {'status':'COMPLETED','dashboard':dashboard_data(saved_data),
                            'executive_report':(historical/'executive_report.md').read_text(encoding='utf-8'),
                            'verification_report':(historical/'verification_report.md').read_text(encoding='utf-8'),
                            'downloads':sorted(ARTIFACTS)}
            if status != 'completed':
                raise ReportValidationError('Diagnostic drafts have no verified presentation or PDF downloads.')
            output = generate(folder, self.root/'presentations')
            validate(output, folder)
            if artifact is not None:
                if artifact not in ARTIFACTS:
                    raise ReportValidationError('Unknown presentation download.')
                mime = ('application/pdf' if artifact.endswith('.pdf') else 'application/json; charset=utf-8'
                        if artifact.endswith('.json') else 'text/markdown; charset=utf-8')
                return (output/artifact).read_bytes(), mime
            from dashboard_views import dashboard_data
            return {'status':'COMPLETED', 'dashboard':dashboard_data(read(output, 'presentation_data.json')['saved']),
                    'executive_report':(output/'executive_report.md').read_text(encoding='utf-8'),
                    'verification_report':(output/'verification_report.md').read_text(encoding='utf-8'),
                    'downloads':sorted(ARTIFACTS)}
        except ReportValidationError:
            raise
        except (OSError, ValueError, KeyError, TypeError):
            raise ReportValidationError('Presentation unavailable: completed evidence, export font or derivative integrity could not be validated. Original reports remain available.') from None

    def dashboard(self, key, *, saved=False):
        """Validate first; diagnostic facts never become verified agent advice."""
        try:
            if saved:
                self.saved_report(key)
                folder,_,_,status=self.saved_source(key)
            else:
                self.report(key)
                with self._lock:
                    status=self._jobs[key]['status']
                    folder=Path(self._private[key][0]).resolve().parent
            if status=='completed':
                return self.presentation(key,saved=saved)['dashboard']
            if status=='revised_draft':
                from dashboard_views import diagnostic_dashboard
                view = diagnostic_dashboard(folder)
                entry = self._revised_entries()[0]
                report = Path(entry['report']).read_text(encoding='utf-8')
                section_order = ['Overview','Market Positioning and Growth Outlook','Valuation Insights',
                    'Future Developments and Strategic Recommendations','Investment Recommendation']
                sections = [name for name in section_order
                            if re.search(r'^## ' + re.escape(name) + r'$', report, re.MULTILINE)]
                if len(sections) != 5:
                    raise ReportValidationError('Revised report is missing one or more required analytical sections.')
                # The source run's Manager record belongs to its earlier text.
                # Keep the financial view, but represent every revised section
                # as awaiting fresh review and suppress the stale 5/5 summary.
                roles = json.loads(Path(entry['role_outputs']).read_text(encoding='utf-8'))
                advisor = roles.get('Investment Advisor', {})
                view.update(status='REVIEW_REQUIRED', revised_draft=True,
                    recommendation=advisor.get('recommendation'), thesis=advisor.get('thesis'),
                    qualitative_sections=[{'section':name,'disposition':'REVIEW_REQUIRED','passed':False}
                                          for name in sections],
                    verification_details=[{'label':'Revised text independent verification',
                        'value':'PENDING','detail':'The revised draft has not received fresh independent verification.'}],
                    analysis_notices=[],review_notes=[],
                    evidence_scope='Original saved SEC/LSEG financial dashboard reused for context. The revised qualitative text remains unapproved and independently unverified.')
                return view
            from dashboard_views import diagnostic_dashboard
            return diagnostic_dashboard(folder)
        except ReportValidationError:
            raise
        except (OSError,ValueError,KeyError,TypeError):
            raise ReportValidationError('The saved deterministic dashboard evidence could not be validated.') from None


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

    def send(self, status, body, content_type="application/json; charset=utf-8", filename=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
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
        parsed = urlsplit(self.path)
        path = parsed.path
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
        if path == '/api/saved-reports':
            include_archived = parsed.query == 'include_archived=true'
            return self.send(200, {'reports':self.server.service.saved_reports(include_archived=include_archived)})
        match = re.fullmatch(r'/api/saved-reports/([a-f0-9]{32})/correction', path)
        if match:
            try:
                return self.send(200,self.server.service.correction_workspace(match.group(1)))
            except ReportValidationError as exc:
                return self.send(409,{'error':str(exc)})
        match = re.fullmatch(r'/api/(runs|saved-reports)/([a-f0-9]{32})/dashboard', path)
        if match:
            try:
                return self.send(200,self.server.service.dashboard(match.group(2),saved=match.group(1)=='saved-reports'))
            except ReportValidationError as exc:
                return self.send(409,{'error':str(exc)})
        match = re.fullmatch(r'/api/(runs|saved-reports)/([a-f0-9]{32})/(presentation|downloads/([a-z_]+\.(?:md|pdf|json)))', path)
        if match:
            try:
                group, key, _, artifact = match.groups()
                if artifact:
                    body, mime = self.server.service.presentation(key, saved=group == 'saved-reports', artifact=artifact)
                    return self.send(200, body, mime, filename=artifact)
                return self.send(200, self.server.service.presentation(key, saved=group == 'saved-reports'))
            except ReportValidationError as exc:
                return self.send(409, {'error':str(exc)})
        match = re.fullmatch(r'/api/saved-reports/([a-f0-9]{32})/report', path)
        if match:
            try:
                return self.send(200, self.server.service.saved_report(match.group(1)))
            except ReportValidationError as exc:
                return self.send(409, {'error':str(exc)})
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
        correction = re.fullmatch(r'/api/saved-reports/([a-f0-9]{32})/correction-candidate',urlsplit(self.path).path)
        if self.path != "/api/runs" and not correction:
            return self.send(404, {"error": "Not found."})
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            return self.send(415, {"error": "Send the run form as JSON."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            maximum = 100_000 if correction else 2048
            if not 0 < length <= maximum:
                raise InputError("The run form is empty or too large.")
            payload = json.loads(self.rfile.read(length))
            if correction:
                if not isinstance(payload,dict) or set(payload)!={'reviewer','reason','edits'}:
                    raise InputError('Provide the reviewer, reason and exact field edits.')
                return self.send(201,self.server.service.prepare_human_candidate(correction.group(1),payload))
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
