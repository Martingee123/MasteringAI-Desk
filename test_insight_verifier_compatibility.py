"""Fictional Insight paraphrases through the actual independent Verifier.

Semantic answers are fixtures: these tests exercise binding and fail-closed
handling, not claim to measure a live model's judgment accuracy.
"""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from desk_verifier import Verifier, SemanticResponseError


def target_echo(schema, key):
    field = schema['properties']['checks']['properties'][key].get('properties', {}).get('target')
    return {'target': field['enum'][0]} if field else {}


class SemanticFixture:
    def __init__(self, supported=True):
        self.supported = supported
        self.calls = []

    def call(self, role, task, context, schema):
        self.calls.append({'role': role, 'task': task, 'context': copy.deepcopy(context), 'schema': schema})
        return {'checks': {key: {'supported': self.supported,
                                 'reason': 'Fictional independent support judgment.', 'correction': None,
                                 **target_echo(schema, key)}
                           for key in schema['properties']['checks']['required']}}


class InsightVerifierCompatibilityTests(unittest.TestCase):
    source = 'Widget revenue totaled USD 42 million in fiscal 2026.'
    claim = 'Reported Widget revenue amounted to USD 42 million in fiscal 2026.'

    def run_insight(self, claim=None, *, source=None, filename='10-K.txt', line=1, supported=True):
        client = SemanticFixture(supported)
        insight = f'Insight: {claim or self.claim} [{filename}, line {line}]'
        original = 'Filings read: 10-K.txt\n\n# Fictional report\n\n' + insight + '\n'
        sources = {'compiled_report': original, 'saved_filing_texts': {'10-K.txt': source or self.source},
                   'saved_facts': {}}
        verifier = Verifier(client)
        with tempfile.TemporaryDirectory() as temp:
            path = verifier.run(sources, Path(temp))
            report = path.read_text(encoding='utf-8')
            code_checks = json.loads((Path(temp) / 'verifier_code_checks.json').read_text(encoding='utf-8'))
        self.assertEqual(sources['compiled_report'], original)
        return verifier.checks, client.calls, report, code_checks

    def test_supported_paraphrase_passes_only_after_independent_semantic_support(self):
        checks, calls, report, _ = self.run_insight()
        self.assertTrue(checks)
        self.assertTrue(all(c['mark'] == 'correct' for c in checks))
        self.assertEqual(len(calls), 1)
        self.assertIn(self.claim, calls[0]['task'])
        self.assertIn(self.source, calls[0]['context']['saved_filing_texts']['10-K.txt'])
        self.assertIn('Insight: ' + self.claim, report)

    def test_real_citation_never_overrides_negative_semantic_support(self):
        claims = (self.claim.replace('revenue', 'profit'),
                  self.claim.replace('USD', 'EUR'),
                  self.claim.replace('million', 'billion'),
                  self.claim.replace('2026', '2025'),
                  'The strategy caused Widget revenue of USD 42 million in fiscal 2026.')
        for claim in claims:
            with self.subTest(claim=claim):
                checks, calls, report, _ = self.run_insight(claim, supported=False)
                self.assertTrue(calls)
                self.assertTrue(any(c['mark'] != 'correct' for c in checks))
                self.assertNotIn('Insight: ' + claim, report)

    def test_fabricated_number_cannot_pass_even_with_positive_semantic_answer(self):
        checks, _, _, _ = self.run_insight(self.claim.replace('42', '43'))
        self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_invented_filename_or_line_never_borrows_a_real_number_elsewhere(self):
        for changes in ({'filename': 'invented.txt'}, {'line': 99},
                        {'source': 'Unrelated revenue was USD 7 million.\n' + self.source, 'line': 1}):
            with self.subTest(changes=changes):
                try:
                    checks, _, _, _ = self.run_insight(**changes)
                except SemanticResponseError:
                    continue  # Unresolvable required evidence is also fail-closed.
                self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_non_numeric_paraphrase_still_requires_independent_semantic_judgment(self):
        source = 'Supply constraints may delay Widget production.'
        claim = 'Supply constraints will stop Widget production.'
        checks, calls, _, _ = self.run_insight(claim, source=source, supported=False)
        self.assertTrue(calls)
        self.assertTrue(checks)
        self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_exact_quote_path_retains_its_existing_checks(self):
        checks, calls, report, _ = self.run_insight(self.source)
        self.assertTrue(all(c['mark'] == 'correct' for c in checks))
        self.assertEqual(len(calls), 1)
        self.assertIn('Insight: ' + self.source, report)

    def test_documented_product_identifier_and_year_keep_semantic_review(self):
        source = 'The X20 product required an export license in fiscal 2026.'
        claim = 'An export license was required for X20 during fiscal 2026.'
        checks, calls, _, _ = self.run_insight(claim, source=source)
        self.assertTrue(checks)
        self.assertTrue(all(c['mark'] == 'correct' for c in checks))
        self.assertEqual(len(calls), 1)
        self.assertIn(claim, calls[0]['task'])

    def test_duplicate_rows_do_not_borrow_another_period_or_currency_context(self):
        source = ('## Fiscal 2026\nYear ended December 31, 2026\n(in USD millions)\nRevenue | 42\n'
                  '## Fiscal 2027\nYear ended December 31, 2027\n(in EUR millions)\nRevenue | 42')
        checks, calls, _, _ = self.run_insight('Reported revenue amounted to USD 42 million in fiscal 2026.', source=source, line=4)
        self.assertTrue(all(c['mark'] == 'correct' for c in checks))
        selected = calls[0]['context']['saved_filing_texts']['10-K.txt']
        self.assertIn('L4: Revenue | 42', selected)
        self.assertIn('USD', selected)
        self.assertNotIn('EUR', selected)
        self.assertNotIn('L8:', selected)
        checks, _, _, _ = self.run_insight('Reported revenue amounted to USD 42 million in fiscal 2027.', source=source, line=4)
        self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_missing_semantic_answers_cannot_publish_a_verified_paraphrase(self):
        class MissingAnswers:
            def call(self, *_args):
                return {'checks': {}}
        source = {'compiled_report': 'Filings read: 10-K.txt\n\nInsight: ' + self.claim + ' [10-K.txt, line 1]\n',
                  'saved_filing_texts': {'10-K.txt': self.source}, 'saved_facts': {}}
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(SemanticResponseError):
                Verifier(MissingAnswers()).run(source, Path(temp))
            self.assertFalse((Path(temp) / 'verified_report.md').exists())

    def test_paraphrase_binding_survives_saved_replay_numeric_hook_and_continuation(self):
        import one_desk
        import verify_spinoff_worksheet as numeric
        from desk_continuation import validate_verification
        from desk_verifier import load_verifier_sources
        from live_run import reference
        from test_review_responsibilities import with_notes

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            instructions = (Path(__file__).parent / 'roles/verifier.txt').read_text(encoding='utf-8')
            files = {'compiled_report.md': 'Filings read: 10-K.txt\n\nInsight: ' + self.claim + ' [10-K.txt, line 1]\n',
                     '10-K.txt': self.source, 'facts.json': '{}', 'view.json': '{}',
                     'verifier_persona.txt': instructions, 'review_final.json': json.dumps(with_notes())}
            for name, value in files.items():
                (folder / name).write_text(value, encoding='utf-8')

            class SavedSemantics(SemanticFixture):
                def call(self, role, task, context, schema):
                    answer = super().call(role, task, context, schema)
                    saved = {'input': {'task': task, 'context': context, 'expected_output': schema},
                             'output': answer, 'instructions': {'instructions': instructions}}
                    for suffix, value in saved.items():
                        (folder / f'verifier_{len(self.calls)}_{suffix}.json').write_text(json.dumps(value), encoding='utf-8')
                    return answer

            path = Verifier(SavedSemantics()).run(load_verifier_sources(folder), folder)
            reference(folder, 'verified_report', path)
            original = path.read_bytes()
            one_desk.verify_team(folder)
            numeric.verify(path)
            proof = validate_verification(folder)
            self.assertIn('review_final.json', proof['artifacts'])
            self.assertEqual(path.read_bytes(), original)
            checks = json.loads((folder / 'verifier_code_checks.json').read_text(encoding='utf-8'))
            self.assertTrue(any(c.get('source_binding', {}).get('insight') == {'file': '10-K.txt', 'line': 1}
                                for c in checks))


if __name__ == '__main__':
    unittest.main()
