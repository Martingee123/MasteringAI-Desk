"""Fictional external judgments exercise real gates, never saved approvals."""
from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import tempfile
import time
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import course_evidence as evidence
import course_workflow as workflow
import fresh_coordinator as bounded
import research_roles as roles
import test_one_desk_end_to_end as integration
from test_fresh_coordinator import CorrectionServices as BaseServices

ROOT = Path(__file__).parent


class CorrectionServices(BaseServices):
    """Fictional external outputs with three genuinely different Insights."""
    def model(self, url, **kwargs):
        answer = super().model(url, **kwargs)
        request = self.model_calls[-1]
        props = request['expected_output']['properties']
        if 'sections' not in props or 'calculator_requests' in props:
            return answer
        advisor = 'recommendation' in props
        if not advisor and self.mode == 'numeric':
            return answer  # Preserve the deliberately false arithmetic Insight.
        claim = integration.CLAIM if advisor else integration.BUSINESS
        context = request['context']
        records = ({k: r['text'] for v in context.values() if isinstance(v, dict)
                    for k, r in v.get('cited_evidence', {}).items() if r.get('kind') == 'text'}
                   if advisor else context['evidence'])
        ref = next(k for k, value in records.items() if value == claim)
        prefix, line = ref.rsplit('.L', 1)
        example = next(e for e in context['generation_guide']['citation_examples_not_approved_claims']
                       if e['evidence_id'].rsplit('.L', 1)[0] == prefix)
        body = answer.json()
        result = json.loads(body['choices'][0]['message']['content'])
        result['insight'].update(text=f"Insight: {claim} [{example['file']}, line {int(line)}].", evidence_ids=[ref])
        body['choices'][0]['message']['content'] = json.dumps(result)
        return integration.response(url, body)


