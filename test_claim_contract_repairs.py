"""Fictional positive and adversarial cases for evidence-bound prose exceptions."""
import copy
import unittest

from claim_validation import claim_errors


def evidence():
    return {
        'subject.capex.current': {'kind': 'missing_input', 'concept': 'capex',
            'label': 'PP&E purchases', 'reason': 'No aligned PP&E input was selected.',
            'required_for': ['Financial Analyst', 'Investment Advisor']},
        'subject.cash_from_operations.current': {'kind': 'xbrl_fact', 'val': 100, 'unit': 'USD',
            'accn': '0000000001-26-000001', 'tag': 'us-gaap:NetCashProvidedByUsedInOperatingActivities',
            'form': '10-K', 'end': '2026-01-01', 'filing_url': 'https://www.sec.gov/fictional'},
        'subject.free_cash_flow': {'kind': 'calculation', 'value': None, 'unit': 'USD',
            'inputs': ['subject.cash_from_operations.current', 'subject.capex.current'],
            'references': ['subject.cash_from_operations.current', 'subject.capex.current'],
            'definition': 'Operating cash flow minus PP&E purchases.',
            'arithmetic': '100 - N/A', 'reason': 'Missing aligned PP&E input.'},
        'missing.peer_data': {'kind': 'limitation', 'item': 'peer_data', 'status': 'not_supplied',
            'statement': 'No peer data was supplied for this run.',
            'required_for': ['Investment Advisor']},
        'text.fictional.L1': {'kind': 'text', 'source_id': 'fictional', 'line': 1,
            'text': 'In April 2025, exports of our X20 product required a license.'},
        'text.fictional.L2': {'kind': 'text', 'source_id': 'fictional', 'line': 2,
            'text': 'Supply constraints may cause delays in production in fiscal 2027.'},
    }


class ClaimContractRepairTests(unittest.TestCase):
    def reject_semantic_claim(self, text):
        from test_agent_evidence_discipline import AgentEvidenceDisciplineTests
        AgentEvidenceDisciplineTests()._assert_semantic_rejection(text)

    def test_supported_missing_input_explanations_do_not_require_templates(self):
        refs = ['subject.capex.current']
        for text in ('No aligned PP&E input was selected, so free cash flow is not calculated.',
                     'The cash-flow calculation is unavailable because the CapEx input is absent.'):
            self.assertEqual(claim_errors(text, refs, evidence()), [])
        self.assertTrue(claim_errors('Free cash flow cannot be computed.', [], evidence()))

    def test_unavailable_inputs_do_not_authorize_positive_or_issuer_absence_conclusions(self):
        for text in ('Free cash flow is strong.', 'The issuer does not disclose capital expenditures.',
                     'Missing CapEx guarantees that buying the shares is profitable.'):
            self.reject_semantic_claim(text)

    def test_supported_risk_and_outlook_paraphrases_are_not_lexically_rejected(self):
        supplied = evidence()
        for text in ('Supply constraints could delay production in fiscal 2027.',
                     'In fiscal 2027, production may be delayed by supply constraints.'):
            self.assertEqual(claim_errors(text, ['text.fictional.L2'], supplied), [])

    def test_changed_subject_modality_and_outcomes_remain_semantic_review_failures(self):
        for text in ('Supply constraints will cause production delays.',
                     'Product demand causes losses.', 'Revenue will double in fiscal 2027.'):
            self.reject_semantic_claim(text)

    def test_neutral_recommendation_explanations_are_not_fixed_strings(self):
        refs = ['missing.peer_data', 'subject.capex.current']
        text = 'Recommendation: Hold - missing peer benchmarks and unavailable CapEx limit conviction.'
        self.assertEqual(claim_errors(text, refs, evidence(), recommendation='Hold'), [])
        self.reject_semantic_claim('Buy because missing inputs establish fair value.')

    def test_invalid_numeric_records_still_fail(self):
        supplied = evidence()
        supplied['subject.free_cash_flow']['value'] = 50
        self.assertTrue(claim_errors('The calculation supports the view.', ['subject.free_cash_flow'], supplied))

    def test_supported_event_year_and_product_identifier(self):
        supplied = evidence()
        self.assertEqual(claim_errors(
            'In April\u202f2025, the X20 product required an export license.', ['text.fictional.L1'], supplied), [])
        for claim in ('In April 2026, the X20 product required an export license.',
                      'In April 2025, the X30 product required an export license.',
                      'In April 2025, the X20 product increased revenue 20%.'):
            with self.subTest(claim=claim):
                self.assertTrue(claim_errors(claim, ['text.fictional.L1'], supplied))

    def test_context_year_is_bound_to_this_claims_cited_source(self):
        supplied = evidence()
        self.assertTrue(claim_errors('In April 2025, a license was required.', ['text.fictional.L2'], supplied))
        self.assertTrue(claim_errors('Revenue grew 2025%.', ['text.fictional.L1'], supplied))
        self.assertTrue(claim_errors('The company earned USD2025.', ['text.fictional.L1'], supplied))
        self.assertTrue(claim_errors('The X20 product reported X20% growth.', ['text.fictional.L1'], supplied))
        self.assertTrue(claim_errors('The X20 product earned $X20.', ['text.fictional.L1'], supplied))

    def test_fiscal_year_does_not_authorize_financial_forecasts_or_rates(self):
        supplied = evidence()
        self.assertEqual(claim_errors('The filing discusses supply constraints in fiscal\u202f2027.',
                                      ['text.fictional.L2'], supplied), [])
        for claim in ('Revenue will grow 30% in fiscal 2027.',
                      'Revenue grew fiscal 2027%.',
                      'Revenue was fiscal 2027 dollars.',
                      'The filing discusses supply constraints in fiscal 2028.',
                      'The company reported revenue of 2027 dollars.'):
            with self.subTest(claim=claim):
                self.assertTrue(claim_errors(claim, ['text.fictional.L2'], supplied))

if __name__ == '__main__':
    unittest.main()
