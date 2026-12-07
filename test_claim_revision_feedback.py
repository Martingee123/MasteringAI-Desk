"""Offline reproduction of the saved GUI rejection; never print model payloads."""

import json
from pathlib import Path
import unittest

from claim_validation import claim_errors
import research_roles as roles
from qualitative_review import QualitativeReviewError, require_review


SAVED_RUN = Path(__file__).resolve().parent / 'runs/desk/NVDA_2026-12-03_00-14-39_235337'


class RevisionFeedbackTests(unittest.TestCase):
    def test_missing_input_paraphrase_explains_the_schema_field_correction(self):
        supplied = {'subject.capex.current': {
            'kind': 'missing_input', 'label': 'Fictional PP&E purchases',
            'reason': 'No aligned fictional PP&E input was selected.'}}
        errors = claim_errors('Free cash flow is uncertain due to missing PP&E inputs.',
                              ['subject.capex.current'], supplied)
        self.assertEqual(errors, [])  # Support is judged by the existing mandatory review.

    def test_repeated_numeric_errors_identify_each_block_in_the_revision(self):
        supplied = {'text.fictional.L1': {'kind': 'text', 'text': 'Fictional reported results.',
                                         'source_id': 'fictional', 'line': 1}}
        result = {'sections': {roles.PARTS[2]: [
            {'text': 'The fictional company reported growth in 2025.', 'evidence_ids': list(supplied)},
            {'text': 'The fictional company described expansion in 2027.', 'evidence_ids': list(supplied)},
        ]}, 'limitations': [], 'calculator_requests': []}
        errors = roles.validate_content(roles.FINANCIAL, result, supplied)[roles.PARTS[2]]
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith('sections["Valuation Insights"][0].text: '))
        self.assertTrue(errors[1].startswith('sections["Valuation Insights"][1].text: '))


@unittest.skipUnless(SAVED_RUN.is_dir(), 'Local saved GUI run is not available in this checkout.')
class SavedGUIFailureTests(unittest.TestCase):
    def test_saved_contract_resolves_only_evidence_justified_flags_without_rewriting(self):
        def load(name):
            return json.loads((SAVED_RUN / name).read_text(encoding='utf-8'))

        records = load('evidence_catalog.json')['evidence']
        scopes = load('role_evidence_scopes.json')
        results = load('role_outputs.json')
        saved_audit = load('strategy_manager_2_input.json')['context']['citation_audit']
        audit = {}
        for role, result in results.items():
            supplied = {key: records[key] for key in scopes[role]}
            audit.update(roles.validate_content(role, result, supplied))
            stem = role.lower().replace(' ', '_')
            # The real second response satisfied its saved response schema;
            # rejection happened at content/review validation, not transport.
            request = load(stem + '_2_input.json')
            roles.validate_shape(load(stem + '_2_output.json'), request['expected_output'])

        self.assertEqual(audit[roles.PARTS[0]], [])
        self.assertEqual(audit[roles.PARTS[1]], [])
        self.assertEqual([len(audit[p]) for p in roles.PARTS], [0, 0, 0, 0, 0])
        self.assertEqual([len(saved_audit[p]) for p in roles.PARTS], [0, 0, 3, 3, 2])
        # The FCF N/A calculation is supplied but not cited by the saved claim.
        financial_block = results[roles.FINANCIAL]['sections'][roles.PARTS[2]][4]
        self.assertNotIn('subject.free_cash_flow', financial_block['evidence_ids'])
        self.assertIn('subject.free_cash_flow', scopes[roles.FINANCIAL])
        self.assertEqual(records['subject.free_cash_flow']['value'], None)
        # No rewritten text, inserted evidence IDs or fabricated passing review.
        self.assertEqual(results, load('role_outputs.json'))
        # Clearing lexical flags is not a new model review and cannot approve this run.
        with self.assertRaises(QualitativeReviewError):
            require_review(load('review_final.json'))


if __name__ == '__main__':
    unittest.main()
