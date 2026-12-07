"""Fictional acceptance boundaries for the four-role responsibility split."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import agent_team
import research_roles as roles
from claim_validation import claim_errors, review_policy
from desk_verifier import Verifier, prose_evidence_contexts
from qualitative_review import (QualitativeReviewError, record_dispositions, require_review,
                                require_saved_review, review_disposition)


def review():
    return {'checks': {part: {'passed': True, 'issues': []} for part in roles.PARTS}}


def with_notes():
    value = review()
    value['checks'][roles.PARTS[0]]['notes'] = ['Consider shorter paragraphs.']
    return record_dispositions(value)


class ReviewResponsibilityTests(unittest.TestCase):
    def test_four_dispositions_are_derived_and_forged_labels_rejected(self):
        self.assertEqual(review_disposition(review()), 'APPROVED')
        self.assertEqual(review_disposition(with_notes()), 'APPROVED_WITH_NOTES')
        failed = review()
        failed['checks'][roles.PARTS[0]]['issues'] = ['Unsupported fictional recommendation.']
        self.assertEqual(review_disposition(failed), 'UNAPPROVED')
        del failed['checks'][roles.PARTS[0]]['issues']
        self.assertEqual(review_disposition(failed), 'INCOMPLETE')
        for value in (failed, {'checks': None}, {'checks': []}):
            with self.assertRaises(QualitativeReviewError):
                require_review(value)
        forged = with_notes()
        forged['disposition'] = 'APPROVED'
        with self.assertRaises(QualitativeReviewError):
            require_review(forged)

    def test_ambiguous_or_substantive_notes_and_failed_verdict_remain_blocking(self):
        for note in ('Unsupported revenue claim.', 'Please clarify the source.',
                     'Consider shorter paragraphs. Revenue will double.', {'text': 'Consider less repetition.'}):
            value = review()
            value['checks'][roles.PARTS[0]]['notes'] = [note]
            with self.subTest(note=note), self.assertRaises(QualitativeReviewError):
                require_review(value)
        value = with_notes()
        value['checks'][roles.PARTS[0]]['passed'] = False
        with self.assertRaises(QualitativeReviewError):
            require_review(value)

    def test_provenance_and_unknown_policy_findings_are_never_excluded(self):
        for code in ('invalid_provenance', 'unsupported_claim', 'unknown', 'limitation_placement'):
            self.assertIsNone(review_policy(code, 'The limitation lacks a source and should be embedded.'))
        self.assertIsNone(review_policy('presentation_note', 'Invent a missing source.'))
        self.assertIsNotNone(review_policy('presentation_note', 'Consider less repetition.'))

    def _manager(self, finding=None, text='Fictional business develops tools.'):
        row = {'kind': 'text', 'source_id': 'fictional', 'line': 1,
               'text': 'Fictional business develops tools.'}
        records = {'text.fictional.L1': row}
        sources = {'fictional': {'file': '10-K.txt'}}
        catalog = SimpleNamespace(records=records, definition_ids=set(), quarter_ids=[],
            select=lambda keys: {k: records[k] for k in keys}, source_records=lambda _: sources)
        manager = roles.StrategyManager.__new__(roles.StrategyManager)
        manager.catalog = catalog
        manager.run = {'peers': [], 'price': None}
        manager.supplied = {roles.RESEARCH: records}
        manager.errors = {}
        manager.results = {roles.RESEARCH: {'sections': {
            part: [{'text': text, 'evidence_ids': list(records)}] for part in roles.PARTS[:2]},
            'limitations': [], 'cited_evidence': copy.deepcopy(records), 'evidence_sources': sources}}
        answer = review()
        if finding:
            answer['checks'][roles.PARTS[0]]['issues'] = [finding]
        original = copy.deepcopy(answer)
        manager.client = Mock()
        manager.client.call.return_value = answer
        return manager, original

    def test_actual_review_retains_original_findings_and_records_notes(self):
        finding = {'code': 'presentation_note', 'text': 'Consider shorter paragraphs.'}
        manager, original = self._manager(finding)
        result = manager.review()
        self.assertEqual(result['model_review'], original)
        self.assertEqual(result['disposition'], 'APPROVED_WITH_NOTES')
        self.assertEqual(result['finding_dispositions'][roles.PARTS[0]][0]['text'], finding['text'])
        self.assertTrue(require_review(result))

    def test_model_approval_cannot_override_numeric_or_evidence_failures(self):
        manager, _ = self._manager(text='Revenue grew 30%.')
        with self.assertRaises(QualitativeReviewError):
            require_review(manager.review())
        manager, _ = self._manager()
        manager.results[roles.RESEARCH]['cited_evidence']['text.fictional.L1']['text'] = 'Altered source.'
        with self.assertRaises(QualitativeReviewError):
            require_review(manager.review())
        for code, text in (('invalid_provenance', 'Source accession is not established.'),
                           ('unsupported_claim', 'sections["Overview"][0].text: Demand drives profitability lacks source support.')):
            manager, _ = self._manager({'code': code, 'text': text})
            result = manager.review()
            self.assertEqual(result['disposition'], 'UNAPPROVED')
            self.assertIn(text, result['checks'][roles.PARTS[0]]['issues'])

    def test_mandatory_insight_failures_block_even_with_notes_and_passed_true(self):
        for flag in ('insight_present', 'insight_not_headline_restatement'):
            for invalid in (False, 'false', None):
                value = with_notes()
                value['checks'][roles.PARTS[1]][flag] = invalid
                with self.subTest(flag=flag, invalid=invalid), self.assertRaises(QualitativeReviewError):
                    require_review(value)

    def test_notes_do_not_consume_revision_and_report_labels_remain_separate(self):
        from test_qualitative_review_gate import ReviewGateTests
        with tempfile.TemporaryDirectory() as temp:
            manager = ReviewGateTests()._manager(Path(temp), [with_notes()])
            with patch.object(agent_team, 'freeze_view'):
                report = manager.finish()
            manager.specialist.assert_not_called()
            self.assertEqual(manager.review.call_count, 1)
            text = report.read_text(encoding='utf-8')
            self.assertIn('Qualitative review: APPROVED_WITH_NOTES', text)
            self.assertIn('Numerical/source verification: pending independent Verifier.', text)
            self.assertIn('Presentation note: Consider shorter paragraphs.', text)
            self.assertFalse((Path(temp) / 'verified_report.md').exists())
            self.assertTrue(require_saved_review(temp))

    def test_notes_pass_existing_worksheet_numeric_and_final_assembly_adapters(self):
        import test_qualitative_review_gate as gate
        # Existing fictional integration runs the fixed adapters, never a live desk.
        with patch.object(gate, 'passing_review', side_effect=with_notes):
            gate.ReviewGateTests().test_fictional_one_desk_pipeline_reaches_final_report_in_fixed_order()

    def test_notes_survive_saved_gate_and_continuation_still_requires_provenance(self):
        from desk_continuation import validate_verification
        import verify_spinoff_worksheet as numeric
        import one_desk
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'review_final.json').write_text(json.dumps(with_notes()), encoding='utf-8')
            (folder / 'verified_report.md').write_text('Fictional report.', encoding='utf-8')
            (folder / 'verifier_persona.txt').write_text('Fictional verifier.', encoding='utf-8')
            self.assertTrue(require_saved_review(folder))
            with patch.object(one_desk, 'verify_team', side_effect=require_saved_review) as verify_team:
                numeric.verify(folder / 'verified_report.md')
                verify_team.assert_called_once_with(folder)
            # Notes are accepted, but cannot substitute for saved verification/view proof.
            with self.assertRaisesRegex(ValueError, 'verification artifact'):
                validate_verification(folder)

    def test_direct_verifier_cannot_publish_explicitly_unapproved_drafts(self):
        for disposition in ('UNAPPROVED', 'INCOMPLETE'):
            client = Mock()
            with tempfile.TemporaryDirectory() as temp:
                with self.assertRaises(QualitativeReviewError):
                    Verifier(client).run({'compiled_report': 'Qualitative review: ' + disposition}, Path(temp))
                client.call.assert_not_called()
                self.assertFalse((Path(temp) / 'verified_report.md').exists())


class ProseIdentifierCompatibilityTests(unittest.TestCase):
    source = 'In April 2025, our X20 product required a license in fiscal 2027.'
    key = 'text.fictional.L1'

    def bundle(self, claim, *, refs=None, record_source=None):
        row = {'kind': 'text', 'text': record_source or self.source, 'line': 1, 'source_id': 'fictional'}
        record = {'id': self.key, 'record': row, 'source': {'file': '10-K.txt'}}
        report = ('# Fictional report\nQualitative review: APPROVED_WITH_NOTES\n'
                  'Numerical/source verification: pending independent Verifier.\n'
                  '<!-- desk-prose-evidence ' + json.dumps(refs or [self.key]) + ' -->\n'
                  '<!-- desk-prose -->\n' + claim + '\n<!-- /desk-prose -->\n'
                  '<!-- desk-record ' + json.dumps(record) + ' -->\n> ' + row['text'] + '\n<!-- /desk-record -->\n')
        return {'compiled_report': report, 'saved_filing_texts': {'10-K.txt': self.source}, 'saved_facts': {}}, row

    def verify(self, sources):
        class FictionalSemantics:
            def call(self, _role, _task, _context, schema):
                from test_insight_verifier_compatibility import target_echo
                return {'checks': {key: {'supported': True, 'reason': 'Fictional saved line matches.', 'correction': None,
                                         **target_echo(schema, key)}
                                   for key in schema['properties']['checks']['required']}}
        verifier = Verifier(FictionalSemantics())
        with tempfile.TemporaryDirectory() as temp:
            path = verifier.run(sources, Path(temp))
            return verifier.checks, path.read_text(encoding='utf-8')

    def test_documented_dates_and_product_codes_pass_both_validators(self):
        claim = 'In April 2025, the X20 product required a license in fiscal 2027.'
        sources, row = self.bundle(claim)
        self.assertEqual(claim_errors(claim, [self.key], {self.key: row}), [])
        checks, text = self.verify(sources)
        self.assertTrue(checks)
        self.assertTrue(all(c['mark'] == 'correct' for c in checks))
        self.assertIn(claim, text)
        self.assertIn('Numerical/source verification: complete; consult per-finding marks below.', text)
        self.assertNotIn('pending independent Verifier.', text)

    def test_identifiers_do_not_launder_amounts_rates_or_uncited_years(self):
        for claim in ('In April 2025, revenue grew 30%.', 'The X30 product required a license.',
                      'In April 2026, the X20 product required a license.',
                      'The X20 product reported X20% growth.', 'Revenue was fiscal 2027 dollars.'):
            sources, row = self.bundle(claim)
            with self.subTest(claim=claim):
                self.assertTrue(claim_errors(claim, [self.key], {self.key: row}))
                checks, _ = self.verify(sources)
                self.assertTrue(any(c['mark'] != 'correct' for c in checks))

    def test_missing_tampered_or_conflicting_prose_bindings_do_not_exempt_numbers(self):
        claim = 'In April 2025, the X20 product required a license.'
        for changes in ({'refs': ['text.unknown']}, {'record_source': self.source.replace('2025', '2026')}):
            sources, _ = self.bundle(claim, **changes)
            contexts = prose_evidence_contexts(sources['compiled_report'], sources)
            self.assertEqual(contexts[0][2], {})
            checks, _ = self.verify(sources)
            self.assertTrue(any(c['mark'] != 'correct' for c in checks))
        sources, _ = self.bundle(claim)
        sources['compiled_report'] = sources['compiled_report'].replace(
            '<!-- desk-prose-evidence ' + json.dumps([self.key]) + ' -->\n', '')
        checks, _ = self.verify(sources)
        self.assertTrue(any(c['mark'] != 'correct' for c in checks))
        sources, _ = self.bundle(claim)
        duplicate = sources['compiled_report'].split('<!-- desk-record ', 1)[1]
        duplicate = '<!-- desk-record ' + duplicate.replace('"line": 1', '"line": 2')
        sources['compiled_report'] += duplicate
        self.assertEqual(prose_evidence_contexts(sources['compiled_report'], sources)[0][2], {})

    def test_legacy_report_fallback_is_preserved_without_new_bindings(self):
        sources, _ = self.bundle('The X20 product requires a license.')
        sources['compiled_report'] = sources['compiled_report'].replace(
            '<!-- desk-prose-evidence ' + json.dumps([self.key]) + ' -->\n', '')
        checks, text = self.verify(sources)
        self.assertTrue(all(c['mark'] == 'correct' for c in checks))
        self.assertIn('The X20 product requires a license.', text)

    def test_notes_replay_numeric_hook_and_continuation_with_saved_fictional_proofs(self):
        import one_desk
        import verify_spinoff_worksheet as numeric
        from desk_continuation import validate_verification
        from desk_verifier import load_verifier_sources
        from live_run import reference
        sources, _ = self.bundle('In April 2025, the X20 product required a license in fiscal 2027.')
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            instructions = (Path(__file__).parent / 'roles/verifier.txt').read_text(encoding='utf-8')
            files = {'compiled_report.md': 'Filings read: 10-K.txt (10-K 0000000001-26-000001)\n' + sources['compiled_report'], '10-K.txt': self.source,
                     'facts.json': '{}', 'view.json': '{}', 'verifier_persona.txt': instructions,
                     'review_final.json': json.dumps(with_notes())}
            for name, text in files.items():
                (folder / name).write_text(text, encoding='utf-8')

            class SavedFictionalSemantics:
                count = 0

                def call(self, _role, task, context, schema):
                    self.count += 1
                    from test_insight_verifier_compatibility import target_echo
                    answer = {'checks': {key: {'supported': True, 'reason': 'Fictional source date matches.',
                                               'correction': None, **target_echo(schema, key)}
                                         for key in schema['properties']['checks']['required']}}
                    saved = {'input': {'task': task, 'context': context, 'expected_output': schema},
                             'output': answer, 'instructions': {'instructions': instructions}}
                    for suffix, value in saved.items():
                        (folder / f'verifier_{self.count}_{suffix}.json').write_text(json.dumps(value), encoding='utf-8')
                    return answer

            path = Verifier(SavedFictionalSemantics()).run(load_verifier_sources(folder), folder)
            reference(folder, 'verified_report', path)
            original = path.read_bytes()
            one_desk.verify_team(folder)  # Actual saved-answer replay and byte comparison.
            numeric.verify(path)  # Actual team-report dispatch, no mocked hook.
            proof = validate_verification(folder)
            self.assertIn('review_final.json', proof['artifacts'])
            self.assertEqual(path.read_bytes(), original)
            request = folder / 'verifier_1_input.json'
            value = json.loads(request.read_text(encoding='utf-8'))
            value['context']['compiled_report'] = 'Changed fictional request.'
            request.write_text(json.dumps(value), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'provenance'):
                validate_verification(folder)


if __name__ == '__main__':
    unittest.main()