class CourseTests(unittest.TestCase):
    def check(self, claim, source, context=None):
        scope = {'text.fiction.L1': {'kind': 'text', 'source_id': '10-K:fiction:10-K.txt',
                                   'line': 1, 'text': source}}
        return evidence.validate(claim, evidence.selected_bundles(scope))

    def test_typed_supported_prose_rounding_periods_and_shared_scale(self):
        for claim, source in (
            ('Revenue was USD 120 million in fiscal 2025.', 'Revenue was USD 120 million in fiscal year 2025.'),
            ('Revenue was USD 120.12 million.', 'Revenue was USD 120.123 million.'),
            ('Revenue guidance is $950 million to $953 million.', 'Revenue guidance is between $950 and $953 million.'),
            ('There are over 7.5 million developers.', 'There are over 7.5 million developers.'),
            ('Customers include top-20 biopharmas.', 'Customers include top 20 biopharmas.'),
            ('We invented the Widget engine in 2010.', 'Our invention of the Widget engine in 2010 changed manufacturing.'),
        ):
            with self.subTest(claim=claim):
                self.assertEqual(self.check(claim, source)['errors'], [])

    def test_wrong_values_units_definitions_periods_qualifiers_and_scope_fail(self):
        for claim, source in (
            ('Revenue was USD 121 million.', 'Revenue was USD 120 million.'),
            ('Revenue was EUR 120 million.', 'Revenue was USD 120 million.'),
            ('Revenue was USD 120 billion.', 'Revenue was USD 120 million.'),
            ('Operating income was USD 120 million.', 'Revenue was USD 120 million.'),
            ('Revenue was USD 120 million in fiscal 2024.', 'Revenue was USD 120 million in fiscal 2025.'),
            ('Revenue guidance for the fiscal year is $950 million.', 'Revenue guidance for the fourth quarter is $950 million.'),
            ('There are 200 customers.', 'There are more than 200 customers.'),
            ('There are top-20 devices.', 'There are top-20 customers.'),
            ('We invented the Widget engine in 2011.', 'We invented the Widget engine in 2010.'),
            ('Revenue was $950 million to $954 million.', 'Revenue was between $950 and $953 million.'),
            ('GAAP net income was USD 100 million.', 'Non-GAAP net income was USD 100 million.'),
            ('Our X99 product shipped.', 'Our X20 product shipped.'),
            ('Revenue was USD 120m.', 'Revenue was USD 120 million.'),
            ('Revenue grew 999bps.', 'Revenue was USD 120 million.'),
        ):
            with self.subTest(claim=claim):
                self.assertTrue(self.check(claim, source)['errors'])
        self.assertTrue(evidence.validate('Revenue was USD 120 million.', [])['errors'])

    def test_canonical_calculations_bind_the_metric_not_its_formula_operands(self):
        saved = ROOT/'runs/desk/NVDA_2026-12-03_12-40-51_629123'
        records = json.loads((saved/'evidence_catalog.json').read_text(encoding='utf-8'))['evidence']
        for ref, claim in (
            ('subject.operating_margin', 'Operating margin was 60.38%.'),
            ('subject.operating_margin', 'Operating margin was 60.38% in fiscal 2026.'),
            ('subject.pe', 'P/E was 31.73x.'),
            ('subject.revenue_growth', 'Revenue growth was 65.47%.'),
            ('subject.return_on_average_equity', 'Return on average equity was 101.49%.'),
        ):
            bundles = evidence.selected_bundles({ref: records[ref]}, records)
            with self.subTest(claim=claim):
                self.assertEqual(evidence.validate(claim, bundles)['errors'], [])
        b = evidence.selected_bundles({'subject.operating_margin': records['subject.operating_margin']}, records)
        self.assertTrue(evidence.validate('Operating margin was 61.38%.', b)['errors'])
        self.assertTrue(evidence.validate('Operating margin was 60.38% in fiscal 2025.', b)['errors'])
        self.assertTrue(evidence.validate('Revenue was USD 60.38 million.', b)['errors'])

    def test_quarterly_facts_never_become_annual_observations(self):
        row = {'kind': 'xbrl_fact', 'val': 120_000_000, 'unit': 'USD', 'fy': 2026, 'fp': 'Q1',
               'start': '2026-01-01', 'end': '2026-03-31'}
        b = evidence.bundle('subject.revenue.current', {'subject.revenue.current': row})
        self.assertFalse(evidence.validate('Q1 revenue was USD 120 million.', [b])['errors'])
        self.assertTrue(evidence.validate('Annual revenue was USD 120 million.', [b])['errors'])

    def test_saved_failures_replay_without_changing_verdicts(self):
        saved = ROOT/'runs/desk/NVDA_2026-12-04_23-19-12_473354'
        read = lambda n: json.loads((saved/n).read_text(encoding='utf-8'))
        records = read('evidence_catalog.json')['evidence']
        block = read('role_outputs.json')[roles.RESEARCH]['sections']['Overview'][1]
        selected = {key: records[key] for key in block['evidence_ids']}
        self.assertEqual(evidence.validate(block['text'], evidence.selected_bundles(selected))['errors'], [])
        self.assertFalse(read('review_final.json')['checks']['Overview']['passed'])
        saved = ROOT/'runs/desk/VEEV_2026-12-04_22-36-14_604810'
        read = lambda n: json.loads((saved/n).read_text(encoding='utf-8'))
        source = (saved/'10-K.txt').read_text(encoding='utf-8')
        row = read('evidence_catalog.json')['evidence']['text.3d9e87195af3.L895']
        token = evidence.SOURCE_TEXTS.set({'10-K.txt': source})
        try:
            b = evidence.bundle('row', {'row': row})
        finally:
            evidence.SOURCE_TEXTS.reset(token)
        self.assertIn(880, [r['line'] for r in b['context']])
        self.assertEqual(evidence.validate('Veeva reported GAAP net income for fiscal year 2026.', [b])['errors'], [])
        self.assertEqual(evidence.validate('GAAP net income was USD 908.9 million in fiscal 2026.', [b])['errors'], [])
        self.assertTrue(evidence.validate('GAAP net income was USD 908.9 million in fiscal 2025.', [b])['errors'])
        self.assertFalse(read('verifier_semantic_results.json')['checks']['number_45']['supported'])

    def execute(self, root, mode='valid', services=CorrectionServices):
        with workflow.installed(), patch.object(integration, 'FictionalServices', services):
            return integration.ProductionEndToEndTests().execute(root, mode, boundary_context=bounded.session())

    def test_complete_real_production_path_and_authored_coverage(self):
        with tempfile.TemporaryDirectory() as temp:
            start = time.monotonic()
            result = self.execute(Path(temp))
            if result.error:
                raise result.error
            read = lambda n: integration.read(result.folder, n)
            self.assertEqual(read('desk_manifest.json')['status'], 'completed')
            self.assertEqual(result.path.read_bytes(), integration.one_desk.compose(result.folder, read('desk_manifest.json')))
            checks = read('verifier_code_checks.json')
            authored = [c for c in checks if c.get('check_kind') == 'authored_claim']
            self.assertTrue(authored)
            self.assertTrue(all(c['semantic'] for c in authored))
            self.assertTrue(all(c.get('check_kind') != 'source_identity' or not c['semantic'] for c in checks))
            outputs = read('role_outputs.json')
            expected = sum(len(rows) for o in outputs.values() for rows in o['sections'].values())+3+1
            self.assertEqual(len(authored), expected)
            self.assertEqual(len(result.services.model_calls), 6)
            self.assertEqual(read('fresh_coordinator.json')['version'], workflow.VERSION)
            for role in ('research_analyst', 'financial_analyst', 'investment_advisor'):
                g = read(role+'_1_input.json')['context']['generation_guide']
                self.assertEqual(g['source_context_contract']['version'], evidence.VERSION)
                self.assertNotIn('without copying financial amounts', g['ordinary_prose'])
            print('COURSE VALID: authored_claims='+str(len(authored))+', targets='+str(len(read('verifier_semantic_results.json')['checks']))+
                  ', requests=6, elapsed='+str(round(time.monotonic()-start, 3)))
            # The saved request is reconstructed outside the fresh installation,
            # with no model transport and no fresh runtime task overrides.
            contract = read('source_context_contract.json')
            self.assertEqual(contract, json.loads(evidence.MARKER.findall(
                (result.folder/'compiled_report.md').read_text(encoding='utf-8'))[0]))
            integration.one_desk.verify_team(result.folder)
            # Test the public v2 replay entry point in a clean interpreter, with
            # provider HTTP and external sockets prohibited, not success mocks.
            bootstrap = Path(temp)/'replay_firewall'
            bootstrap.mkdir()
            (bootstrap/'sitecustomize.py').write_text(
                "import socket, requests\n"
                "connect=socket.socket.connect\n"
                "def guard(s,a):\n"
                " if not isinstance(a,tuple) or a[0] not in ('127.0.0.1','::1','localhost'): raise OSError('External network prohibited')\n"
                " return connect(s,a)\n"
                "def deny(*a,**kw): raise AssertionError('Provider request prohibited during replay')\n"
                "socket.socket.connect=guard\nrequests.post=deny\nrequests.Session.get=deny\n")
            answer = subprocess.run([sys.executable, '-B', str(ROOT/'course_standard_run.py'),
                '--replay', str(result.folder)], capture_output=True, text=True, timeout=90,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                    PYTHONPATH=os.pathsep.join([str(bootstrap), str(ROOT)])))
            self.assertEqual(answer.returncode, 0, answer.stderr[-1500:])

    def test_supported_financial_paraphrase_is_semantically_checked_not_blanket_rejected(self):
        class Prose(CorrectionServices):
            def model(self, url, **kwargs):
                answer = super().model(url, **kwargs)
                request = self.model_calls[-1]
                props = request['expected_output']['properties']
                if 'sections' in props and 'recommendation' not in props and 'calculator_requests' not in props:
                    body = answer.json()
                    result = json.loads(body['choices'][0]['message']['content'])
                    ref = next(k for k, v in request['context']['evidence'].items() if v == integration.INSIGHT_CLAIM)
                    result['sections']['Overview'][0] = {'text': 'Operating income was USD 24.0 million in fiscal 2025.',
                                                        'evidence_ids': [ref]}
                    body['choices'][0]['message']['content'] = json.dumps(result)
                    return integration.response(url, body)
                return answer
        with tempfile.TemporaryDirectory() as temp:
            result = self.execute(Path(temp), services=Prose)
            if result.error:
                raise result.error
            self.assertEqual(len(result.services.model_calls), 6)
            checks = integration.read(result.folder, 'verifier_code_checks.json')
            check = next(c for c in checks if c['original'].startswith('Operating income was USD 24.0'))
            values = check['source_binding']['typed_targets']
            self.assertTrue(any(v['kind'] == 'monetary_amount' and v['supported'] for v in values))
            self.assertTrue(check['semantic'])
            self.assertFalse((result.folder/'research_analyst_correction_audit.json').exists())

    def test_source_hash_period_metadata_and_governing_heading_cannot_be_forged(self):
        row = {'kind': 'text', 'source_id': 'fiction:10-K.txt', 'line': 1,
               'text': 'Revenue was USD 120 million in fiscal 2025.'}
        b = evidence.bundle('ref', {'ref': row})
        sources = {'saved_filing_texts': {'10-K.txt': row['text']}}
        evidence.validate_binding(b, sources)
        for field in ('record_sha256', 'context_sha256', 'periods'):
            changed = copy.deepcopy(b)
            changed[field] = [['quarter', 1, '2026']] if field == 'periods' else '0'*64
            with self.subTest(field=field), self.assertRaises(ValueError):
                evidence.validate_binding(changed, sources)
        altered = {'saved_filing_texts': {'10-K.txt': row['text'].replace('120', '121')}}
        with self.assertRaises(ValueError):
            evidence.validate_binding(b, altered)

    def test_saved_research_initial_and_correction_request_budgets(self):
        import agent_team
        from model_budget import request_characters, MODEL_INPUT_CHAR_LIMIT
        saved = ROOT/'runs/desk/VEEV_2026-12-04_23-00-07_228869'
        class Boundary(Exception):
            pass
        captured = []
        class Capture:
            def call(self, role, task, context, schema):
                self_size = request_characters(roles.load_instructions(role), task, context, schema)
                self_test.assertLessEqual(self_size, MODEL_INPUT_CHAR_LIMIT)
                captured.append((context, self_size))
                raise Boundary()
        self_test = self
        with tempfile.TemporaryDirectory() as temp, workflow.installed():
            manager = agent_team.TeamManager(saved, Capture())
            manager.output = Path(temp)
            for source in manager.sources.values():
                filename = source['file']
                (manager.output/filename).write_bytes((saved/filename).read_bytes())
            with self.assertRaises(Boundary):
                manager.specialist(roles.RESEARCH)
            self.assertEqual(captured[0][0]['generation_guide']['source_context_contract']['version'], evidence.VERSION)
            outputs = json.loads((saved/'role_outputs.json').read_text(encoding='utf-8'))
            manager.results[roles.RESEARCH] = outputs[roles.RESEARCH]
            with self.assertRaises(Boundary):
                bounded.correct(manager, roles.RESEARCH, {'Market Positioning and Growth Outlook': [
                    'sections["Market Positioning and Growth Outlook"][0].text: Unsupported adoption claim.']})
            self.assertEqual(captured[1][0]['generation_guide']['source_context_contract']['version'], evidence.VERSION)
            print('SAVED REQUEST BYTES: initial='+str(captured[0][1])+', correction='+str(captured[1][1]))

    def test_combined_correction_happens_after_manager_and_shares_allowance(self):
        class Combined(CorrectionServices):
            fault = 'missing'
            def model(self, url, **kwargs):
                answer = super().model(url, **kwargs)
                request = self.model_calls[-1]
                schema = request['expected_output']['properties']
                if 'checks' in schema and set(schema['checks']['properties']) == set(roles.PARTS):
                    body = answer.json()
                    result = json.loads(body['choices'][0]['message']['content'])
                    if sum('checks' in e['expected_output']['properties'] for e in self.model_calls) == 1:
                        result['checks']['Overview'].update(passed=False, issues=[{'code': 'unsupported_claim',
                            'text': 'The claim "recurring customer service contracts" needs a supported business explanation.'}])
                    body['choices'][0]['message']['content'] = json.dumps(result)
                    return integration.response(url, body)
                return answer
        with tempfile.TemporaryDirectory() as temp:
            result = self.execute(Path(temp), services=Combined)
            if result.error:
                raise result.error
            calls = result.services.model_calls
            correction = next(i for i, c in enumerate(calls) if 'field_feedback' in c['context'])
            self.assertEqual(correction, 4)  # 3 specialists, Manager, one combined correction.
            fields = calls[correction]['context']['field_feedback']
            self.assertIn('/sections/Overview/0/text', fields)
            self.assertIn('/sections/Overview/0/evidence_ids', fields)
            self.assertEqual(sum('field_feedback' in c['context'] for c in calls), 1)
            self.assertEqual(len(calls), 8)
            self.assertEqual(integration.read(result.folder, 'research_analyst_correction_audit.json')['status'], 'accepted')

    def test_negative_gates_unknown_evidence_and_technical_failure_never_complete(self):
        for mode in ('unknown', 'unsupported', 'qualitative', 'semantic', 'numeric', 'worksheet', 'technical'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                result = self.execute(Path(temp), mode)
                self.assertFalse((result.folder/'desk_manifest.json').exists())
                if mode == 'qualitative':
                    self.assertIsNone(result.error)
                    self.assertEqual(result.path.name, 'review_required_report.md')
                else:
                    self.assertTrue(result.error or (result.folder/'review_required_report.md').exists())

    def test_unauthorized_changes_and_new_numeric_errors_rejected(self):
        for fault in ('unauthorized', 'new_error'):
            services = type('Fault', (CorrectionServices,), {'fault': fault})
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temp:
                result = self.execute(Path(temp), services=services)
                self.assertFalse((result.folder/'desk_manifest.json').exists())

    def test_arithmetic_insights_keep_both_math_and_full_claim_checks(self):
        good = integration.BAD_ARITHMETIC.replace('25%', '20%')
        class Arithmetic(CorrectionServices):
            def sec_documents(self):
                mode = self.mode
                try:
                    self.mode = 'numeric'
                    return super().sec_documents()
                finally:
                    self.mode = mode

            def model(self, url, **kwargs):
                answer = super().model(url, **kwargs)
                request = self.model_calls[-1]
                props = request['expected_output']['properties']
                if 'sections' in props and 'recommendation' not in props and 'calculator_requests' not in props:
                    body = answer.json()
                    result = json.loads(body['choices'][0]['message']['content'])
                    ref = next(k for k, value in request['context']['evidence'].items() if value == good)
                    prefix, line = ref.rsplit('.L', 1)
                    source = next(e for e in request['context']['generation_guide']['citation_examples_not_approved_claims']
                                  if e['evidence_id'].rsplit('.L', 1)[0] == prefix)
                    result['insight'].update(text=f"Insight: {good} [{source['file']}, line {int(line)}].", evidence_ids=[ref])
                    body['choices'][0]['message']['content'] = json.dumps(result)
                    return integration.response(url, body)
                return answer
        for mode in ('valid', 'semantic'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp, \
                    patch.object(integration, 'BAD_ARITHMETIC', good):
                result = self.execute(Path(temp), mode, services=Arithmetic)
                checks = integration.read(result.folder, 'verifier_code_checks.json')
                self.assertEqual(sum(c.get('check_kind') == 'authored_claim' for c in checks), 9)
                self.assertTrue(any(c.get('quoted_calculation') for c in checks))
                self.assertTrue(any(c.get('check_kind') == 'authored_claim' and 'defined as' in c['original'] for c in checks))
                if mode == 'valid':
                    if result.error:
                        raise result.error
                    self.assertEqual(len(result.services.model_calls), 6)
                else:
                    self.assertIsNotNone(result.error)
                    self.assertFalse((result.folder/'desk_manifest.json').exists())

    def test_another_fictional_ticker_uses_the_same_production_path(self):
        # Same internally consistent fictional issuer fixture under a different
        # supplied ticker; no production ticker mapping is substituted.
        with tempfile.TemporaryDirectory() as temp, patch.object(integration, 'TICKER', 'ORBX'):
            result = self.execute(Path(temp))
            if result.error:
                raise result.error
            self.assertTrue(result.folder.name.startswith('ORBX_'))
            self.assertEqual(integration.read(result.folder, 'desk_manifest.json')['ticker'], 'ORBX')
            self.assertEqual(len(result.services.model_calls), 6)

    def test_historical_completed_contracts_unchanged(self):
        from test_advisor_attribution import AdvisorAttributionTests
        AdvisorAttributionTests().test_completed_frozen_veev_and_nvda_contracts_still_validate()

    def test_saved_specialist_generation_requests_fit_budget_without_network(self):
        import agent_team
        from model_budget import request_characters, MODEL_INPUT_CHAR_LIMIT
        class Boundary(Exception):
            pass
        sizes = []
        class Capture:
            def call(client, role, task, context, schema):
                size = request_characters(roles.load_instructions(role), task, context, schema)
                sizes.append((ticker, role, size))
                self.assertLessEqual(size, MODEL_INPUT_CHAR_LIMIT)
                raise Boundary()
        for run in ('NVDA_2026-12-04_23-19-12_473354', 'VEEV_2026-12-04_23-00-07_228869'):
            saved = ROOT/'runs/desk'/run
            ticker = run.split('_')[0]
            read = lambda n: json.loads((saved/n).read_text(encoding='utf-8'))
            with tempfile.TemporaryDirectory() as temp, workflow.installed():
                manager = agent_team.TeamManager(saved, Capture())
                manager.output = Path(temp)
                for source in manager.sources.values():
                    file = source['file']
                    (manager.output/file).write_bytes((saved/file).read_bytes())
                for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
                    manager.results = copy.deepcopy(read('role_outputs.json'))
                    manager.results.pop(role)
                    manager.supplied = {r: manager.catalog.select(ids) for r, ids in read('role_evidence_scopes.json').items()}
                    with self.subTest(ticker=ticker, role=role), self.assertRaises(Boundary):
                        manager.specialist(role)
        print('SAVED SPECIALIST REQUEST SIZES: '+repr(sizes))


if __name__ == '__main__':
    unittest.main()
