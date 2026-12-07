"""Offline Advisor revision and source-bound fiscal abbreviation regressions."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_team
import research_roles as roles
from claim_validation import financial_numeric_literals
from qualitative_review import QualitativeReviewError, require_review

SAVED = Path(__file__).parent / 'runs/desk/NVDA_2026-12-03_11-49-43_097971'
GUIDANCE = (
    'Preserve already valid claims and evidence IDs; correct only rejected claims unless upstream changes require reconciliation. '
    'During either correction or reconciliation, do not introduce model-authored financial numbers into thesis, reason or section prose; '
    'select eligible deterministic evidence IDs for financial calculations instead.'
)


class FiscalAbbreviationTests(unittest.TestCase):
    def evidence(self, text):
        return {'text.widget.L7': {'kind': 'text', 'source_id': 'widget:10-K.txt', 'line': 7, 'text': text}}

    def test_exact_source_bound_fiscal_abbreviations(self):
        for source, claim in (
            ('Plans in fiscal year 2027.', 'Plans in FY2027.'),
            ('Plans in fiscal 2027.', 'Plans in FY 2027.'),
            ('Plans in FY2027.', 'Plans in fiscal year 2027.'),
            ('Plans in first quarter fiscal year 2027.', 'Plans in first quarter FY2027.'),
        ):
            with self.subTest(source=source, claim=claim):
                self.assertFalse(financial_numeric_literals(claim, self.evidence(source)))

    def test_periods_amounts_rates_and_numeric_forecasts_stay_blocked(self):
        for source, claim in (
            ('Plans in fiscal year 2027.', 'Plans in FY2028.'),
            ('Plans in calendar year 2027.', 'Plans in FY2027.'),
            ('Plans in first quarter fiscal year 2027.', 'Plans in FY2027.'),
            ('Plans in first quarter fiscal year 2027.', 'Plans in second quarter FY2027.'),
            ('Plans in fiscal year 2027.', 'Growth of 65% in FY2027.'),
            ('Plans in fiscal year 2027.', 'Revenue will double to 500 million in FY2027.'),
            ('Plans in fiscal year 2027.', 'Revenue in FY2027 million.'),
            ('Plans in fiscal year 2027.', 'Growth in FY2027%.'),
        ):
            with self.subTest(source=source, claim=claim):
                self.assertTrue(financial_numeric_literals(claim, self.evidence(source)))
        # A supporting record elsewhere in the catalog is not selected evidence.
        self.assertTrue(financial_numeric_literals('Plans in FY2027.', {}))


@unittest.skipUnless(SAVED.is_dir(), 'Local saved Advisor contract unavailable.')
class SavedAdvisorRevisionTests(unittest.TestCase):
    def load(self, name):
        return json.loads((SAVED/name).read_text(encoding='utf-8'))

    def supplied(self, request):
        context = request['context']
        supplied = copy.deepcopy(context['_deterministic_evidence'])
        for value in context.values():
            if isinstance(value, dict):
                supplied.update(copy.deepcopy(value.get('cited_evidence', {})))
        return supplied

    def test_initial_passed_and_revision_retains_only_real_numeric_contract_error(self):
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                stem = f'investment_advisor_{attempt}'
                request, response = self.load(stem+'_input.json'), self.load(stem+'_output.json')
                original = copy.deepcopy(response)
                roles.validate_shape(response, request['expected_output'])
                audit = roles.validate_content(roles.ADVISOR, response, self.supplied(request))
                self.assertEqual(audit[roles.PARTS[3]], [])
                if attempt == 1:
                    self.assertFalse(any(audit.values()))
                    initial = self.load('review_initial.json')['checks']
                    self.assertTrue(initial[roles.PARTS[3]]['passed'])
                    self.assertTrue(initial[roles.PARTS[4]]['passed'])
                else:
                    self.assertEqual(len(audit[roles.PARTS[4]]), 1)
                    self.assertTrue(audit[roles.PARTS[4]][0].startswith('reason: Financial numeric prose'))
                self.assertEqual(response, original)
        # Original Python audit reproduces both observed failures; do not alter
        # or automatically approve the saved Manager decision after this fix.
        saved = self.load('strategy_manager_2_input.json')['context']['citation_audit']
        self.assertTrue(saved[roles.PARTS[3]])
        self.assertTrue(saved[roles.PARTS[4]])
        with self.assertRaises(QualitativeReviewError):
            require_review(self.load('review_final.json'))

    def test_actual_specialist_revision_guidance_and_saved_contracts_no_rewriting(self):
        from test_agent_generation_guide import GenerationGuideTests
        with tempfile.TemporaryDirectory() as temp:
            manager = GenerationGuideTests().manager(Path(temp))
            manager.catalog.records.update(self.load('evidence_catalog.json')['evidence'])
            manager.catalog.sources.update(self.load('evidence_catalog.json')['sources'])
            for attempt in (1, 2):
                stem = f'investment_advisor_{attempt}'
                request, response = self.load(stem+'_input.json'), self.load(stem+'_output.json')
                manager.client.call.return_value = copy.deepcopy(response)
                feedback = None if attempt == 1 else {
                    part: ['Reconcile this part with the revised supported analyst outputs and supplied deterministic evidence.']
                    for part in roles.PARTS if roles.OWNERS[part] == roles.ADVISOR}
                with patch.object(manager, 'advisor_context', return_value=(copy.deepcopy(request['context']), self.supplied(request))):
                    manager.specialist(roles.ADVISOR, feedback)
                _, task, context, schema = manager.client.call.call_args.args
                roles.validate_shape(response, schema)
                self.assertEqual(GUIDANCE in task, attempt == 2)
                for field in ('reason', 'thesis', 'reason_evidence_ids', 'thesis_evidence_ids', 'sections'):
                    self.assertEqual(manager.results[roles.ADVISOR][field], response[field])
                if attempt == 2:
                    self.assertIn('previous_decision', context['revision'][roles.PARTS[4]])
                    self.assertIn('previous', context['revision'][roles.PARTS[3]])
            self.assertEqual(manager.client.call.call_count, 2)


if __name__ == '__main__':
    unittest.main()
