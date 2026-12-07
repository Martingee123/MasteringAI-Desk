"""Claim-local v2 matching and review consistency, with no saved verdict edits."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import course_evidence as evidence
import course_workflow as workflow
import research_roles as roles
import test_course_workflow as production
import test_one_desk_end_to_end as integration

ROOT = Path(__file__).parent
SAVED = ROOT/'runs/desk/VEEV_2026-12-05_12-24-17_019560'


class ClaimLocalTests(unittest.TestCase):
    def setUp(self):
        self.read = lambda n: json.loads((SAVED/n).read_text(encoding='utf-8'))
        catalog = self.read('evidence_catalog.json')['evidence']
        self.scope = {k: catalog[k] for k in self.read('role_evidence_scopes.json')[roles.RESEARCH]}
        self.block = self.read('research_analyst_1_output.json')['sections'][roles.PARTS[1]][0]
        token = evidence.SOURCE_TEXTS.set({p.name: p.read_text(encoding='utf-8') for p in SAVED.glob('*.txt')})
        self.addCleanup(evidence.SOURCE_TEXTS.reset, token)

    def check(self, block):
        return evidence.validate(block['text'], evidence.selected_bundles(
            {k: self.scope[k] for k in block['evidence_ids']}, self.scope))

    def test_exact_saved_paragraph_and_rejected_patch_now_match_with_original_offsets(self):
        patch_response = self.read('research_analyst_2_output.json')
        corrected = {'text': patch_response['/sections/Market Positioning and Growth Outlook/0/text'],
                     'evidence_ids': patch_response['/sections/Market Positioning and Growth Outlook/0/evidence_ids']}
        for block in (self.block, corrected):
            original = copy.deepcopy(block)
            result = self.check(block)
            self.assertEqual(result['errors'], [])
            self.assertEqual(len(result['claims']), 3)
            for target in result['targets']:
                self.assertEqual(block['text'][target['start']:target['end']], target['text'])
                if target.get('proof'):
                    proof = target['proof']
                    start, end = proof['source_span']
                    self.assertEqual(self.scope[proof['source_id']]['text'][start:end], target['text'])
                    phrase = proof['meaning'].get('phrase')
                    if phrase:
                        self.assertEqual(block['text'][phrase['start']:phrase['end']], phrase['text'])
            count = next(t for t in result['targets'] if t['text'] == '28')
            self.assertEqual(count['kind'], 'operational_count')
            self.assertIsNone(count['proof']['meaning']['measure'])
            self.assertFalse(result['semantic_approval'])
            self.assertEqual(block, original)
        # These are preserved historical decisions, never converted to approval.
        self.assertEqual(self.read('research_analyst_correction_audit.json')['status'], 'rejected')
        self.assertFalse(self.read('review_final.json')['checks'][roles.PARTS[1]]['passed'])

    def test_currency_scale_value_period_and_selection_adversaries(self):
        for old, new in [('Q4', 'Q2'), ('fiscal 2027', 'fiscal 2028'),
                         ('$950', 'EUR 950'), ('953.4', '954.4'),
                         ('953\u202fmillion', '953\u202fbillion'), ('28 new', '29 new'),
                         ('top\u201120', 'top\u201121')]:
            changed = {**self.block, 'text': self.block['text'].replace(old, new)}
            with self.subTest(old=old):
                self.assertNotEqual(changed['text'], self.block['text'])
                self.assertTrue(self.check(changed)['errors'])
        changed = {**self.block, 'evidence_ids': [k for k in self.block['evidence_ids'] if not k.endswith('.L27')]}
        self.assertTrue(self.check(changed)['errors'])
        with self.assertRaises(KeyError):
            self.check({**self.block, 'evidence_ids': ['text.invented.L1']})
        insight = copy.deepcopy(self.read('research_analyst_1_output.json')['insight'])
        insight['text'] = insight['text'].replace('line 19', 'line 23')
        self.assertTrue(workflow.insight_errors(insight, self.scope))

    def test_fictional_metric_isolation_qualified_counts_and_ambiguous_periods(self):
        def check(claim, source):
            row = {'kind': 'text', 'source_id': '8-K:fiction:other.txt', 'line': 1, 'text': source}
            return evidence.validate(claim, evidence.selected_bundles({'text.other.L1': row}))
        source = 'Revenue was $80M. We added 28 new Atlas CRM customers, including top 20 biopharmas.'
        good = 'Revenue was USD 80 million. We added 28 new Atlas CRM customers, including top-20 biopharmas.'
        self.assertFalse(check(good, source)['errors'])
        self.assertTrue(check(good.replace('28', '29'), source)['errors'])
        self.assertTrue(check('We serve 200 customers.', 'We serve more than 200 customers.')['errors'])
        self.assertFalse(check('We added more than 28 new Atlas CRM customers.',
                               'We added more than 28 new Atlas CRM customers.')['errors'])
        self.assertTrue(check('We added 28 new Atlas CRM customers.',
                              'We added more than 28 new Atlas CRM customers.')['errors'])
        self.assertTrue(check('Q3 revenue was $80 million and Q4 revenue was $90 million.',
                              'Q3 revenue was $80 million and Q4 revenue was $90 million.')['errors'])
        source = 'Q3 2028 revenue was $80M. Q4 2028 revenue guidance is $90M.'
        good = 'Q3 2028 revenue was USD 80 million. Q4 2028 revenue guidance is USD 90 million.'
        self.assertFalse(check(good, source)['errors'])
        self.assertTrue(check(good.replace('USD 90', 'USD 80'), source)['errors'])

    def test_source_selection_guidance_same_schema_and_initial_revision_pack(self):
        class Inspect(production.CorrectionServices):
            fault = 'missing'
            def model(service, url, **kwargs):
                envelope = json.loads(kwargs['json']['messages'][1]['content'])
                context = envelope['context']
                if 'generation_guide' in context:
                    guide = context['generation_guide']
                    self.assertIn('records FIRST for each factual claim', guide['evidence_first'])
                    self.assertIn('do not add a planning field', guide['evidence_first'])
                    self.assertIn('evidence_pack', guide)
                if 'required_parts' in context:
                    self.assertTrue(context['claim_review_inventory'])
                    self.assertIn('Report all detected material issues together', context['complete_review_rule'])
                return super().model(url, **kwargs)
        with tempfile.TemporaryDirectory() as temp, patch.object(integration, 'TICKER', 'ORBX'):
            result = production.CourseTests().execute(Path(temp), services=Inspect)
            if result.error:
                raise result.error
            manifest = integration.read(result.folder, 'desk_manifest.json')
            self.assertEqual(manifest['status'], 'completed')
            self.assertIn('review_consistency.json', manifest['evidence'])
            self.assertEqual(len(result.services.model_calls), 8)

    def test_saved_late_manager_findings_recorded_never_waived(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = SimpleNamespace(output=Path(temp), results=self.read('role_outputs.json'))
            before = self.read('review_initial.json')
            after = self.read('review_final.json')
            original = copy.deepcopy(after)
            inventory = workflow.review_claims(manager)
            workflow.record_review_consistency(manager, before, inventory)
            workflow.record_review_consistency(manager, after, inventory)
            record = json.loads((Path(temp)/'review_consistency.json').read_text())
            changes = record['reviews'][1]['unchanged_claim_judgment_changes']
            self.assertTrue(any(c['field'] == '/insight/text' and c['role'] == roles.RESEARCH for c in changes))
            self.assertTrue(any(c['section'] == roles.PARTS[3] for c in changes))
            self.assertTrue(all(c['selection_unchanged'] for c in changes))
            self.assertFalse(record['approval_override'])
            self.assertEqual(after, original)
            from qualitative_review import require_review, QualitativeReviewError
            with self.assertRaises(QualitativeReviewError):
                require_review(after)

    def test_quoted_insight_finding_combines_with_numeric_field_feedback(self):
        results = self.read('role_outputs.json')
        manager = SimpleNamespace(results=results, supplied={roles.RESEARCH: self.scope})
        failures = {roles.PARTS[1]: self.read('review_final.json')['checks'][roles.PARTS[1]]['issues']}
        with workflow.installed():
            import fresh_coordinator as bounded
            fields = bounded.feedback_fields(manager, roles.RESEARCH, failures)
        self.assertEqual(set(fields), {'/insight/text', '/insight/evidence_ids',
            '/sections/Market Positioning and Growth Outlook/0/text',
            '/sections/Market Positioning and Growth Outlook/0/evidence_ids'})
        self.assertIn('accelerated adoption', ' '.join(fields['/insight/text']['issues']))

    def test_negative_semantics_for_acceleration_share_and_forecast_still_block(self):
        from desk_verifier import require_verified_completion
        from course_evidence import Verifier
        insight = self.read('research_analyst_1_output.json')['insight']
        selected = {k: self.scope[k] for k in insight['evidence_ids']}
        entry = {'evidence': evidence.selected_bundles(selected, self.scope)}
        verifier = Verifier(None)
        row = verifier.authored_check(insight['text'], entry, {}, 'fictional-check')[0]
        self.assertTrue(row['semantic'])
        self.assertIn('accelerated adoption', row['source_binding']['statement'])
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for claim in ('accelerated adoption', 'capture further market share', 'expects continued acceleration'):
                (folder/'verification_marks.json').write_text(json.dumps([{'mark': 'unsupported'}]))
                (folder/'verifier_semantic_results.json').write_text(json.dumps({'complete': True,
                    'checks': {'fictional': {'supported': False, 'reason': claim+' lacks selected support'}}}))
                with self.subTest(claim=claim), self.assertRaises(ValueError):
                    require_verified_completion(folder)

    def test_unsupported_interpretations_reach_independent_review_and_cannot_complete(self):
        for statement in ('Customer adoption accelerated without supporting comparison.',
                          'Recurring contracts establish future market-share gains.',
                          'Management expects continued acceleration with certainty.'):
            class Reject(production.CorrectionServices):
                def model(service, url, **kwargs):
                    answer = super().model(url, **kwargs)
                    request = service.model_calls[-1]
                    props = request['expected_output']['properties']
                    body = answer.json()
                    output = json.loads(body['choices'][0]['message']['content'])
                    if 'sections' in props and 'recommendation' not in props and 'calculator_requests' not in props:
                        output['sections'][roles.PARTS[0]][0]['text'] = statement
                    elif 'checks' in props and set(props['checks'].get('properties', {})) != set(roles.PARTS):
                        checks = json.loads(request['task'].split('Code checks: ', 1)[1])
                        for check in checks:
                            if statement in check.get('original', ''):
                                output['checks'][check['id']].update(supported=False,
                                    reason='Fictional source states recurring service, not the asserted acceleration, market-share gain or certainty.')
                    body['choices'][0]['message']['content'] = json.dumps(output)
                    return integration.response(url, body)
            with self.subTest(statement=statement), tempfile.TemporaryDirectory() as temp:
                result = production.CourseTests().execute(Path(temp), services=Reject)
                self.assertIsNotNone(result.error)
                self.assertFalse((result.folder/'desk_manifest.json').exists())
                checks = integration.read(result.folder, 'verifier_code_checks.json')
                check = next(c for c in checks if statement in c.get('original', ''))
                self.assertEqual(check['check_kind'], 'authored_claim')
                self.assertTrue(check['semantic'])
                decisions = integration.read(result.folder, 'verifier_semantic_results.json')['checks']
                self.assertFalse(decisions[check['id']]['supported'])


if __name__ == '__main__':
    unittest.main()
