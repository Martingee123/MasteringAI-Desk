"""Source-bound fiscal-year-ending equivalence; no semantic auto-approval."""
import copy
import json
from pathlib import Path
import unittest

from claim_validation import claim_errors, financial_numeric_literals


class FiscalYearEndingTests(unittest.TestCase):
    def evidence(self, text):
        return {'text.fictional.L7': {'kind': 'text', 'source_id': 'fictional:release.txt',
                                     'line': 7, 'text': text}}

    def test_supported_fiscal_year_ending(self):
        for label in ('FY2027', 'FY 2027', 'fiscal 2027', 'fiscal year 2027'):
            with self.subTest(label=label):
                source = self.evidence('Guidance for its fiscal year ending January 31, 2027 follows.')
                original = copy.deepcopy(source)
                self.assertFalse(financial_numeric_literals('Outlook covers ' + label + '.', source))
                self.assertEqual(source, original)

    def test_wrong_year_period_values_and_ambiguous_context_stay_blocked(self):
        cases = (
            ('fiscal year ending January 31, 2027', 'Outlook for FY2028.'),
            ('calendar year ending January 31, 2027', 'Outlook for FY2027.'),
            ('quarter ending January 31, 2027', 'Outlook for FY2027.'),
            ('first quarter of fiscal year ending January 31, 2027', 'Outlook for FY2027.'),
            ('first quarter of the fiscal year ending January 31, 2027', 'Outlook for second quarter FY2027.'),
            ('Q1 of fiscal year ending January 31, 2027', 'Outlook for FY2027.'),
            ('fiscal year ending February 30, 2027', 'Outlook for FY2027.'),
            ('FY2026 is the fiscal year ending January 31, 2027', 'Outlook for FY2027.'),
            ('fiscal year ending January 31, 2027', 'Revenue will reach USD 999 million in FY2027.'),
            ('fiscal year ending January 31, 2027', 'Growth of 50% in FY2027.'),
            ('fiscal year ending January 31, 2027', 'Revenue in FY2027 million.'),
            ('fiscal year ending January 31, 2027', 'Growth in FY2027%.'),
            ('fiscal year ending January 31, 2027', 'Year ending January 31, 2028 is FY2027.'),
        )
        for source, claim in cases:
            with self.subTest(source=source, claim=claim):
                self.assertTrue(financial_numeric_literals(claim, self.evidence(source)))
        self.assertTrue(financial_numeric_literals('Outlook for FY2027.', {}))

    def test_matching_quarter_is_not_broadened_to_another_period(self):
        source = self.evidence('Plans for first quarter of fiscal year ending January 31, 2027.')
        self.assertFalse(financial_numeric_literals('Plans for first quarter FY2027.', source))
        self.assertTrue(financial_numeric_literals('Plans for second quarter FY2027.', source))

    def test_source_support_does_not_automatically_approve_claim_meaning(self):
        source = self.evidence('Guidance for fiscal year ending January 31, 2027.')
        # This function checks numeric context only. Existing Manager and
        # independent semantic verification must still judge causal meaning.
        self.assertTrue(financial_numeric_literals('Sales will rise 90% in FY2027.', source))
        self.assertTrue(claim_errors('Plans for FY2027.', ['invented'], source))

    def test_saved_veev_claim_and_selected_record_only(self):
        folder = Path(__file__).parent / 'runs/desk/VEEV_2026-12-04_11-46-19_369333'
        if not folder.is_dir():
            self.skipTest('Optional read-only saved VEEV contract unavailable')
        read = lambda n: json.loads((folder/n).read_text(encoding='utf-8'))
        rows = read('evidence_catalog.json')['evidence']
        response = read('research_analyst_2_output.json')
        block = response['sections']['Market Positioning and Growth Outlook'][2]
        before = copy.deepcopy(block)
        self.assertEqual(claim_errors(block['text'], block['evidence_ids'], rows), [])
        self.assertEqual(block, before)
        without_period = [key for key in block['evidence_ids'] if key != 'text.02c4973a1307.L30']
        self.assertIn('Financial numeric prose must be rendered from deterministic evidence, not authored by the model.',
                      claim_errors(block['text'], without_period, rows))


if __name__ == '__main__':
    unittest.main()
