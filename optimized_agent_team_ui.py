"""Same local GUI, with bounded, content-bound validation reuse.

Start: python -B -u optimized_agent_team_ui.py
The original GUI and validators stay byte-identical to frozen completion proofs.
Only successful read-only validations are cached; every request rehashes their
dependencies, including directory selections, absence checks and code files.
"""
from collections import OrderedDict
from contextvars import ContextVar
import copy
from functools import wraps
import hashlib
import json
from pathlib import Path
import pickle
import threading

import agent_team_ui as ui

ACTIVE = ContextVar('saved_gui_validation', default=None)
INSTALLED = False
INSTALL_LOCK = threading.RLock()
OPEN = Path.open
GLOB = Path.glob
PREDICATES = {name:getattr(Path,name) for name in ('exists','is_file','is_dir','is_symlink')}


def file_state(path):
    """Always read bytes; mtime and size alone never establish integrity."""
    path = Path(path)
    with OPEN(path, 'rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return str(path.resolve()), digest


class Proof:
    def __init__(self):
        self.files, self.globs, self.predicates = {}, {}, {}
        self.valid = True

    def add(self, kind, key, value):
        mapping = getattr(self, kind)
        if key in mapping and mapping[key] != value:
            self.valid = False
        mapping[key] = value

    def merge(self, other):
        self.valid &= other.valid
        for kind in ('files','globs','predicates'):
            for key,value in getattr(other,kind).items():
                self.add(kind,key,value)

    def current(self):
        if not self.valid:
            return False
        try:
            return (all(file_state(path)==state for path,state in self.files.items())
                    and all(tuple(str(p) for p in GLOB(Path(path),pattern,**dict(options)))==items
                            for (path,pattern,options),items in self.globs.items())
                    and all(PREDICATES[name](Path(path))==value
                            for (name,path),value in self.predicates.items()))
        except (OSError,ValueError):
            return False


def absolute(path):
    # Keep lexical identity as well as the resolved target in file_state.
    return str(Path(path).absolute())


def tracked_open(path, mode='r', *args, **kwargs):
    context = ACTIVE.get()
    if context is not None:
        if any(char in mode for char in 'wax+'):
            # Cache scope is strictly read-only. Normal generation still works,
            # but this request cannot publish cached validation proofs.
            context.valid = False
        else:
            key = absolute(path)
            context.add('files', key, file_state(path))
    return OPEN(path,mode,*args,**kwargs)


def tracked_glob(path, pattern, **kwargs):
    context = ACTIVE.get()
    if context is None:
        return GLOB(path,pattern,**kwargs)
    items = tuple(GLOB(path,pattern,**kwargs))
    context.add('globs',(absolute(path),pattern,tuple(sorted(kwargs.items()))),tuple(map(str,items)))
    return iter(items)


def predicate(name):
    def wrapped(path):
        result = PREDICATES[name](path)
        context = ACTIVE.get()
        if context is not None:
            context.add('predicates',(name,absolute(path)),result)
        return result
    return wrapped


class ValidationCache:
    def __init__(self, max_entries=16, max_bytes=16*1024*1024):
        self.entries = OrderedDict()
        self.lock = threading.RLock()
        self.max_entries, self.max_bytes = max_entries, max_bytes
        self.hits = self.misses = 0

    def call(self, function, *args, **kwargs):
        import presentation_reports as reports
        key = (function, reports.VERSION, pickle.dumps((args,kwargs)))
        parent = ACTIVE.get()
        with self.lock:
            entry = self.entries.get(key)
            token = ACTIVE.set(None)  # Checking a proof must not mutate it.
            try:
                fresh = entry is not None and entry[1].current()
            finally:
                ACTIVE.reset(token)
            if fresh:
                self.hits += 1
                self.entries.move_to_end(key)
                if parent is not None:
                    parent.merge(entry[1])
                return copy.deepcopy(entry[0])
            self.entries.pop(key,None)
            self.misses += 1
            proof = Proof()
            token = ACTIVE.set(proof)
            try:
                # Includes the exporter, renderers, this cache, and all current
                # Python/persona dependencies, not only the saved manifest.
                root = Path(__file__).resolve().parent
                for path in [*root.glob('*.py'),*root.glob('roles/*.txt')]:
                    proof.add('files',absolute(path),file_state(path))
                value = function(*args,**kwargs)
            finally:
                ACTIVE.reset(token)
            token = ACTIVE.set(None)
            try:
                unchanged = proof.current()
            finally:
                ACTIVE.reset(token)
            if not unchanged:
                raise ui.ReportValidationError('Saved dependencies changed during validation. Reload the saved report.')
            if parent is not None:
                parent.merge(proof)
            size = len(pickle.dumps((value,proof)))
            if size <= self.max_bytes:
                self.entries[key] = (copy.deepcopy(value),proof,size)
                while (len(self.entries)>self.max_entries
                       or sum(item[2] for item in self.entries.values())>self.max_bytes):
                    self.entries.popitem(last=False)
            return value


CACHE = ContextVar('saved_gui_cache', default=None)


def install():
    global INSTALLED
    with INSTALL_LOCK:
        if INSTALLED:
            return
        import desk_continuation, qualitative_review, verification_integration, presentation_reports
        import human_correction, desk_verifier
        import fresh_date_verification
        fresh_date_verification.install()
        import fresh_table_context
        fresh_table_context.install()
        import fresh_numeric_context
        fresh_numeric_context.install()
        import fresh_event_years
        fresh_event_years.install()
        import course_evidence
        course_evidence.install_verifier()
        import gui_status_views
        gui_status_views.install()
        _orig_validate_completed = ui.validate_completed_run
        @wraps(_orig_validate_completed)
        def _validate_completed(report_path, run_root, ticker):
            result = _orig_validate_completed(report_path, run_root, ticker)
            folder = Path(report_path).resolve().parent
            if (folder/'human_candidate_manifest.json').is_file():
                import human_correction
                human_correction.validate_candidate(folder, require_review=True)
            return result
        ui.validate_completed_run = _validate_completed
        Path.open = tracked_open
        Path.glob = tracked_glob
        for name in PREDICATES:
            setattr(Path,name,predicate(name))
        for module,name in [(ui,'validate_completed_run'),
                            (qualitative_review,'require_saved_review'),
                            (verification_integration,'validate_review'),
                            (human_correction,'source_state'),
                            (desk_verifier,'load_verifier_sources'),
                            (desk_continuation,'validate_verification'),
                            (desk_continuation,'validate_saved_worksheet'),
                            (presentation_reports,'collect')]:
            original = getattr(module,name)
            @wraps(original)
            def cached(*args,__function=original,**kwargs):
                cache = CACHE.get()
                return (__function(*args,**kwargs) if cache is None
                        else cache.call(__function,*args,**kwargs))
            setattr(module,name,cached)
        INSTALLED = True


class RunService(ui.RunService):
    def __init__(self, *args, **kwargs):
        super().__init__(*args,**kwargs)
        self.validation_cache = ValidationCache()
        install()

    def _human_provenance(self, folder):
        manifest_path = folder/'human_correction_manifest.json'
        if manifest_path.is_file():
            try:
                data = json.loads(manifest_path.read_text(encoding='utf-8'))
                return {
                    'schema': data.get('schema'),
                    'reviewer': data.get('reviewer'),
                    'reason': data.get('reason'),
                    'authorized_at': data.get('authorized_at'),
                    'source_run': Path(str(data.get('source_run', ''))).name or data.get('source_run'),
                    'edits': data.get('edits', []),
                    'validation_results': data.get('validation_results'),
                }
            except (OSError, ValueError, TypeError):
                return {'schema': 'human_correction_manifest'}
        for auth_path in (folder/'human_authorization.json', folder/'integration_source_history'/'human_authorization.json'):
            if not auth_path.is_file():
                continue
            try:
                data = json.loads(auth_path.read_text(encoding='utf-8'))
                return {
                    'schema': data.get('schema'),
                    'reviewer': data.get('reviewer'),
                    'reason': data.get('reason'),
                    'authorized_at': data.get('authorized_at'),
                    'source_run': Path(str(data.get('original_run') or data.get('predecessor_run') or '')).name,
                    'edits': data.get('edits', []),
                }
            except (OSError, ValueError, TypeError):
                return {'schema': 'human_authorization'}
        if (folder/'verification_integration.json').is_file():
            return {'schema': 'verification_integration'}
        return None

    def saved_reports(self, *, include_archived=False):
        items = super().saved_reports(include_archived=False)
        listed_by_mode = {}
        for item in items:
            listed_by_mode.setdefault(item['mode'], set()).add(item['name'])
            if item['status'] == 'completed':
                folder = ui.output_root_for(item['mode'], self.root)/item['name']
                item['human_reviewed'] = (
                    (folder/'human_correction_manifest.json').is_file()
                    or (folder/'human_authorization.json').is_file()
                    or (folder/'verification_integration.json').is_file()
                )
        if include_archived:
            for mode in ui.RUN_ROOTS:
                root = ui.output_root_for(mode, self.root)
                listed = listed_by_mode.get(mode, set())
                for run_file in root.glob('*/run.json'):
                    try:
                        folder = run_file.parent.resolve()
                        if not folder.is_relative_to(root) or folder.name in listed:
                            continue
                        # A lone run.json is an incomplete placeholder, not a useful archive entry.
                        if not any(child.name != 'run.json' for child in folder.iterdir()):
                            continue
                        run = json.loads(run_file.read_text(encoding='utf-8'))
                        ticker = run.get('company', {}).get('ticker', '')
                        if not ui.SYMBOL.fullmatch(ticker):
                            continue
                        key = hashlib.sha256(str(folder.relative_to(self.root)).encode()).hexdigest()[:32]
                        items.append({'id':key, 'name':folder.name, 'status':'archived', 'mode':mode, 'archived':True})
                    except (OSError, ValueError, TypeError):
                        continue
        rank = {'completed':0, 'review_required':1, 'failed':2}
        return sorted(items, key=lambda item: (rank.get(item['status'], 3), item['name']))

    def saved_source(self, key):
        match = next((item for item in self.saved_reports(include_archived=True) if item['id'] == key), None)
        if match is None:
            raise ui.ReportValidationError('Saved report not found.')
        root = ui.output_root_for(match['mode'], self.root)
        folder = (root/match['name']).resolve()
        if match.get('archived'):
            try:
                run = json.loads((folder/'run.json').read_text(encoding='utf-8'))
                return folder, root, run['company']['ticker'], 'failed'
            except (OSError, ValueError, KeyError, TypeError):
                raise ui.ReportValidationError('Archived run metadata is unavailable.') from None
        return super().saved_source(key)

    def saved_report(self, key):
        match = next((item for item in self.saved_reports(include_archived=True) if item['id'] == key), None)
        if match and match.get('archived'):
            folder, _, ticker, _ = self.saved_source(key)
            diagnostics = {'Ticker':ticker, 'Run folder':folder.name}
            for filename in ('fresh_execution_error.json','execution_error.json','run_error.json','fresh_execution_timeout.json'):
                path = folder/filename
                if not path.is_file():
                    continue
                try:
                    record = json.loads(path.read_text(encoding='utf-8'))
                    for source, label in (('stage','Stage'),('phase','Phase'),('error_type','Error type'),
                                          ('exception_class','Exception'),('category','Category'),('function','Function'),('error','Outcome')):
                        value = record.get(source)
                        if isinstance(value, str) and value and len(value) <= 240:
                            diagnostics[label] = value
                    break
                except (OSError, ValueError, TypeError):
                    pass
            sem_path = folder/'verifier_semantic_results.json'
            if sem_path.is_file():
                try:
                    checks = json.loads(sem_path.read_text(encoding='utf-8')).get('checks', {})
                    unsup = sum(1 for c in checks.values() if c.get('supported') is not True)
                    diagnostics['Independent semantic verification'] = f'{len(checks)-unsup}/{len(checks)} supported'
                except (OSError, ValueError, TypeError):
                    pass
            return {'status':'ARCHIVED','archived':True,'diagnostic_report':None,'diagnostics':diagnostics}
        return super().saved_report(key)

    def presentation(self, key, *, saved=False, artifact=None):
        result = super().presentation(key, saved=saved, artifact=artifact)
        if artifact is not None or not isinstance(result, dict):
            return result
        if saved:
            folder, _, _, _ = self.saved_source(key)
        else:
            with self._lock:
                private = self._private.get(key)
            folder = Path(private[0]).resolve().parent if private else None
        provenance = self._human_provenance(folder) if folder else None
        result['human_reviewed'] = bool(provenance)
        result['human_provenance'] = provenance
        if isinstance(result.get('dashboard'), dict):
            result['dashboard']['human_reviewed'] = bool(provenance)
            if provenance:
                result['dashboard']['human_provenance'] = provenance
        return result

    def _consume_line(self, job_id, line):
        super()._consume_line(job_id, line)
        if line.startswith('Desk folder: '):
            folder = Path(line.removeprefix('Desk folder: ').strip()).resolve()
            if folder.is_relative_to((self.root/'runs/desk').resolve()):
                with self._lock:
                    self._jobs[job_id]['_execution_folder'] = str(folder)
        # Only code-owned terminal gate errors establish this category. Unknown
        # errors keep the conservative technical-failure presentation.
        if line.startswith('Error:') and 'Independent verification has unresolved numerical or semantic findings' in line:
            with self._lock:
                self._jobs[job_id]['approval_blocked'] = True

    def snapshot(self, job_id=None):
        value = super().snapshot(job_id)
        if value:
            status = value['status']
            value['execution_status'] = ('completed' if status in {'completed', 'review_required'} or value.get('approval_blocked') else status)
            value['approval_status'] = ('verified' if status == 'completed' else
                'unapproved' if status == 'review_required' or value.get('approval_blocked') else 'not_established')
            if value.get('approval_blocked'):
                with self._lock:
                    source = self._jobs[value['id']].get('_execution_folder')
                if source:
                    value['verification_findings'] = saved_gate_findings(Path(source))
        return value

    def _execute(self, job_id, command):
        # Only fresh Standard subprocesses use the new Research context adapter.
        # Saved report validation retains its exact historical code contract.
        with self._lock:
            standard = self._jobs[job_id]['mode'] == 'analysis'
        if standard:
            command = list(command)
            command[3] = str(self.root / 'course_standard_run.py')
        return super()._execute(job_id, command)


def saved_gate_findings(folder):
    """Read-only diagnostic projection; never an approval or report endpoint."""
    try:
        read = lambda name: json.loads((folder/name).read_text(encoding='utf-8'))
        decisions = read('verifier_semantic_results.json')['checks']
        checks = {row['id']: row for row in read('verifier_code_checks.json')}
        outputs = read('role_outputs.json')
        findings = []
        for key, decision in decisions.items():
            if decision.get('supported') is True:
                continue
            row = checks.get(key, {})
            finding = {'section':'Independent verification', 'field':key, 'blocking':True,
                'responsible_role':'Unknown', 'explanation':str(decision.get('reason','Unresolved independent check'))[:2000]}
            for role, output in outputs.items():
                insight = output.get('insight')
                if isinstance(insight,dict) and insight.get('text') and insight['text'] in row.get('quoted_input',''):
                    finding.update(section=insight['part'],responsible_role=role,field='insight.text ('+key+')')
            findings.append(finding)
        return findings
    except (OSError, ValueError, KeyError, TypeError):
        return [{'section':'Independent verification','field':'Unknown','blocking':True,
                 'explanation':'Verification remains unresolved; saved finding details are unavailable.'}]


def request(method):
    @wraps(method)
    def wrapped(self,*args,**kwargs):
        token = CACHE.set(self.validation_cache)
        try:
            return method(self,*args,**kwargs)
        finally:
            CACHE.reset(token)
    return wrapped


for _name in ('report','saved_report','presentation','dashboard'):
    setattr(RunService,_name,request(getattr(ui.RunService,_name)))


if __name__ == '__main__':
    ui.RunService = RunService
    ui.main()
