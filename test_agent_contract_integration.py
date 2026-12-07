"""Offline reproductions of the 14-finding saved contract; no saved writes."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import research_roles as roles
from insight_contract import (insight_errors, role_sections, role_insight_audit,
                              opening_paragraph, parse_insight)
from qualitative_review import require_review, QualitativeReviewError

SAVED = Path(__file__).parent / 'runs/desk/NVDA_2026-12-03_11-06-01_490350'


def fictional():
    key = 'text.fictional.L7'
    supplied = {key: {'kind': 'text', 'source_id': 'fictional:10-K.txt', 'line': 7,
                      'text': 'Supply constraints may delay Widget production.'}}
    result = {'sections': {roles.PARTS[0]: [], roles.PARTS[1]: []}, 'limitations': [],
              'insight': {'part': roles.PARTS[1], 'evidence_ids': [key],
                          'text': 'Insight: Widget production may face supply delays. [10-K.txt, line 7].'}}
    return supplied, result


class InsightContractIntegrationTests(unittest.TestCase):
    def test_dedicated_field_accepts_terminal_punctuation_without_rewriting(self):
        supplied, result = fictional()
        original = copy.deepcopy(result)
        self.assertEqual(insight_errors(result['insight'], supplied), [])
        errors, _ = role_insight_audit(role_sections(result), supplied, {'text': 'An unrelated release opening.'}, roles.PARTS[1])
        self.assertFalse(any(errors.values()))
        self.assertEqual(result, original)

    def test_duplicate_wrong_owner_and_invalid_citations_stay_rejected(self):
        supplied, result = fictional()
        duplicate = copy.deepcopy(result)
        duplicate['sections'][roles.PARTS[1]].append({k: result['insight'][k] for k in ('text', 'evidence_ids')})
        errors, _ = role_insight_audit(role_sections(duplicate), supplied, {'text': 'Unrelated.'}, roles.PARTS[1])
        self.assertTrue(any('exactly one' in text for texts in errors.values() for text in texts))
        wrong = copy.deepcopy(result)
        wrong['insight']['part'] = roles.PARTS[0]
        self.assertIn('Insight field declares the wrong report part.', roles.validate_content(roles.RESEARCH, wrong, supplied)[roles.PARTS[1]])
        for suffix in ('[10-K.txt, line L7]', '[invented.txt, line 7]', '[10-K.txt, line 8]',
                       '[10-K.txt, line 7]. Another claim.', '[10-K.txt, line 7]..'):
            with self.subTest(suffix=suffix):
                invalid = {**result['insight'], 'text': 'Insight: Widget may face delays. ' + suffix}
                self.assertTrue(insight_errors(invalid, supplied))

    def test_headline_and_unsupported_number_rejections_are_preserved(self):
        supplied, result = fictional()
        key = next(iter(supplied))
        supplied[key]['text'] = 'Revenue totaled USD 42 million.'
        result['insight']['text'] = 'Insight: Revenue totaled USD 42 million. [10-K.txt, line 7].'
        errors, _ = role_insight_audit(role_sections(result), supplied, {'text': supplied[key]['text']}, roles.PARTS[1])
        self.assertTrue(any('first paragraph' in text for texts in errors.values() for text in texts))
        result['insight']['text'] = result['insight']['text'].replace('42', '99')
        self.assertTrue(insight_errors(result['insight'], supplied))
        prose = {'sections': {roles.PARTS[0]: [{'text': 'Revenue totaled USD 99 million.', 'evidence_ids': [key]}]}, 'limitations': []}
        self.assertTrue(roles.validate_content(roles.RESEARCH, prose, supplied)[roles.PARTS[0]])

    def test_research_response_choices_are_exactly_scoped(self):
        supplied, result = fictional()
        schema = roles.analyst_schema(roles.RESEARCH, supplied)
        self.assertEqual(schema['$defs']['evidence_id']['enum'], list(supplied))
        roles.validate_shape(next(iter(supplied)), schema['$defs']['evidence_id'])
        with self.assertRaises(roles.RoleError):
            roles.validate_shape('text.global_but_unsupplied.L8', schema['$defs']['evidence_id'])
        result['sections'][roles.PARTS[0]] = [{'text': 'Widget faces a stated risk.', 'evidence_ids': ['text.global_but_unsupplied.L8']}]
        self.assertTrue(roles.validate_content(roles.RESEARCH, result, supplied)[roles.PARTS[0]])

    def test_capex_plans_do_not_fill_a_missing_historical_fcf_input(self):
        from agent_team import generation_guide
        supplied, result = fictional()
        key = next(iter(supplied))
        supplied[key]['text'] = 'We expect higher capital spending in fiscal 2027.'
        result['insight']['text'] = 'Insight: The issuer expects higher capital spending in fiscal 2027. [10-K.txt, line 7].'
        supplied['subject.free_cash_flow'] = {'kind': 'calculation', 'value': None,
            'inputs': ['subject.capex.current'], 'reason': 'No aligned historical PP&E input.'}
        supplied['subject.capex.current'] = {'kind': 'missing_input', 'reason': 'No aligned historical PP&E input.'}
        original = copy.deepcopy(supplied)
        self.assertEqual(insight_errors(result['insight'], supplied), [])
        guide = generation_guide(roles.FINANCIAL, [roles.PARTS[2]], supplied,
                                 {'fictional:10-K.txt': {'file': '10-K.txt'}}, None)
        self.assertIn('does not supply the missing historical amount', guide['capex_and_fcf_scope'])
        self.assertIsNone(guide['deterministic_metrics']['subject.free_cash_flow']['value'])
        self.assertEqual(supplied, original)

    def test_terminal_period_still_requires_independent_semantic_support(self):
        from desk_verifier import Verifier
        from test_insight_verifier_compatibility import SemanticFixture
        supplied, result = fictional()
        report = 'Filings read: 10-K.txt\n\n' + result['insight']['text'] + '\n'
        source = {'compiled_report': report, 'saved_filing_texts': {
            '10-K.txt': '\n' * 6 + next(iter(supplied.values()))['text']}, 'saved_facts': {}}
        for supported in (True, False):
            client = SemanticFixture(supported)
            verifier = Verifier(client)
            with self.subTest(supported=supported), tempfile.TemporaryDirectory() as temp:
                verifier.run(source, Path(temp))
                self.assertTrue(client.calls)
                self.assertTrue(verifier.checks)
                self.assertEqual(all(c['mark'] == 'correct' for c in verifier.checks), supported)
                self.assertEqual(source['compiled_report'], report)


@unittest.skipUnless(SAVED.is_dir(), 'The local saved contract is unavailable.')
class SavedNvidiaContractTests(unittest.TestCase):
    def load(self, name):
        return json.loads((SAVED/name).read_text(encoding='utf-8'))

    def scope(self, role, attempt):
        context = self.load(role.lower().replace(' ', '_') + f'_{attempt}_input.json')['context']
        catalog = self.load('evidence_catalog.json')['evidence']
        if role != roles.ADVISOR:
            keys = set(context['evidence']) | set(context.get('limitations', {}))
            return {k: catalog[k] for k in keys}
        supplied = {}
        for value in context.values():
            if isinstance(value, dict):
                supplied.update(value.get('cited_evidence', {}))
        supplied.update({key: catalog.get(key, row) for key, row in context['_deterministic_evidence'].items()})
        return supplied

    def test_all_six_original_insight_texts_pass_format_and_source_binding(self):
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
            for attempt in (1, 2):
                with self.subTest(role=role, attempt=attempt):
                    original = self.load(role.lower().replace(' ', '_') + f'_{attempt}_output.json')
                    text = original['insight']['text']
                    self.assertTrue(text.endswith('].'))
                    self.assertIsNotNone(parse_insight(text))
                    self.assertEqual(insight_errors(original['insight'], self.scope(role, attempt)), [])
                    errors, _ = role_insight_audit(role_sections(original), self.scope(role, attempt),
                        opening_paragraph((SAVED/'earnings_release.txt').read_text(encoding='utf-8')),
                        original['insight']['part'])
                    self.assertFalse(any('standalone final' in e for es in errors.values() for e in es))

    def test_all_five_rejected_research_ids_were_unsupplied(self):
        catalog = self.load('evidence_catalog.json')['evidence']
        for attempt, lines in ((1, (34, 35, 36)), (2, (136, 158))):
            supplied = self.scope(roles.RESEARCH, attempt)
            output = self.load(f'research_analyst_{attempt}_output.json')
            errors = roles.validate_content(roles.RESEARCH, output, supplied)[roles.PARTS[1]]
            for line in lines:
                key = f'text.352a136f4baa.L{line}'
                self.assertNotIn(key, supplied)
                self.assertEqual(key in catalog, line != 36)
                self.assertIn('Unknown or unsupplied evidence ID: ' + key + '.', errors)
            schema = roles.analyst_schema(roles.RESEARCH, supplied)
            self.assertEqual(set(schema['$defs']['evidence_id']['enum']), set(supplied))

    def test_supported_fiscal_abbreviation_does_not_approve_unsupplied_claims_or_review(self):
        output = self.load('research_analyst_2_output.json')
        errors = roles.validate_content(roles.RESEARCH, output, self.scope(roles.RESEARCH, 2))
        # FY2026 is supported by selected fiscal-year text. It is context,
        # not a financial amount; the unsupplied-ID failures remain blocking.
        self.assertFalse(any('Financial numeric prose' in e for es in errors.values() for e in es))
        self.assertTrue(any('Unknown or unsupplied evidence ID' in e for es in errors.values() for e in es))
        with self.assertRaises(QualitativeReviewError):
            require_review(self.load('review_final.json'))
        records = self.load('evidence_catalog.json')['evidence']
        self.assertIsNone(records['subject.free_cash_flow']['value'])
        self.assertIn('subject.capex.current', records['subject.free_cash_flow']['inputs'])


if __name__ == '__main__':
    unittest.main()
