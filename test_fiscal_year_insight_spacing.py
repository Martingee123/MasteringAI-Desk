"""Fictional adversarial cases and read-only replay of the four-finding run."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from claim_validation import financial_numeric_literals
from insight_contract import insight_errors, role_sections, role_insight_audit, opening_paragraph
from qualitative_review import require_review, QualitativeReviewError
import research_roles as roles

SAVED = Path(__file__).parent / 'runs/desk/NVDA_2026-12-03_11-23-10_031429'


class FiscalYearAndSpacingTests(unittest.TestCase):
    def evidence(self, text='Widget revenue increased in fiscal year 2026.'):
        return {'text.fictional.L7': {'kind': 'text', 'source_id': 'fictional:10-K.txt', 'line': 7, 'text': text}}

    def test_only_equivalent_documented_fiscal_year_spellings_are_exempt(self):
        for source, claim in (
            ('Widget results in fiscal year 2026.', 'Widget results in fiscal 2026.'),
            ('Widget results in fiscal 2026.', 'Widget results in fiscal year 2026.'),
            ('Widget results in first quarter fiscal year 2026.', 'Widget results in first quarter fiscal 2026.'),
        ):
            with self.subTest(source=source, claim=claim):
                self.assertFalse(financial_numeric_literals(claim, self.evidence(source)))

    def test_invented_year_other_periods_and_real_financial_numbers_stay_blocked(self):
        cases = (
            ('fiscal year 2026', 'Results in fiscal 2027.'),
            ('fiscal year 2026', 'Results in calendar 2026.'),
            ('January 2026', 'Results in fiscal 2026.'),
            ('first quarter fiscal year 2026', 'Results in second quarter fiscal 2026.'),
            ('first quarter fiscal year 2026', 'Results in fiscal 2026.'),
            ('fiscal year 2026', 'Growth was 99% in fiscal 2026.'),
            ('fiscal year 2026', 'Revenue was USD 2026.'),
            ('fiscal year 2026', 'Revenue in fiscal 2026 million.'),
            ('fiscal year 2026', 'Revenue in fiscal 2026 USD.'),
            ('fiscal year 2026', 'Growth in fiscal 2026%.'),
            ('fiscal year 2026', 'Results in January 2026.'),
        )
        for source, claim in cases:
            with self.subTest(source=source, claim=claim):
                self.assertTrue(financial_numeric_literals(claim, self.evidence(source)))
        self.assertTrue(financial_numeric_literals('Results in fiscal 2026.', {}))

    def test_both_citation_separators_preserve_the_original_text(self):
        for separator in ('', ' '):
            block = {'text': 'Insight: Widget revenue increased in fiscal 2026.' + separator + '[10-K.txt, line 7].',
                     'evidence_ids': ['text.fictional.L7']}
            original = copy.deepcopy(block)
            self.assertEqual(insight_errors(block, self.evidence()), [])
            self.assertEqual(block, original)

    def test_citation_scope_identity_duplicates_and_numbers_stay_strict(self):
        for suffix in ('[invented.txt, line 7].', '[10-K.txt, line 8].', '[10-K.txt, line L7].',
                       '[10-K.txt, line 7]. Another claim.', '[10-K.txt, line 7][10-K.txt, line 7].',
                       '[10-K.txt, line 7]..'):
            with self.subTest(suffix=suffix):
                self.assertTrue(insight_errors({'text': 'Insight: Widget revenue increased.' + suffix,
                    'evidence_ids': ['text.fictional.L7']}, self.evidence()))
        for refs, claim in ((['invented'], 'Widget revenue increased.'),
                            (['text.fictional.L7'] * 2, 'Widget revenue increased.'),
                            (['text.fictional.L7'], 'Widget revenue increased by 99%.')):
            self.assertTrue(insight_errors({'text': 'Insight: ' + claim + '[10-K.txt, line 7].', 'evidence_ids': refs}, self.evidence()))
        duplicate = {'sections': {roles.PARTS[1]: [{'text': 'Insight: Widget revenue increased.[10-K.txt, line 7].',
            'evidence_ids': ['text.fictional.L7']}]}, 'insight': {'part': roles.PARTS[1],
            'text': 'Insight: Widget revenue increased.[10-K.txt, line 7].', 'evidence_ids': ['text.fictional.L7']}}
        errors, _ = role_insight_audit(role_sections(duplicate), self.evidence(), {'text': 'Unrelated opening.'}, roles.PARTS[1])
        self.assertTrue(any('exactly one' in error for values in errors.values() for error in values))

    def test_no_space_insight_still_requires_independent_semantic_approval(self):
        from desk_verifier import Verifier
        from test_insight_verifier_compatibility import SemanticFixture
        source = '\n' * 6 + 'Widget revenue increased in fiscal year 2026.'
        report = 'Filings read: 10-K.txt\n\nInsight: Widget revenue rose in fiscal 2026.[10-K.txt, line 7].\n'
        sources = {'compiled_report': report, 'saved_filing_texts': {'10-K.txt': source}, 'saved_facts': {}}
        for supported in (True, False):
            client, verifier = SemanticFixture(supported), None
            with self.subTest(supported=supported), tempfile.TemporaryDirectory() as temp:
                verifier = Verifier(client)
                verifier.run(sources, Path(temp))
                self.assertTrue(client.calls)
                self.assertEqual(all(c['mark'] == 'correct' for c in verifier.checks), supported)
                self.assertTrue(verifier.checks)
                self.assertEqual(sources['compiled_report'], report)


@unittest.skipUnless(SAVED.is_dir(), 'Local saved NVIDIA contract unavailable.')
class SavedFourFindingReplayTests(unittest.TestCase):
    def load(self, name):
        return json.loads((SAVED/name).read_text(encoding='utf-8'))

    def test_original_initial_and_revised_contracts_have_no_reproduced_deterministic_findings(self):
        catalog = self.load('evidence_catalog.json')['evidence']
        opening = opening_paragraph((SAVED/'earnings_release.txt').read_text(encoding='utf-8'))
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
            for attempt in (1, 2):
                with self.subTest(role=role, attempt=attempt):
                    stem = role.lower().replace(' ', '_') + '_' + str(attempt)
                    request, result = self.load(stem+'_input.json'), self.load(stem+'_output.json')
                    original = copy.deepcopy(result)
                    context = request['context']
                    if role != roles.ADVISOR:
                        supplied = {k: catalog[k] for k in set(context['evidence']) | set(context.get('limitations', {}))}
                    else:
                        supplied = {}
                        for value in context.values():
                            if isinstance(value, dict):
                                supplied.update(value.get('cited_evidence', {}))
                        supplied.update({k: catalog.get(k, v) for k, v in context['_deterministic_evidence'].items()})
                    roles.validate_shape(result, request['expected_output'])
                    self.assertFalse(any(roles.validate_content(role, result, supplied).values()))
                    errors, _ = role_insight_audit(role_sections(result), supplied, opening, result['insight']['part'])
                    self.assertFalse(any(errors.values()))
                    self.assertEqual(original, result)

    def test_saved_four_findings_and_manager_verdict_are_preserved_not_approved(self):
        review = self.load('review_final.json')
        self.assertEqual(sum(len(check['issues']) for check in review['checks'].values()), 4)
        with self.assertRaises(QualitativeReviewError):
            require_review(review)


if __name__ == '__main__':
    unittest.main()
