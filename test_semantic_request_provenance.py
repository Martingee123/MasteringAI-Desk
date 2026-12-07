"""Offline tests for exact semantic-request line and report provenance."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from desk_continuation import validate_semantic_context, validate_verification
from desk_verifier import semantic_request_report
from research_roles import PARTS


def write_passing_review(folder):
    (folder / 'review_final.json').write_text(json.dumps({
        'checks': {part: {'passed': True, 'issues': []} for part in PARTS}
    }), encoding='utf-8')


class SemanticRequestProvenanceTests(unittest.TestCase):
    def test_thesis_redaction_and_desk_record_metadata_keep_request_line_numbers(self):
        original = (
            'Filings read: filing.txt\n'
            '<!-- advisor-thesis -->\nPrivate thesis line one.\nPrivate thesis line two.\n'
            '<!-- /advisor-thesis -->\n'
            '<!-- desk-record {"id":"fictional"} -->\n'
            '> Revenue | 42 | 30\n'
            '<!-- /desk-record -->\n'
            '[filing.txt, line 7]\n'
        )
        normalized = semantic_request_report(original)
        self.assertNotIn('Private thesis', normalized)
        self.assertNotIn('<!-- desk-record', normalized)
        self.assertIn('<!-- /desk-record -->', normalized)
        self.assertEqual(normalized.splitlines()[3], '> Revenue | 42 | 30')
        context = {
            'compiled_report': 'L4: > Revenue | 42 | 30',
            'saved_filing_texts': {'filing.txt': 'L1: Revenue | 42 | 30'},
            'saved_facts': {},
        }
        validate_semantic_context(context, {
            'compiled_report': original,
            'saved_filing_texts': {'filing.txt': 'Revenue | 42 | 30'},
            'saved_facts': {},
        }, has_checks=True)

    def test_modified_cited_source_line_is_rejected(self):
        context = {'compiled_report': 'L1: claim',
                   'saved_filing_texts': {'filing.txt': 'L1: Revenue | 43 | 30'},
                   'saved_facts': {}}
        snapshot = {'compiled_report': 'claim',
                    'saved_filing_texts': {'filing.txt': 'Revenue | 42 | 30'},
                    'saved_facts': {}}
        with self.assertRaisesRegex(ValueError, 'differs from its cited source lines'):
            validate_semantic_context(context, snapshot, has_checks=True)

    def test_modified_semantic_request_excerpt_is_rejected(self):
        context = {'compiled_report': 'L1: changed claim',
                   'saved_filing_texts': {}, 'saved_facts': {}}
        snapshot = {'compiled_report': 'original claim',
                    'saved_filing_texts': {}, 'saved_facts': {}}
        with self.assertRaisesRegex(ValueError, 'differs from its cited source lines'):
            validate_semantic_context(context, snapshot, has_checks=True)

    def test_missing_verified_report_provenance_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            write_passing_review(folder)
            (folder / 'verified_report.md').write_text('Fictional report\n', encoding='utf-8')
            (folder / 'view.json').write_text('{}\n', encoding='utf-8')
            (folder / 'live_references').mkdir()
            with self.assertRaisesRegex(ValueError, 'provenance'):
                validate_verification(folder)

    def test_altered_verified_report_or_view_provenance_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            write_passing_review(folder)
            report = folder / 'verified_report.md'
            view = folder / 'view.json'
            report.write_text('Fictional report\n', encoding='utf-8')
            view.write_text('{}\n', encoding='utf-8')
            references = folder / 'live_references'
            references.mkdir()
            link = {'kind': 'verified_report', 'path': str(report.resolve()),
                    'sha256': hashlib.sha256(report.read_bytes()).hexdigest(),
                    'view_sha256': '0' * 64}
            (references / 'verified_report_fiction.json').write_text(
                json.dumps(link), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'report/view provenance'):
                validate_verification(folder)

            link['view_sha256'] = hashlib.sha256(view.read_bytes()).hexdigest()
            link['sha256'] = '0' * 64
            (references / 'verified_report_fiction.json').write_text(
                json.dumps(link), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'provenance'):
                validate_verification(folder)


if __name__ == '__main__':
    unittest.main()
