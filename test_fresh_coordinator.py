"""Offline adversarial contracts and real fictional production completion."""
from contextlib import ExitStack
import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
import agent_team as team
import research_roles as roles
import research_context
import semantic_batches
import fresh_research_context as fresh
import fresh_validation as policy
import fresh_coordinator as coordinator
import test_one_desk_end_to_end as e2e


class CorrectionServices(e2e.FictionalServices):
    fault = None
    def model(self, url, **kwargs):
        envelope = json.loads(kwargs['json']['messages'][1]['content'])
        context, schema = envelope['context'], envelope['expected_output']
        if 'field_feedback' in context:
            self.model_calls.append(copy.deepcopy(envelope))
            result = {}
            for path, field in context['field_feedback'].items():
                if path.endswith('/evidence_ids'):
                    result[path] = [next(k for k, v in context['supplied_evidence'].items() if v == e2e.CLAIM)]
                elif self.fault == 'unchanged':
                    result[path] = copy.deepcopy(field['original'])
                else:
                    result[path] = 'Revenue will grow by 888%.' if self.fault == 'new_error' else e2e.CLAIM
            if self.fault == 'unauthorized':
                result['/sections/Overview/0/evidence_ids'] = ['text.invented.L1']
            return e2e.response(url, {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(result)}}]})
        answer = super().model(url, **kwargs)
        if self.fault in ('manager', 'unchanged') and 'checks' in schema['properties'] and set(schema['properties']['checks']['properties']) == set(roles.PARTS):
            reviews = [e for e in self.model_calls if set(e['expected_output']['properties'].get('checks', {}).get('properties', {})) == set(roles.PARTS)]
            if len(reviews) == 1:
                raw = answer.json()
                result = json.loads(raw['choices'][0]['message']['content'])
                result['checks'][roles.PARTS[0]].update(passed=False, issues=[{'code': 'unsupported_claim',
                    'text': 'sections["Overview"][0].text: Guaranteed investment profits are unsupported.'}])
                raw['choices'][0]['message']['content'] = json.dumps(result)
                answer = e2e.response(url, raw)
        if 'sections' in schema['properties'] and 'recommendation' not in schema['properties'] and 'calculator_requests' not in schema['properties']:
            raw = answer.json()
            result = json.loads(raw['choices'][0]['message']['content'])
            block = result['sections'][roles.PARTS[0]][0]
            if self.fault in ('date', 'date_semantic'):
                # Provider fixture has an actual saved quarter-date source.
                ref = next(k for k, v in context['evidence'].items() if v.startswith('Quarter ended March 31, 2026;'))
                block.update(text='The reporting quarter ended March 31, 2026.', evidence_ids=[ref])
            elif self.fault in ('amount', 'new_error', 'unauthorized'):
                block['text'] = 'Revenue will grow by 999%.'
            elif self.fault in ('manager', 'unchanged'):
                block['text'] = 'Guaranteed investment profits are assured.'
            elif self.fault == 'missing':
                block['evidence_ids'] = []
            raw['choices'][0]['message']['content'] = json.dumps(result)
            return e2e.response(url, raw)
        return answer


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(policy.preserve())
        self.enterContext(patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK))
        self.enterContext(patch.object(research_context, '_bundles', research_context._bundles))
        self.enterContext(patch.object(team, 'generation_guide', team.generation_guide))
        self.enterContext(patch.object(team.TeamManager, 'specialist', team.TeamManager.specialist))
        fresh.install()
        self.enterContext(coordinator.installed())

    def execute(self, root, mode='valid', fault=None):
        cls = type('ScenarioServices', (CorrectionServices,), {'fault': fault})
        budget = coordinator.Budget()
        with patch.object(e2e, 'FictionalServices', cls):
            result = e2e.ProductionEndToEndTests().execute(root, mode, boundary_context=coordinator.session(budget))
        result.budget = budget
        return result

    def test_supported_dates_and_adversarial_values_periods_and_source_scope(self):
        import claim_validation as claims
        supplied = {'text.fiction.L1': {'kind': 'text', 'source_id': 'fiction.txt', 'line': 1,
            'text': 'Guidance for the fiscal fourth quarter ending January 31, 2027.'}}
        for text in ('The fiscal fourth quarter ends January 31, 2027.',
                     'The fiscal fourth quarter ends January\u202f31\u202f2027.'):
            self.assertFalse(claims.financial_numeric_literals(text, supplied))
        for text, rows in [('The fiscal fourth quarter ends January 30, 2027.', supplied),
                           ('The fiscal first quarter ends January 31, 2027.', supplied),
                           ('The quarter ends January 31, 2028.', supplied),
                           ('The quarter ends January 31, 2027.', {}),
                           ('Revenue is January 31, 2027 million.', supplied),
                           ('Revenue is USD January 31, 2027.', supplied),
                           ('Revenue is $950 million.', supplied)]:
            self.assertTrue(claims.financial_numeric_literals(text, rows), text)

    def test_saved_latest_date_false_positive_is_fixed_without_output_changes(self):
        p = Path(__file__).parent/'runs/desk/VEEV_2026-12-04_21-12-48_004868'
        if not p.is_dir():
            self.skipTest('Optional saved fixture unavailable')
        read = lambda name: json.loads((p/name).read_text(encoding='utf-8'))
        result = read('research_analyst_2_output.json')
        original = copy.deepcopy(result)
        evidence = read('evidence_catalog.json')['evidence']
        scope = read('role_evidence_scopes.json')[roles.RESEARCH]
        self.assertFalse(any(roles.validate_content(roles.RESEARCH, result, {k:evidence[k] for k in scope}).values()))
        self.assertEqual(result, original)

    def test_saved_research_correction_handoff_fits_real_request_budget(self):
        from model_budget import request_characters, MODEL_INPUT_CHAR_LIMIT
        p = Path(__file__).parent/'runs/desk/VEEV_2026-12-04_21-12-48_004868'
        if not p.is_dir():
            self.skipTest('Optional saved fixture unavailable')
        read = lambda name: json.loads((p/name).read_text(encoding='utf-8'))
        class Boundary(Exception):
            pass
        captured = {}
        class Capture:
            def call(self, role, task, context, schema):
                captured.update(context=context, schema=schema)
                self_size = request_characters(roles.load_instructions(role), task, context, schema)
                if self_size > MODEL_INPUT_CHAR_LIMIT:
                    raise AssertionError('Saved correction context exceeds production model budget')
                raise Boundary()
        manager = team.TeamManager(p, Capture())
        scopes = read('role_evidence_scopes.json')
        manager.supplied = {r: manager.catalog.select(ids) for r, ids in scopes.items()}
        manager.results = read('role_outputs.json')
        manager.results[roles.RESEARCH] = manager.enrich(roles.RESEARCH, read('research_analyst_1_output.json'))
        with tempfile.TemporaryDirectory() as temp:
            manager.output = Path(temp)
            shutil.copyfile(p/'earnings_release.txt', manager.output/'earnings_release.txt')
            findings = coordinator.audit(manager, roles.RESEARCH)
            self.assertTrue(findings)
            with self.assertRaises(Boundary):
                coordinator.correct(manager, roles.RESEARCH, findings)
        guide = captured['context']['generation_guide']
        pairs = {(v['period_line'], v['value_line']) for v in guide['guidance_evidence_pairs']}
        self.assertIn((26, 27), pairs)
        self.assertIn((30, 31), pairs)
        self.assertTrue(all(v['original_sha256'] for v in captured['context']['field_feedback'].values()))

    def test_wrong_insight_period_line_and_amount_remain_blocking(self):
        import insight_contract
        from test_fresh_validation import records, insight
        for block in (insight('First-quarter guidance is $950 million to $953 million.'),
                      insight('Fourth-quarter guidance is $999 million to $953 million.'),
                      insight(line=777)):
            self.assertTrue(insight_contract.insight_errors(block, records()))

    def test_field_edit_hashes_and_unauthorized_third_field(self):
        original = {'sections': {'Overview': [{'text': 'Bad', 'evidence_ids': ['text.fiction.L1']}]}, 'limitations': []}
        path = '/sections/Overview/0/text'
        fields = {path: {'original_sha256': coordinator.sha('Bad')}}
        value, hashes = coordinator.apply_edits(original, {path: 'Supported'}, fields)
        self.assertEqual(value['sections']['Overview'][0]['evidence_ids'], ['text.fiction.L1'])
        self.assertEqual(original['sections']['Overview'][0]['text'], 'Bad')
        self.assertTrue(hashes)
        with self.assertRaises(roles.RoleError):
            coordinator.apply_edits(original, {path: 'Supported', '/limitations': ['invented']}, fields)
        fields[path]['original_sha256'] = 'wrong'
        with self.assertRaises(roles.RoleError):
            coordinator.apply_edits(original, {path: 'Supported'}, fields)

    def test_valid_full_production_completion_and_gui(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result = self.execute(root)
            if result.error:
                raise result.error
            manifest = e2e.read(result.folder, 'desk_manifest.json')
            self.assertEqual(manifest['status'], 'completed')
            self.assertTrue(all(v['passed'] for v in e2e.read(result.folder, 'review_final.json')['checks'].values()))
            self.assertTrue(all(v['supported'] for v in e2e.read(result.folder, 'verifier_semantic_results.json')['checks'].values()))
            self.assertTrue(all(v['mark'] == 'correct' for v in e2e.read(result.folder, 'verification_marks.json')))
            self.assertTrue((result.folder/manifest['worksheet']).is_file())
            self.assertEqual(result.path.read_bytes(), e2e.one_desk.compose(result.folder, manifest))
            for name, digest in manifest['evidence'].items():
                self.assertEqual(hashlib.sha256((result.folder/name).read_bytes()).hexdigest(), digest)
            self.assertIn('fresh_coordinator.json', manifest['evidence'])
            self.assertIn('fresh_request_budget.json', manifest['evidence'])
            self.assertEqual(len(result.budget.calls), len(result.services.model_calls))
            self.assertLessEqual(len(result.budget.calls), 11)
            _, _, status = e2e.ProductionEndToEndTests().gui(root, result)
            self.assertEqual(status['status'], 'completed')

    def test_early_amount_and_missing_citation_corrections_preserve_valid_fields(self):
        for fault in ('amount', 'missing'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temp:
                result = self.execute(Path(temp), fault=fault)
                if result.error:
                    raise result.error
                audit = e2e.read(result.folder, 'research_analyst_correction_audit.json')
                self.assertEqual(audit['status'], 'accepted')
                self.assertTrue(audit['untouched_sha256'])
                patch_requests = [e for e in result.services.model_calls if 'field_feedback' in e['context']]
                self.assertEqual(len(patch_requests), 1)
                self.assertTrue((result.folder/'research_analyst_1_output.json').is_file())
                self.assertTrue((result.folder/'research_analyst_2_output.json').is_file())
                # Correction happens before Financial Analyst generation, not after Manager.
                tasks = result.services.model_calls
                self.assertLess(tasks.index(patch_requests[0]), next(i for i,e in enumerate(tasks)
                    if 'calculator_requests' in e['expected_output']['properties']))

    def test_source_supported_date_reaches_independent_semantics_and_saved_gui(self):
        for mode in ('valid', 'semantic'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                result = self.execute(root, mode, fault='date')
                checks = e2e.read(result.folder, 'verifier_code_checks.json')
                date_checks = [v for v in checks if v.get('definition', '').startswith('Full authored claim and its exact cited reporting date')]
                self.assertTrue(date_checks)
                self.assertTrue(all(v['mark'] == 'correct' and v['semantic'] for v in date_checks))
                if mode == 'valid':
                    if result.error:
                        raise result.error
                    self.assertIn('The reporting quarter ended March 31, 2026.', result.path.read_text(encoding='utf-8'))
                    # Normal saved validator reproduces the independent targets;
                    # it does not need the fresh specialist coordinator active.
                    _, _, status = e2e.ProductionEndToEndTests().gui(root, result)
                    self.assertEqual(status['status'], 'completed')
                else:
                    self.assertIsNotNone(result.error)
                    self.assertFalse((result.folder/'desk_manifest.json').exists())

    def test_date_contract_rejects_altered_or_stale_marker(self):
        import fresh_date_verification as dates
        from desk_verifier import Verifier
        dates.install()
        with self.assertRaisesRegex(ValueError, 'stale'):
            Verifier(Mock()).run({'compiled_report': '<!-- fresh-date-context-v1 '+'0'*64+' -->'}, '.')

    def test_new_numeric_error_rejected_and_cannot_get_second_correction(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.execute(Path(temp), fault='new_error')
            self.assertIsNone(result.error)
            self.assertEqual(result.path.name, 'review_required_report.md')
            audit = e2e.read(result.folder, 'research_analyst_correction_audit.json')
            self.assertEqual(audit['status'], 'rejected')
            self.assertEqual(len([e for e in result.services.model_calls if 'field_feedback' in e['context']]), 1)
            self.assertFalse((result.folder/'research_analyst_3_input.json').exists())
            self.assertFalse((result.folder/'strategy_manager_2_input.json').exists())
            text = e2e.read(result.folder, 'role_outputs.json')[roles.RESEARCH]['sections'][roles.PARTS[0]][0]['text']
            self.assertIn('999%', text)
            self.assertNotIn('888%', text)

    def test_manager_triggered_correction_uses_same_allowance_without_unneeded_advisor_call(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.execute(Path(temp), fault='manager')
            if result.error:
                raise result.error
            self.assertFalse(e2e.read(result.folder, 'review_initial.json')['checks'][roles.PARTS[0]]['passed'])
            self.assertTrue(e2e.read(result.folder, 'review_final.json')['checks'][roles.PARTS[0]]['passed'])
            self.assertEqual(e2e.read(result.folder, 'research_analyst_correction_audit.json')['status'], 'accepted')
            self.assertFalse((result.folder/'investment_advisor_2_input.json').exists())
            self.assertFalse((result.folder/'strategy_manager_3_input.json').exists())

    def test_unchanged_candidate_cannot_reroll_a_negative_manager_verdict(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.execute(Path(temp), fault='unchanged')
            self.assertIsNone(result.error)
            self.assertEqual(result.path.name, 'review_required_report.md')
            self.assertEqual(e2e.read(result.folder, 'research_analyst_correction_audit.json')['status'], 'unchanged')
            self.assertFalse((result.folder/'strategy_manager_2_input.json').exists())

    def test_advisor_dependency_is_bound_to_affected_evidence_not_rewording(self):
        old = {roles.RESEARCH: {'cited_evidence': {'a': {'text': 'saved source'}}, 'sections': {'Overview': [{'text': 'first'}]}},
               roles.FINANCIAL: {'cited_evidence': {}, 'sections': {}}}
        after = copy.deepcopy(old)
        after[roles.RESEARCH]['sections']['Overview'][0]['text'] = 'reworded'
        advisor = {'sections': {roles.PARTS[3]: [{'text': 'Dependent claim', 'evidence_ids': ['a']}],
                                roles.PARTS[4]: [{'text': 'Other claim', 'evidence_ids': ['b']}]},
                   'thesis': 'Dependent thesis', 'thesis_evidence_ids': ['a'],
                   'reason': 'Other reason', 'reason_evidence_ids': ['b']}
        manager = SimpleNamespace(analyst_context=lambda: after, advisor_context=lambda: ({}, {'b': {}}),
                                  results={roles.ADVISOR: advisor}, supplied={})
        self.assertEqual(coordinator.dependent_fields(manager, old), {})
        after[roles.RESEARCH]['cited_evidence'] = {}
        fields = coordinator.dependent_fields(manager, old)
        self.assertTrue(any('evidence_ids' in issue for issue in fields[roles.PARTS[3]]))
        self.assertTrue(any(issue.startswith('thesis:') for issue in fields[roles.PARTS[4]]))
        self.assertFalse(any(issue.startswith('reason:') for issues in fields.values() for issue in issues))

    def test_unauthorized_model_patch_is_technical_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.execute(Path(temp), fault='unauthorized')
            self.assertIsNotNone(result.error)
            self.assertFalse((result.folder/'desk_manifest.json').exists())
            self.assertEqual(e2e.read(result.folder, 'research_analyst_correction_audit.json')['status'], 'error')

    def test_negative_manager_semantics_numeric_hook_worksheet_and_transport(self):
        for mode in ('qualitative', 'semantic', 'numeric', 'worksheet', 'technical'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                result = self.execute(Path(temp), mode)
                self.assertFalse((result.folder/'desk_manifest.json').exists())
                _, _, status = e2e.ProductionEndToEndTests().gui(Path(temp), result)
                self.assertEqual(status['status'], 'review_required' if mode == 'qualitative' else 'failed')
                if mode == 'semantic':
                    self.assertFalse(all(v['supported'] for v in e2e.read(result.folder, 'verifier_semantic_results.json')['checks'].values()))

    def test_semantic_plan_cannot_add_third_batch(self):
        client = team.NodeClient('fictional', Path('.'))
        with self.assertRaises(roles.RoleError):
            client.prepare_verifier_batches([['a'], ['b'], ['c']])
        self.assertIsNone(client.verifier_plan)

    def test_budget_includes_timeout_and_denies_twelfth_request(self):
        budget = coordinator.Budget()
        transport = Mock(return_value=object())
        for _ in range(11):
            budget.post(transport, roles.ENDPOINT, json={'fictional': True})
        with self.assertRaises(roles.RoleError):
            budget.post(transport, roles.ENDPOINT, json={})
        self.assertEqual(transport.call_count, 11)
        self.assertLessEqual(transport.call_args.kwargs['timeout'][1], 60)
        failed = coordinator.Budget()
        timeout = Mock(side_effect=requests.ReadTimeout('fictional sensitive detail'))
        with self.assertRaises(requests.ReadTimeout):
            failed.post(timeout, roles.ENDPOINT, json={})
        self.assertEqual(len(failed.calls), 1)
        self.assertEqual(failed.calls[0]['error_type'], 'ReadTimeout')
        self.assertNotIn('sensitive', str(failed.calls))

    def test_expired_deadline_dispatches_no_request(self):
        now = [0]
        budget = coordinator.Budget(seconds=1, clock=lambda: now[0])
        now[0] = 2
        transport = Mock()
        with self.assertRaises(roles.RoleError):
            budget.post(transport, roles.ENDPOINT, json={})
        transport.assert_not_called()

    def test_fresh_entrypoint_routes_parent_and_worker_without_starting_a_workflow(self):
        with patch.object(coordinator.sys, 'argv', ['fresh_research_context.py', 'FICT']), \
             patch.object(coordinator, 'supervised', return_value=0) as supervisor:
            self.assertEqual(coordinator.main(), 0)
            command = supervisor.call_args.args[0]
            self.assertIn('--bounded-worker', command)
            self.assertEqual(Path(command[3]).name, 'fresh_research_context.py')
            self.assertLessEqual(supervisor.call_args.kwargs['seconds'], 900)
        def production_main():
            self.assertIs(team.TeamManager.finish, coordinator.finish)
            self.assertIsNotNone(coordinator.SESSION.get())
            self.assertNotIn('--bounded-worker', coordinator.sys.argv)
            return 0
        with patch.object(coordinator.sys, 'argv', ['fresh_research_context.py', '--bounded-worker', 'FICT']), \
             patch.object(e2e.one_desk, 'main', side_effect=production_main):
            self.assertEqual(coordinator.main(), 0)

    def test_exhausted_budget_preserves_ledger_and_completed_stage_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder/'fictional_stage.json').write_bytes(b'{"saved":"unaltered"}')
            budget = coordinator.Budget(maximum=1)
            budget.folder = folder
            transport = Mock(return_value=object())
            budget.post(transport, roles.ENDPOINT, json={'fictional': True})
            with self.assertRaises(roles.RoleError):
                budget.post(transport, roles.ENDPOINT, json={})
            self.assertEqual(e2e.read(folder, 'fresh_request_budget.json')['requests_sent'], 1)
            self.assertEqual((folder/'fictional_stage.json').read_bytes(), b'{"saved":"unaltered"}')
            with self.assertRaises(ValueError):
                coordinator.Budget(maximum=12)

    def test_supervisor_kills_stalled_worker_and_preserves_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            saved = folder/'evidence.txt'
            saved.write_bytes(b'fictional evidence')
            worker = Mock()
            worker.stdout = io.StringIO('Desk folder: '+str(folder)+'\n')
            worker.wait.side_effect = [subprocess.TimeoutExpired('fictional-worker', 1), 1]
            worker.__enter__ = Mock(return_value=worker)
            worker.__exit__ = Mock(return_value=False)
            self.assertEqual(coordinator.supervised(['fictional-worker'], seconds=10, popen=Mock(return_value=worker)), 1)
            worker.kill.assert_called_once()
            self.assertEqual(saved.read_bytes(), b'fictional evidence')
            self.assertEqual(e2e.read(folder, 'fresh_execution_timeout.json')['status'], 'FAILED')


if __name__ == '__main__':
    unittest.main()
