"""Saved VEEV differential cases and fictional v2 correction/approval gates."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import course_evidence as evidence
import course_workflow as workflow
import fresh_coordinator as bounded
import fresh_research_context as generation
import research_roles as roles
import test_course_workflow as course_tests
import test_one_desk_end_to_end as integration

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_2026-12-05_11-04-01_743635'


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.read = lambda name: json.loads((SAVED/name).read_text(encoding='utf-8'))
        self.catalog = self.read('evidence_catalog.json')['evidence']
        self.scopes = {r: {k: self.catalog[k] for k in ids}
                       for r, ids in self.read('role_evidence_scopes.json').items()}
        self.outputs = self.read('role_outputs.json')
        self.sources = {p.name: p.read_text(encoding='utf-8') for p in SAVED.glob('*.txt')}
        token = evidence.SOURCE_TEXTS.set(self.sources)
        self.addCleanup(evidence.SOURCE_TEXTS.reset, token)

    def check(self, role, block):
        scope = self.scopes[role]
        return evidence.validate(block['text'], evidence.selected_bundles(
            {k: scope[k] for k in block['evidence_ids']}, scope))

    def test_exact_saved_range_and_quarter_year_false_positives(self):
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in SAVED.iterdir() if p.is_file()}
        block = self.outputs[roles.ADVISOR]['sections'][roles.PARTS[3]][1]
        original = copy.deepcopy(block)
        result = self.check(roles.ADVISOR, block)
        self.assertFalse(result['errors'])
        lower = next(t for t in result['targets'] if t['text'] == '950')
        self.assertEqual(lower['proof']['meaning']['scale'], 'million')
        shared = lower['proof']['meaning']['shared_range']
        self.assertEqual(block['text'][shared['start']:shared['end']], shared['text'])
        self.assertIn('\u202f', shared['text'])
        self.assertEqual(block, original)
        self.assertFalse(self.read('review_final.json')['checks'][roles.PARTS[3]]['passed'])
        self.assertEqual(before, {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in SAVED.iterdir() if p.is_file()})

    def test_saved_metric_word_order_and_results_heading(self):
        block = copy.deepcopy(self.outputs[roles.RESEARCH]['sections'][roles.PARTS[1]][1])
        # The original ambiguous/wrong year remains blocked. This in-memory
        # period-qualified probe isolates the separate 16% metric defect.
        self.assertTrue(self.check(roles.RESEARCH, block)['errors'])
        block['text'] = block['text'].replace('third quarter of 2026', 'fiscal Q3 2027')
        result = self.check(roles.RESEARCH, block)
        self.assertFalse(result['errors'])
        target = next(t for t in result['targets'] if t['text'] == '16')
        self.assertEqual(target['proof']['meaning']['measure'], 'subscription_revenue')
        ref = 'text.02c4973a1307.L13'
        bundle = evidence.bundle(ref, self.scopes[roles.RESEARCH])
        self.assertIn(12, [r['line'] for r in bundle['context']])
        self.assertEqual(bundle['period'], ['quarter', 3, '2027'])

    def test_saved_respectively_customer_correction_and_wrong_year_order(self):
        edits = self.read('research_analyst_2_output.json')
        block = {'text': edits['/sections/Overview/0/text'],
                 'evidence_ids': edits['/sections/Overview/0/evidence_ids']}
        self.assertFalse(self.check(roles.RESEARCH, block)['errors'])
        for year, count in [('2025', '1,552'), ('2026', '1,477'), ('2026', '1,432'), ('2026', '1,553')]:
            changed = {**block, 'text': block['text'].replace('2026', year).replace('1,552', count)}
            with self.subTest(year=year, count=count):
                self.assertTrue(self.check(roles.RESEARCH, changed)['errors'])

    def test_missing_customer_binding_wrong_line_and_duplicate_remain_blocking(self):
        block = self.outputs[roles.RESEARCH]['sections'][roles.PARTS[0]][0]
        self.assertTrue(self.check(roles.RESEARCH, block)['errors'])
        self.assertNotIn('text.02c4973a1307.L50', block['evidence_ids'])
        self.assertIn('text.02c4973a1307.L50', self.scopes[roles.RESEARCH])
        manager = SimpleNamespace(results=self.outputs)
        self.assertTrue(workflow.duplicate_insight_errors(manager, roles.ADVISOR))
        edited = copy.deepcopy(self.outputs[roles.ADVISOR]['insight'])
        edited['text'] = self.read('investment_advisor_2_output.json')['/insight/text']
        self.assertIn('Insight filing and line differ', ' '.join(workflow.insight_errors(edited, self.scopes[roles.ADVISOR])))
        for text in [self.outputs[roles.ADVISOR]['insight']['text'].replace('10-K.txt', '10-Q.txt'),
                     'Insight: Revenue grew in fiscal 2026.']:
            edited['text'] = text
            self.assertTrue(workflow.insight_errors(edited, self.scopes[roles.ADVISOR]))

    def test_untouched_evidence_and_original_hash_are_protected(self):
        manager = SimpleNamespace(results=self.outputs, supplied=self.scopes)
        findings = {roles.PARTS[4]: workflow.duplicate_insight_errors(manager, roles.ADVISOR)}
        original = bounded.authored(self.outputs[roles.ADVISOR])
        with workflow.installed():
            fields = bounded.feedback_fields(manager, roles.ADVISOR, findings)
            self.assertEqual(set(fields), {'/insight/text', '/insight/evidence_ids'})
            with self.assertRaises(roles.RoleError):
                bounded.apply_edits(original, {'/sections/Investment Recommendation/0/evidence_ids': []}, fields)
            fields['/insight/text']['original_sha256'] = '0'*64
            with self.assertRaises(roles.RoleError):
                bounded.apply_edits(original, {'/insight/text': 'Insight: Changed claim [10-K.txt, line 683].'}, fields)
        self.assertEqual(original, bounded.authored(self.outputs[roles.ADVISOR]))

    def test_adversarial_guidance_period_currency_scale_value_and_qualifier(self):
        block = self.outputs[roles.ADVISOR]['sections'][roles.PARTS[3]][1]
        for old, new in [('Q4 2027', 'Q3 2027'), ('Q4 2027', 'Q4 2026'),
                         ('$950', 'EUR 950'), ('$950', '$951'),
                         ('million', 'billion'), ('about $415', 'at least $415'),
                         ('non\u2011GAAP', 'GAAP')]:
            changed = {**block, 'text': block['text'].replace(old, new)}
            self.assertNotEqual(changed, block)
            with self.subTest(old=old, new=new):
                self.assertTrue(self.check(roles.ADVISOR, changed)['errors'])
        self.assertTrue(self.check(roles.ADVISOR, {**block, 'evidence_ids': []})['errors'])

    def test_fictional_result_headers_boundaries_and_respective_financial_vectors(self):
        source = ('Fiscal 2028 Third Quarter Results:\nRevenue was USD 80 million.\n'
                  'Financial Outlook:\nFiscal 2029 Annual Results:\nRevenue was USD 360 million.')
        rows = {f'text.other.L{i}': {'kind': 'text', 'source_id': '8-K:fiction:other.txt',
                                  'line': i, 'text': line}
                for i, line in enumerate(source.splitlines(), 1)}
        token = evidence.SOURCE_TEXTS.set({'other.txt': source})
        try:
            for line, good, wrong in [(2, 'Q3 2028', 'Q3 2029'), (5, 'fiscal 2029', 'fiscal 2028')]:
                ref = f'text.other.L{line}'
                bundles = evidence.selected_bundles({ref: rows[ref]}, rows)
                amount = '80' if line == 2 else '360'
                self.assertFalse(evidence.validate(f'Revenue was USD {amount} million in {good}.', bundles)['errors'])
                self.assertTrue(evidence.validate(f'Revenue was USD {amount} million in {wrong}.', bundles)['errors'])
        finally:
            evidence.SOURCE_TEXTS.reset(token)
        row = {'kind': 'text', 'source_id': '10-K:fiction:other.txt', 'line': 1,
               'text': 'For fiscal years ended January 31, 2028, 2027, and 2026, revenues were $100, $80, and $60 million, respectively.'}
        bundles = evidence.selected_bundles({'text.other.L1': row})
        self.assertFalse(evidence.validate('Revenue was USD 80 million in fiscal 2027.', bundles)['errors'])
        self.assertTrue(evidence.validate('Revenue was USD 100 million in fiscal 2027.', bundles)['errors'])

    def test_no_legacy_pair_feedback_and_rejected_evidence_changes(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(generation, 'guidance_revision_feedback', side_effect=AssertionError('Legacy v1 feedback invoked')):
            services = type('MissingSource', (course_tests.CorrectionServices,), {'fault': 'missing'})
            result = course_tests.CourseTests().execute(Path(temp), services=services)
            if result.error:
                raise result.error
            request = next(c for c in result.services.model_calls if 'field_feedback' in c['context'])
            self.assertEqual(request['context']['generation_guide']['source_context_contract']['version'], evidence.VERSION)
            self.assertFalse(any('lacks its governing period-heading' in issue
                for f in request['context']['field_feedback'].values() for issue in f['issues']))
            audit = integration.read(result.folder, 'research_analyst_correction_audit.json')
            self.assertEqual(audit['status'], 'accepted')
            self.assertTrue(audit['untouched_sha256'])

    def test_duplicate_detected_before_allowance_and_corrected_once(self):
        self.duplicate_workflow('valid')

    def test_duplicate_correction_wrong_citation_is_rejected(self):
        self.duplicate_workflow('wrong_line')

    def test_duplicate_correction_cannot_override_negative_semantics(self):
        self.duplicate_workflow('semantic')

    def test_supported_numbers_do_not_approve_unsupported_causality(self):
        class Causal(course_tests.CorrectionServices):
            def model(service, url, **kwargs):
                answer = super().model(url, **kwargs)
                request = service.model_calls[-1]
                props = request['expected_output']['properties']
                body = answer.json()
                output = json.loads(body['choices'][0]['message']['content'])
                if 'sections' in props and 'recommendation' not in props and 'calculator_requests' not in props:
                    output['sections'][roles.PARTS[0]][0]['text'] = 'Recurring contracts guarantee future market dominance.'
                elif 'checks' in props and set(props['checks'].get('properties', {})) != set(roles.PARTS):
                    # Fictional independent evaluator rejects the unsupported
                    # causal assertion, not all statements or a fabricated ID.
                    for key, decision in output['checks'].items():
                        checks = json.loads(request['task'].split('Code checks: ', 1)[1])
                        if any(c['id'] == key and 'guarantee future market dominance' in c.get('original', '') for c in checks):
                            decision.update(supported=False, reason='Selected source states recurring contracts, not guaranteed market dominance.')
                body['choices'][0]['message']['content'] = json.dumps(output)
                return integration.response(url, body)
        with tempfile.TemporaryDirectory() as temp:
            result = course_tests.CourseTests().execute(Path(temp), services=Causal)
            self.assertIsNotNone(result.error)
            self.assertFalse((result.folder/'desk_manifest.json').exists())
            decisions = integration.read(result.folder, 'verifier_semantic_results.json')['checks']
            self.assertTrue(any(not d['supported'] for d in decisions.values()))

    def duplicate_workflow(self, scenario):
        class Duplicate(course_tests.CorrectionServices):
            def model(service, url, **kwargs):
                answer = super().model(url, **kwargs)
                request = service.model_calls[-1]
                props, context = request['expected_output']['properties'], request['context']
                body = answer.json()
                output = json.loads(body['choices'][0]['message']['content'])
                if 'recommendation' in props:
                    other = context[roles.FINANCIAL]['insight']
                    output['insight'].update(text=other['text'], evidence_ids=other['evidence_ids'])
                elif 'field_feedback' in context:
                    ref = next(k for k, v in context['supplied_evidence'].items() if v == integration.CLAIM)
                    prefix, line = ref.rsplit('.L', 1)
                    example = next(x for x in context['generation_guide']['citation_examples_not_approved_claims']
                                   if x['evidence_id'].rsplit('.L', 1)[0] == prefix)
                    output = {'/insight/text': f"Insight: {integration.CLAIM} [{example['file']}, line {99999 if scenario == 'wrong_line' else int(line)}].",
                              '/insight/evidence_ids': [ref]}
                body['choices'][0]['message']['content'] = json.dumps(output)
                return integration.response(url, body)
        with tempfile.TemporaryDirectory() as temp:
            result = course_tests.CourseTests().execute(Path(temp), 'semantic' if scenario == 'semantic' else 'valid', services=Duplicate)
            initial = integration.read(result.folder, 'review_initial.json')
            self.assertFalse(initial['checks'][roles.PARTS[4]]['passed'])
            calls = result.services.model_calls
            patch_index = next(i for i, c in enumerate(calls) if 'field_feedback' in c['context'])
            self.assertEqual(patch_index, 4)
            self.assertEqual(sum('field_feedback' in c['context'] for c in calls), 1)
            self.assertIn('/insight/evidence_ids', calls[patch_index]['context']['field_feedback'])
            if scenario == 'valid':
                if result.error:
                    raise result.error
                self.assertEqual(len(calls), 8)
            else:
                self.assertFalse((result.folder/'desk_manifest.json').exists())
                if scenario == 'wrong_line':
                    audit = integration.read(result.folder, 'investment_advisor_correction_audit.json')
                    self.assertEqual(audit['status'], 'rejected')
                    self.assertIn('required_action', audit)
                else:
                    self.assertIsNotNone(result.error)


if __name__ == '__main__':
    unittest.main()
