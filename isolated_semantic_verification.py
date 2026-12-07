"""Prepare offline; execute only an explicitly confirmed, one-request audit.

No publication, continuation, source references, or approval copying. A failed or
interrupted execution consumes the attempt permanently, including before HTTP.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch

from human_correction import inventory, read, sha
from live_run import atomic_create, atomic_bytes

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'runs/desk/VEEV_two_insight_candidate_20261204T181337Z'
TOKEN = 'Semantic target meaning v3'
BUDGET = {'semantic_requests': 1, 'manager': 0, 'specialists': 0,
          'worksheet': 0, 'sec': 0, 'lseg': 0, 'retries': 0}


@contextmanager
def offline():
    def blocked(*args, **kwargs):
        raise RuntimeError('External networking forbidden during preflight.')
    with patch.object(socket.socket, 'connect', blocked), \
            patch.object(socket.socket, 'connect_ex', blocked), \
            patch.object(socket, 'getaddrinfo', blocked):
        yield


def contract():
    # Include all local production Python dependencies, including this guard.
    paths = [p for p in ROOT.glob('*.py') if not p.name.startswith('test_')]
    paths += list((ROOT / 'roles').glob('*.txt'))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(paths)}


def model_contract():
    import research_roles as roles
    return hashlib.sha256(json.dumps([roles.MODEL, roles.ENDPOINT]).encode()).hexdigest()


class PlanningComplete(Exception):
    pass


class PlanningClient:
    def __init__(self):
        self.ids = None
        self.request = None

    def prepare_verifier_batches(self, batches):
        if self.ids is not None or len(batches) != 1 or len(batches[0]) != 20:
            raise ValueError('Exactly one batch of 20 semantic targets is required.')
        self.ids = list(batches[0])
        if len(set(self.ids)) != 20:
            raise ValueError('Repeated semantic target.')

    def call(self, role, task, context, schema):
        if (role != 'Verifier' or self.ids is None or self.request is not None
                or schema['properties']['checks']['required'] != self.ids):
            raise ValueError('Unscheduled model request.')
        self.request = {'task': task, 'context': context, 'expected_output': schema}
        raise PlanningComplete()


def plan(sources, instructions):
    from desk_verifier import Verifier
    client = PlanningClient()
    # Planning stops at the external model boundary, with no invented verdicts.
    with tempfile.TemporaryDirectory(prefix='desk_semantic_preflight_') as temp:
        output = Path(temp)
        try:
            Verifier(client).run(sources, output, instructions=instructions)
        except PlanningComplete:
            pass
        if client.request is None:
            raise ValueError('Preflight did not reach the independent semantic boundary.')
        checks = read(output / 'verifier_code_checks.json')
        if any(c['mark'] != 'correct' for c in checks):
            raise ValueError('Deterministic preflight checks failed.')
        batches = read(output / 'verifier_semantic_batches.json')
        if len(batches['batches']) != 1 or batches['expected_ids'] != client.ids:
            raise ValueError('Unexpected semantic batch plan.')
        return client.request, checks, batches


def validate_source(source):
    from qualitative_review import require_saved_review
    from desk_verifier import load_verifier_sources
    require_saved_review(source)  # Includes human-candidate history validation.
    return load_verifier_sources(source)  # Includes price and financial health provenance.


def prepare(output):
    output = Path(output).resolve()
    if not output.is_relative_to((ROOT / 'diagnostics').resolve()):
        raise ValueError('Attempt must be isolated under diagnostics.')
    if output.exists():
        raise FileExistsError('Attempt directory must be new.')
    with offline():
        before = inventory(SOURCE)
        code = contract()
        sources = validate_source(SOURCE)
        persona = (ROOT / 'roles/verifier.txt').read_text(encoding='utf-8')
        if TOKEN not in persona:
            raise ValueError('Current v3 verifier contract is absent.')
        request, checks, batches = plan(sources, persona)
        if before != inventory(SOURCE) or code != contract():
            raise ValueError('Source or code changed during preflight.')
        output.mkdir(parents=True, exist_ok=False)
        # Any preparation failure leaves an incomplete, non-executable record.
        atomic_create(output / 'sources.json', sources)
        atomic_bytes(output / 'verifier_persona.txt', persona.encode('utf-8'))
        atomic_create(output / 'preflight_request.json', request)
        atomic_create(output / 'preflight_code_checks.json', checks)
        atomic_create(output / 'preflight_batches.json', batches)
        files = inventory(output)
        record = {'source': str(SOURCE), 'source_inventory': before,
                  'code': code, 'model_contract': model_contract(), 'files': files,
                  'budget': BUDGET, 'created_utc': datetime.now(timezone.utc).isoformat(),
                  'purpose': 'Nonpublishing independent semantic audit; not COMPLETED.'}
        atomic_create(output / 'prepared.json', record)
        validate(output)
    return output


def validate(output):
    output = Path(output).resolve()
    if not output.is_relative_to((ROOT / 'diagnostics').resolve()):
        raise ValueError('Attempt must remain isolated under diagnostics.')
    record = read(output / 'prepared.json')
    if (record['source'] != str(SOURCE) or record['budget'] != BUDGET
            or record['code'] != contract() or record['model_contract'] != model_contract()
            or record['source_inventory'] != inventory(SOURCE)):
        raise ValueError('Prepared source, budget, or execution contract changed.')
    if any(sha(output / name) != digest for name, digest in record['files'].items()):
        raise ValueError('Prepared inputs changed.')
    sources = validate_source(SOURCE)
    if sources != read(output / 'sources.json'):
        raise ValueError('Prepared source context differs from validated source.')
    persona = (output / 'verifier_persona.txt').read_text(encoding='utf-8')
    if TOKEN not in persona or persona != (ROOT / 'roles/verifier.txt').read_text(encoding='utf-8'):
        raise ValueError('Prepared persona differs from current v3 contract.')
    return sources, persona


class OneRequestClient(PlanningClient):
    def __init__(self, delegate, expected, output):
        super().__init__()
        self.delegate, self.expected, self.output = delegate, expected, Path(output)

    def prepare_verifier_batches(self, batches):
        super().prepare_verifier_batches(batches)
        self.delegate.prepare_verifier_batches(batches)

    def call(self, role, task, context, schema):
        try:
            super().call(role, task, context, schema)
        except PlanningComplete:
            pass
        if self.request != self.expected:
            raise ValueError('Execution request differs from offline preflight.')
        # Atomic and durable before transport; errors never restore this budget.
        atomic_create(self.output / 'request_consumed.json', {'requests_allowed': 1})
        return self.delegate.call(role, task, context, schema)


def execute(output, *, confirmed=False):
    if not confirmed:
        raise ValueError('Explicit execution confirmation is required.')
    output = Path(output).resolve()
    with offline():
        sources, persona = validate(output)
        if (output / 'execution_started.json').exists() or (output / 'results').exists():
            raise FileExistsError('Attempt already consumed; no retries.')
        # Reconstruct the request offline before loading credentials or transport.
        request, _, _ = plan(sources, persona)
        if request != read(output / 'preflight_request.json'):
            raise ValueError('Current batch differs from the prepared request.')
    from agent_team import NodeClient
    from dotenv import dotenv_values
    import os
    from desk_verifier import Verifier, require_verified_completion
    key = os.environ.get('API_KEY') or dotenv_values(ROOT / '.env').get('API_KEY')
    if not key:
        raise ValueError('API_KEY is not configured; no request sent.')
    atomic_create(output / 'execution_started.json', {'nonpublishing': True})
    results = output / 'results'
    try:
        results.mkdir(exist_ok=False)
        client = OneRequestClient(NodeClient(key, results), request, output)
        Verifier(client).run(sources, results, instructions=persona)
        require_verified_completion(results)
        validate(output)
        atomic_create(output / 'outcome.json', {'status': 'INDEPENDENT_CHECKS_PASSED',
                                              'publication_approved': False})
    except BaseException as exc:
        atomic_create(output / 'outcome.json', {'status': 'NOT_VERIFIED',
                                              'exception_type': type(exc).__name__})
        raise
    finally:
        # Preserve all partial results, including failures. Never edit the source.
        with offline():
            validate(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'check', 'execute'))
    parser.add_argument('--attempt', required=True)
    parser.add_argument('--confirm', action='store_true')
    args = parser.parse_args()
    if args.action == 'prepare':
        print(prepare(args.attempt))
    elif args.action == 'check':
        with offline():
            validate(args.attempt)
        print('Prepared source and contract intact; no model request sent.')
    else:
        execute(args.attempt, confirmed=args.confirm)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Do not expose credentials, raw provider responses, or model content.
        raise SystemExit('Isolated verification stopped: ' + type(error).__name__) from None
