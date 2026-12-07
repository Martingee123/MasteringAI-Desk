"""Focused offline tests for GUI status refinement, library cleanup and v3 human completion."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import agent_team_ui as ui
import optimized_agent_team_ui as fast
import human_correction as hc
import human_correction_v3 as v3
import one_desk
import research_roles as roles

ROOT = Path(__file__).parent
SAVED_VEEV = ROOT / 'runs/desk/VEEV_2026-12-06_15-20-18_105909'


class HumanV3AndLibraryTests(unittest.TestCase):
    def test_library_cleanup_hides_failed_and_distinguishes_completion_origins(self):
        svc = fast.RunService(root=ROOT)
        default_list = svc.saved_reports(include_archived=False)
        archived_list = svc.saved_reports(include_archived=True)
        self.assertTrue(any(r['status'] == 'completed' for r in default_list))
        self.assertTrue(any(r['status'] == 'review_required' for r in default_list))
        self.assertFalse(any(r.get('archived') or r['status'] == 'failed' for r in default_list))
        # Completed reports lead review_required reports
        statuses = [r['status'] for r in default_list]
        self.assertEqual(statuses, sorted(statuses, key=lambda s: 0 if s == 'completed' else 1))
        # Unmanifested run folders are hidden by default and available in the explicit archive.
        archived_only = [r for r in archived_list if r.get('archived')]
        self.assertTrue(archived_only)
        sample = svc.saved_report(archived_only[0]['id'])
        self.assertEqual(sample['status'], 'ARCHIVED')
        self.assertTrue(sample['archived'])
        self.assertIsNone(sample['diagnostic_report'])
        # Distinguish human-reviewed completed vs autonomous completed
        veev_done = next(r for r in default_list if r['name'] == 'VEEV_completion_candidate_20261204T202624Z')
        nvda_done = next(r for r in default_list if r['name'] == 'NVDA_2026-12-03_12-40-51_629123')
        self.assertTrue(veev_done['human_reviewed'])
        self.assertFalse(nvda_done['human_reviewed'])
        # Do not regenerate derivatives while exercising the Research Library.
        # Historical VEEV remains tagged from its human provenance even though
        # its older frozen report contract is not accepted by today's exporter.
        self.assertTrue(svc._human_provenance(ROOT/'runs/desk'/veev_done['name']))
        self.assertIn('verified_report', svc.saved_report(nvda_done['id']))

    def test_archive_view_includes_only_demonstrably_failed_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run_root = root / 'runs/desk'
            (run_root / 'unfinished').mkdir(parents=True)
            (run_root / 'unfinished/run.json').write_text(json.dumps({'company': {'ticker': 'ABC'}}), encoding='utf-8')
            (run_root / 'failed').mkdir()
            (run_root / 'failed/run.json').write_text(json.dumps({'status': 'FAILED', 'company': {'ticker': 'XYZ'}}), encoding='utf-8')
            (run_root / 'failed/fresh_execution_error.json').write_text('{}', encoding='utf-8')
            svc = fast.RunService(root=root)
            self.assertEqual(svc.saved_reports(include_archived=False), [])
            archived = svc.saved_reports(include_archived=True)
            self.assertEqual([row['name'] for row in archived], ['failed'])
            self.assertTrue(archived[0]['archived'])

    def test_v3_correction_workspace_preparation_review_gates_and_preflight(self):
        if not SAVED_VEEV.is_dir():
            self.skipTest('Saved VEEV fixture unavailable')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / SAVED_VEEV.name
            shutil.copytree(SAVED_VEEV, original)
            before_inv = hc.inventory(original)

            ws = v3.correction_workspace(original)
            self.assertEqual(ws['status'], 'REVIEW_REQUIRED')
            by_id = {u['unit_id']: u for u in ws['units']}
            # Only the 2 unapproved sections are editable; approved sections are preserved
            self.assertIn('section:Research Analyst:Market Positioning and Growth Outlook:0', by_id)
            self.assertIn('advisor:reason', by_id)
            self.assertNotIn('section:Research Analyst:Overview:0', by_id)
            self.assertNotIn('section:Financial Analyst:Valuation Insights:0', by_id)
            self.assertTrue(by_id['advisor:reason']['findings'])

            # Valid atomic edits resolving every blocking finding on VEEV_2026-12-06_15-20-18_105909
            valid_edits = [
                {
                    'unit_id': 'section:Research Analyst:Market Positioning and Growth Outlook:0',
                    'value': {
                        'text': 'Total revenues in Q3 were $953.4 million, up 18% year-over-year, with subscription revenues of $792.2 million, up 16% year-over-year. For fiscal 2027 fourth quarter, management projects total revenues between $950 and $953 million.',
                        'evidence_ids': ['text.02c4973a1307.L13', 'text.02c4973a1307.L26', 'text.02c4973a1307.L27'],
                    },
                },
                {
                    'unit_id': 'advisor:thesis',
                    'value': {
                        'text': 'Veeva reported an operating margin of 28.68%. Fourth quarter revenue guidance is between $950 and $953 million, while missing FCF and peer inputs support a Hold stance.',
                        'evidence_ids': ['subject.operating_margin', 'text.02c4973a1307.L27', 'subject.free_cash_flow', 'missing.peer_data'],
                    },
                },
                {
                    'unit_id': 'advisor:reason',
                    'value': {
                        'text': 'Operating margin was 28.68% and P/E was 49.17x, while free cash flow is unavailable because CapEx was not extracted.',
                        'evidence_ids': ['subject.operating_margin', 'subject.pe', 'subject.free_cash_flow'],
                    },
                },
                {
                    'unit_id': 'insight:Investment Advisor',
                    'value': {
                        'part': 'Investment Recommendation',
                        'text': 'Insight: Fiscal 2027 fourth quarter non-GAAP diluted EPS guidance is approximately $2.29 [earnings_release.txt, line 29].',
                        'evidence_ids': ['text.02c4973a1307.L29'],
                    },
                },
            ]

            # Invalid evidence ID rejected
            bad_id = json.loads(json.dumps(valid_edits))
            bad_id[0]['value']['evidence_ids'] = ['text.invented.L999']
            with self.assertRaises(ValueError):
                v3.prepare_candidate(original, bad_id, 'Reviewer', 'Test bad ID', output_root=root, authorization_acknowledged=True)

            # Unsupported numeric claim rejected
            bad_num = json.loads(json.dumps(valid_edits))
            bad_num[0]['value']['text'] = bad_num[0]['value']['text'].replace('16%', '99%')
            with self.assertRaises(ValueError):
                v3.prepare_candidate(original, bad_num, 'Reviewer', 'Test bad num', output_root=root, authorization_acknowledged=True)

            # Duplicate specialist Insight rejected
            dup_ins = json.loads(json.dumps(valid_edits))
            ra_ins = hc.read(original / 'role_outputs.json')['Research Analyst']['insight']
            dup_ins[3]['value'] = dict(ra_ins)
            with self.assertRaises(ValueError):
                v3.prepare_candidate(original, dup_ins, 'Reviewer', 'Test duplicate Insight', output_root=root, authorization_acknowledged=True)

            with self.assertRaises(ValueError):
                v3.prepare_candidate(original, valid_edits, 'Reviewer', 'Missing explicit confirmation', output_root=root)

            # Prepare genuine isolated candidate
            cand = v3.prepare_candidate(original, valid_edits, 'Team 9 Reviewer', 'Resolve guidance period, PE citation and Advisor Insight.', output_root=root, authorization_acknowledged=True)
            self.assertEqual(hc.inventory(original), before_inv)
            self.assertFalse((cand / 'desk_manifest.json').exists())
            self.assertFalse((cand / 'review_final.json').exists())
            corr_manifest = hc.read(cand / 'human_correction_manifest.json')
            self.assertEqual(corr_manifest['reviewer'], 'Team 9 Reviewer')
            self.assertTrue(corr_manifest['authorization_acknowledged'])
            self.assertTrue(corr_manifest['validation_results']['schema_valid'])
            self.assertEqual(len(corr_manifest['edits']), 4)
            budget = v3.estimate_revalidation_budget(cand)
            self.assertEqual(budget['specialist_calls'], 0)
            self.assertTrue(budget['authorization_required'])
            self.assertLessEqual(budget['total_estimated_calls'], 4)

            # Tampering with candidate text invalidates hashes
            tampered_cand = root / 'tampered_copy'
            shutil.copytree(cand, tampered_cand)
            ro = hc.read(tampered_cand / 'role_outputs.json')
            ro['Research Analyst']['sections']['Overview'][0]['text'] = 'Tampered text.'
            (tampered_cand / 'role_outputs.json').write_text(json.dumps(ro), encoding='utf-8')
            with self.assertRaises(ValueError):
                v3.validate_candidate_v3(tampered_cand)

            # A failed or interrupted explicit review is single-use; retrying it
            # would exceed the displayed request estimate and is rejected offline.
            started = root / (cand.name + '_started')
            shutil.copytree(cand, started)
            (started / 'human_review_started.json').write_text('{}', encoding='utf-8')
            with patch('requests.post') as no_retry, self.assertRaises(FileExistsError):
                hc.review_and_verify(started, 'fictional-key')
            no_retry.assert_not_called()

            # Negative Manager decision keeps candidate unapproved (no desk_manifest.json)
            neg_mgr = root / (cand.name + '_neg_mgr')
            shutil.copytree(cand, neg_mgr)
            def fake_neg_manager(url, **kwargs):
                schema = _request_schema(kwargs)['properties']['checks']['properties']
                checks = {}
                for part, check_schema in schema.items():
                    failed = part == 'Overview'
                    item = {'passed': not failed, 'issues': ([{'code': 'unsupported_claim', 'text': 'Forced negative test.'}]
                                                              if failed else [])}
                    for field in check_schema.get('required', []):
                        if field in {'insight_present', 'insight_not_headline_restatement'}:
                            item[field] = True
                    checks[part] = item
                return _http_json({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'checks': checks})}}]})
            with patch('requests.post', side_effect=fake_neg_manager), redirect_stdout(io.StringIO()):
                diag_path = hc.review_and_verify(neg_mgr, 'fictional-key')
            self.assertEqual(Path(diag_path).name, 'review_required_report.md')
            self.assertFalse((neg_mgr / 'desk_manifest.json').exists())

            # Negative Verifier decision blocks completion
            neg_ver = root / (cand.name + '_neg_ver')
            shutil.copytree(cand, neg_ver)
            def fake_neg_verifier(url, **kwargs):
                req = _request_schema(kwargs)
                props = req['properties']
                if 'checks' in props and set(props['checks'].get('properties', {})) == set(roles.PARTS):
                    checks = _manager_result(req)
                    return _http_json({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'checks': checks})}}]})
                ids = props['checks']['required']
                decisions = _semantic_result(req, False)
                return _http_json({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'checks': decisions})}}]})
            with patch('requests.post', side_effect=fake_neg_verifier), redirect_stdout(io.StringIO()):
                with self.assertRaises(ValueError):
                    hc.review_and_verify(neg_ver, 'fictional-key')
            self.assertFalse((neg_ver / 'desk_manifest.json').exists())

            # Full offline positive Manager + Verifier + Worksheet continuation -> genuine COMPLETED
            def fake_positive(url, **kwargs):
                req = _request_schema(kwargs)
                props = req['properties']
                if 'checks' in props and set(props['checks'].get('properties', {})) == set(roles.PARTS):
                    checks = _manager_result(req)
                    return _http_json({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'checks': checks})}}]})
                if 'checks' in props:
                    decisions = _semantic_result(req, True)
                    return _http_json({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'checks': decisions})}}]})
                raise AssertionError('Unexpected model call')
            with patch('requests.post', side_effect=fake_positive), redirect_stdout(io.StringIO()):
                vpath = hc.review_and_verify(cand, 'fictional-key')
            self.assertTrue(Path(vpath).is_file())
            self.assertEqual(hc.inventory(original), before_inv)
            self.assertEqual(one_desk.continuation_prerequisites(cand)[0], 'VEEV')
            # Passing Manager and Verifier alone is not publication; the
            # worksheet, Numeric Hook, and final assembly were not run here.
            self.assertFalse((cand / 'desk_manifest.json').exists())
            self.assertEqual(hc.inventory(original), before_inv)


def _http_json(body):
    import requests
    resp = requests.Response()
    resp.status_code = 200
    resp._content = json.dumps(body).encode('utf-8')
    resp.encoding = 'utf-8'
    return resp


def _manager_result(request):
    schemas = request['properties']['checks']['properties']
    result = {}
    for part, schema in schemas.items():
        row = {'passed': True, 'issues': []}
        for field in schema.get('required', []):
            if field in {'insight_present', 'insight_not_headline_restatement'}:
                row[field] = True
        result[part] = row
    return result


def _request_schema(kwargs):
    body = kwargs['json']
    envelope = json.loads(body['messages'][1]['content'])
    return envelope['expected_output']


def _semantic_result(request, supported):
    schemas = request['properties']['checks']['properties']
    result = {}
    for check_id in request['properties']['checks']['required']:
        properties = schemas[check_id].get('properties', {})
        row = {'supported': supported,
               'reason': 'Fictional positive semantic support.' if supported else 'Negative semantic test.',
               'correction': None}
        if 'target' in properties:
            row['target'] = properties['target']['enum'][0]
        result[check_id] = row
    return result


if __name__ == '__main__':
    unittest.main()
