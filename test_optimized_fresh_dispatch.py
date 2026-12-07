"""Real optimized GUI dispatch, supervisor and worker with fictional transports.

sitecustomize installs only external boundaries/configuration and a network
firewall in both child processes. No production stage returns a canned success.
All issuer files, cache and generated reports are in temporary directories.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

import optimized_agent_team_ui as fast
import agent_team_ui as ui
import test_one_desk_end_to_end as fixtures

ROOT = Path(__file__).parent

BOOTSTRAP = r'''
import atexit, json, os, socket, sys
from pathlib import Path
from unittest.mock import patch

# Windows asyncio uses a loopback socket pair. External sockets/DNS stay blocked.
_connect, _connect_ex, _resolve = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
def guard(fn):
    def call(sock, address, *a, **kw):
        if not isinstance(address, tuple) or address[0] not in ('127.0.0.1', '::1', 'localhost'):
            raise OSError('External networking blocked by fictional GUI harness')
        return fn(sock, address, *a, **kw)
    return call
def resolve(host, *a, **kw):
    if host not in ('127.0.0.1', '::1', 'localhost', None):
        raise OSError('External DNS blocked by fictional GUI harness')
    return _resolve(host, *a, **kw)
socket.socket.connect = guard(_connect)
socket.socket.connect_ex = guard(_connect_ex)
socket.getaddrinfo = resolve

try:
    import requests
    import lseg.data as ld
    from lseg.data.content.search import lookup
    import one_desk, closes_reader, lseg_closes_reader
    from test_course_workflow import CorrectionServices
    root = Path(os.environ['TEAM9_FICTIONAL_ROOT'])
    services = CorrectionServices(root, os.environ['TEAM9_FICTIONAL_MODE'])
    config = json.loads((root/'fictional_config.json').read_text())
    one_desk.ROOT = root
    patches = [patch.object(closes_reader, 'dotenv_values', return_value=config),
        patch.object(lseg_closes_reader, 'dotenv_values', return_value=config),
        patch.object(ld, 'open_session', side_effect=services.open_session),
        patch.object(ld, 'close_session'),
        patch.object(lookup, 'Definition', side_effect=services.lookup),
        patch.object(ld, 'get_data', side_effect=services.lseg_data),
        patch.object(requests.Session, 'get', autospec=True, side_effect=services.get),
        patch.object(requests, 'post', side_effect=services.model)]
    for item in patches:
        item.start()
    def save():
        (root/('transport_'+str(os.getpid())+'.json')).write_text(json.dumps({
            'argv': sys.argv, 'model_requests': len(services.model_calls),
            'sec_requests': len(services.http_calls), 'lseg_calls': len(services.lseg_calls)}))
    atexit.register(save)
except BaseException as exc:
    print('Fictional boundary installation failed: '+type(exc).__name__, file=sys.stderr)
    os._exit(97)  # A failed fixture must never fall back to actual credentials.
'''


class OptimizedFreshDispatchTests(unittest.TestCase):
    def scenario(self, mode):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'roles').mkdir()
            for name in ('spinoff_worksheet.txt', 'spinoff_factors.txt', 'course_standard_run.py'):
                shutil.copyfile(ROOT/name, root/name)
            for name in ('investment_advisor.txt', 'verifier.txt'):
                shutil.copyfile(ROOT/'roles'/name, root/'roles'/name)
            book = Workbook()
            sheet = book.active
            sheet.append(['Instrument', 'Date', 'Price Close', 'Volume', 'Currency'])
            sheet.append(['FICT.O', '2026-05-05', 12.5, 100000, 'USD'])
            sheet.append(['FICT.O', '2026-05-06', 13, 110000, 'USD'])
            book.save(root/'fictional_closes.xlsx')
            config = {'API_KEY': 'fictional-offline-key', 'LSEG_APP_KEY': 'fictional-desktop-key',
                      'SEC_USER_AGENT': 'Fictional offline test test@example.invalid',
                      'CLOSES_FILE': str(root/'fictional_closes.xlsx')}
            (root/'fictional_config.json').write_text(json.dumps(config))
            (root/'.env').write_text('\n'.join(k+'='+v for k, v in config.items()))
            bootstrap = root/'boundary_bootstrap'
            bootstrap.mkdir()
            (bootstrap/'sitecustomize.py').write_text(BOOTSTRAP)
            dispatched = []
            def launch(command, **kwargs):
                # Retain the exact production argv, actual Popen and supervisor.
                self.assertEqual(Path(command[3]).name, 'course_standard_run.py')
                self.assertEqual(command[4], 'FICT')
                dispatched.append(list(command))
                kwargs['env'] = dict(kwargs['env'],
                    PYTHONPATH=os.pathsep.join([str(bootstrap), str(ROOT)]),
                    PYTHONDONTWRITEBYTECODE='1', TEAM9_FICTIONAL_ROOT=str(root),
                    TEAM9_FICTIONAL_MODE=mode)
                return subprocess.Popen(command, **kwargs)
            service = fast.RunService(root=root, popen=launch)
            job = service.submit({'ticker': 'FICT', 'mode': 'analysis'})
            deadline = time.monotonic()+180
            while service.snapshot(job)['status'] == 'running' and time.monotonic() < deadline:
                time.sleep(.05)
            status = service.snapshot(job)
            self.assertNotEqual(status['status'], 'running', 'Fictional GUI worker did not finish')
            self.assertEqual(len(dispatched), 1)
            folders = list((root/'runs/desk').glob('FICT_*'))
            self.assertEqual(len(folders), 1, status)
            folder = folders[0]
            read = lambda name: json.loads((folder/name).read_text(encoding='utf-8'))
            transports = [json.loads(p.read_text()) for p in root.glob('transport_*.json')]
            self.assertEqual(len(transports), 2, 'Expected actual supervisor and worker processes')
            self.assertEqual(sum(bool(t['model_requests']) for t in transports), 1)
            budget = read('fresh_request_budget.json')
            self.assertLessEqual(budget['requests_sent'], 11)
            self.assertFalse(budget['automatic_retries'])
            self.assertEqual(budget['requests_sent'], sum(t['model_requests'] for t in transports))
            if mode == 'valid':
                self.assertEqual(status['status'], 'completed', status)
                self.assertTrue(all(s['status'] == 'complete' for s in status['stages']))
                self.assertTrue(service.report(job)['desk_report'])
                manifest = read('desk_manifest.json')
                for name, digest in manifest['evidence'].items():
                    self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(), digest)
                coordinator = read('fresh_coordinator.json')
                self.assertEqual(coordinator['version'], 'team9.course-workflow.v2')
                self.assertEqual((coordinator['max_model_requests'], coordinator['deadline_seconds']), (11, 900))
                self.assertTrue(all(c['passed'] for c in read('review_final.json')['checks'].values()))
                self.assertTrue(all(c['supported'] for c in read('verifier_semantic_results.json')['checks'].values()))
                self.assertTrue(all(c['mark'] == 'correct' for c in read('verification_marks.json')))
                self.assertIn('review_consistency.json', manifest['evidence'])
                self.assertFalse(read('review_consistency.json')['approval_override'])
                self.assertIn('course-source-context-v2', (folder/'compiled_report.md').read_text(encoding='utf-8'))
                self.assertTrue((folder/manifest['worksheet']).is_file())
                self.assertEqual((folder/'desk_report.md').read_bytes(), fixtures.one_desk.compose(folder, manifest))
                research = read('research_analyst_1_input.json')['context']['generation_guide']
                self.assertIn('guidance_evidence_pairs', research)
                financial = read('financial_analyst_1_input.json')['context']['generation_guide']
                self.assertIn('financial_insight_discipline', financial)
                advisor = read('investment_advisor_1_input.json')['context']['generation_guide']
                self.assertIn('management_attribution', advisor)
                for role in ('research_analyst', 'financial_analyst', 'investment_advisor'):
                    self.assertTrue((folder/(role+'_initial_validation.json')).is_file())
                    guide = read(role+'_1_input.json')['context']['generation_guide']
                    pack = guide['evidence_pack']
                    self.assertFalse(pack['semantic_approval'])
                    self.assertLessEqual(len(json.dumps(pack, ensure_ascii=True)), 14000)
                    self.assertTrue((folder/(role+'_evidence_pack_'+pack['pack_sha256'][:16]+'.json')).is_file())
                    self.assertIn('Before writing a block', guide['evidence_first'])
                    self.assertIn('records FIRST for each factual claim', guide['evidence_first'])
            else:
                self.assertNotEqual(status['status'], 'completed')
                self.assertFalse((folder/'desk_manifest.json').exists())
                if mode == 'qualitative':
                    self.assertEqual(status['status'], 'review_required')
                    self.assertTrue(service.report(job)['diagnostic_report'])
                else:
                    self.assertEqual(status['status'], 'failed')
                    self.assertNotIn('Fictional transport secret', status.get('error', ''))
                if mode == 'semantic':
                    self.assertTrue(any(not c['supported'] for c in read('verifier_semantic_results.json')['checks'].values()))
                    self.assertTrue(status['approval_blocked'])
            print('GUI DISPATCH '+mode+': '+status['status']+', fixture model requests='+str(budget['requests_sent']))

    def test_real_optimized_dispatch_full_completion(self):
        self.scenario('valid')

    def test_real_optimized_dispatch_negative_gates(self):
        for mode in ('qualitative', 'semantic', 'numeric', 'worksheet', 'technical'):
            with self.subTest(mode=mode):
                self.scenario(mode)


if __name__ == '__main__':
    unittest.main()
