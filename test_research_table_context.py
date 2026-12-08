"""Fictional offline regressions for strict same-table context planning."""

import unittest

from research_context import _bundles, _table_period_header
from semantic_evidence import EvidenceSelector, _period_header


class PlanningError(Exception):
    pass


def research_rows(*lines):
    return [{'line': index + 1, 'text': line} for index, line in enumerate(lines)]


def semantic_selector(*lines):
    text = '\n'.join(lines)
    return EvidenceSelector(
        {'saved_filing_texts': {'fiction.txt': text}, 'saved_facts': {}},
        'Fictional revenue was 42.', {'fiction.txt': [(0, len(lines))]},
        lambda value: value, PlanningError)


class ResearchTableContextTests(unittest.TestCase):
    def test_split_annual_dates_and_change_column_are_same_table_context(self):
        lines = [
            '| Year Ended',
            '| Jan 25, 2026 | | Jan 26, 2025 | | Change',
            '| ($ in millions, except per share data)',
            'Revenue | $ | 215,938 | | $ | 130,497 | | Up 65%',
        ]
        self.assertTrue(_period_header(lines[1]))
        self.assertTrue(_table_period_header(lines[1]))
        self.assertEqual([], _bundles(research_rows(*lines), PlanningError)[0][3])

    def test_quarter_comparison_headers_allow_footnote_markers(self):
        header = '($ in billions, except per share) | Q3 FY27 | Q2 FY27 | Q3 FY26 | Q/Q* | Y/Y*'
        self.assertTrue(_period_header(header))
        self.assertTrue(_table_period_header(header))
        rows = research_rows(header, 'Revenue | $115.8 | $96.2 | $57.0 | 20% | 103%')
        self.assertEqual([], _bundles(rows, PlanningError)[0][3])

    def test_percentage_only_table_does_not_require_monetary_scale(self):
        lines = [
            'The following table presents items as a percentage of revenue.',
            '| Year Ended',
            '| Jan 25, 2026 | | Jan 26, 2025',
            'Revenue | 100.0 | % | | 100.0 | %',
            'Operating income | 60.4 | | | 62.4 |',
        ]
        bundle = _bundles(research_rows(*lines), PlanningError)[0]
        self.assertEqual([], bundle[3])
        self.assertIn(0, bundle[2])  # Explicit caption is retained verbatim.

    def test_missing_scale_is_rejected_for_monetary_table(self):
        rows = research_rows('| Year Ended | 2026 | 2025', 'Revenue | 42 | 30')
        missing = _bundles(rows, PlanningError)[0][3]
        self.assertIn('units/scale for table', missing)

    def test_conflicting_scale_is_rejected(self):
        rows = research_rows('| Year Ended | 2026 | 2025',
                             '($ in millions)', '(in thousands)',
                             'Revenue | $42 | $30')
        self.assertIn('nonconflicting units/scale for table',
                      _bundles(rows, PlanningError)[0][3])

    def test_missing_period_is_rejected(self):
        rows = research_rows('($ in millions)', 'Revenue | $42 | $30')
        self.assertIn('period/column headers for table',
                      _bundles(rows, PlanningError)[0][3])

    def test_context_does_not_leak_from_another_table(self):
        rows = research_rows(
            '| Year Ended | 2026 | 2025', '($ in millions)', 'Revenue | $42 | $30',
            'Unrelated narrative ends.', '| Quarter Ended | Q3 FY26 | Q3 FY25',
            'Revenue | $12 | $10')
        bundles = _bundles(rows, PlanningError)
        second = next(bundle for bundle in bundles
                      if any('Q3 FY26' in rows[i]['text'] for i in bundle[2]))
        self.assertIn('units/scale for table', second[3])

    def test_inline_scale_before_unaudited_cannot_supply_later_table(self):
        header = '| | Three Months Ended\n| | October 31,\n| | 2031 | 2030\n'
        rows = research_rows(
            *[line for line in (header +
                                'Assets ($M) | 70 | 60\n'
                                'Unaudited\n' + header +
                                'Revenue | 120 | 100').splitlines()])
        later = next(bundle for bundle in _bundles(rows, PlanningError)
                     if any('Revenue | 120 | 100' in rows[i]['text'] for i in bundle[2]))
        self.assertIn('units/scale for table', later[3])

    def test_amd_compact_quarter_and_millions_format_remains_valid(self):
        lines = ['Q3\'26 | Q3\'25 | Y/Y | Q2\'26 | Q/Q',
                 'Revenue ($M) | $13,377 | $9,246 | Up 45% | $11,536 | Up 16%']
        self.assertTrue(_period_header(lines[0]))
        self.assertEqual([], _bundles(research_rows(*lines), PlanningError)[0][3])

    def test_compact_quarters_allow_footnoted_comparison_columns(self):
        header = 'Q3\'26 | Q3\'25 | Y/Y* | Q2\'26 | Q/Q*'
        self.assertTrue(_period_header(header))
        self.assertTrue(_table_period_header(header))
        rows = research_rows(header, 'Revenue ($M) | $42 | $30 | Up 40% | $38 | Up 10%')
        self.assertEqual([], _bundles(rows, PlanningError)[0][3])

    def test_panw_unaudited_caption_and_long_form_dates_remain_valid(self):
        lines = ['($ in millions)', '(Unaudited)', '| Three Months Ended |',
                 '| October 31, 2026 | October 31, 2025',
                 'Revenue | $2,000 | $1,800']
        rows = research_rows(*lines)
        self.assertEqual([], _bundles(rows, PlanningError)[0][3])

    def test_wrapped_month_day_year_period_stays_with_guidance_table(self):
        lines = ['(In millions)',
                 '| | Outlook for Three Months Ended January',
                 '30, 2027',
                 'GAAP net revenue | | $3,900 +/- 5%']
        rows = research_rows(*lines)
        bundle = next(row for row in _bundles(rows, PlanningError)
                      if any('GAAP net revenue' in rows[n]['text'] for n in row[2]))
        self.assertEqual([], bundle[3])
        self.assertTrue({1, 2} <= bundle[2])

    def test_percent_of_total_caption_supplies_nonmonetary_table_unit(self):
        lines = ['| | Three Months Ended |',
                 'Revenue by End Market % of Total | | October 31, 2026 | August 1, 2026',
                 'Data center | | 84 | % | | 79 | %']
        rows = research_rows(*lines)
        self.assertEqual([], _bundles(rows, PlanningError)[0][3])


class SemanticTableContextTests(unittest.TestCase):
    def _context(self, lines, anchor, period='2026-01-25'):
        selector = semantic_selector(*lines)
        check = {'id': 'fictional', 'period': period}
        return selector.source_context(check, 'fiction.txt', {anchor})

    def test_split_annual_dates_and_change_recognized(self):
        header = '| Jan 25, 2026 | | Jan 26, 2025 | | Change'
        self.assertTrue(_period_header(header))
        selected = self._context(['Fiscal Summary', '| Year Ended', header, '($ in millions)',
                                  'Revenue | $42 | $30 | Up 40%'], 3)
        self.assertIn(2, selected)

    def test_quarter_footnote_header_recognized(self):
        header = '($ in billions) | Q3 FY27 | Q2 FY27 | Q3 FY26 | Q/Q* | Y/Y*'
        self.assertTrue(_period_header(header))
        selected = self._context([header, 'Revenue | $42 | $30 | $20 | 40% | 110%'], 1)
        self.assertIn(0, selected)
        compact = "Q3'26 | Q3'25 | Y/Y* | Q2'26 | Q/Q*"
        self.assertTrue(_period_header(compact))

    def test_malformed_compact_quarter_header_is_not_period_context(self):
        self.assertFalse(_period_header("Q5'26 | Q3'25 | Y/Y*"))

    def test_explicit_percentage_caption_is_not_monetary_scale(self):
        lines = ['The following table presents items as a percentage of revenue.', '| Year Ended',
                 '| Jan 25, 2026 | | Jan 26, 2025',
                 'Revenue | 100.0 | % | | 100.0 | %']
        selected = self._context(lines, 3)
        self.assertIn(0, selected)
        self.assertIn(2, selected)

    def test_missing_scale_still_fails(self):
        lines = ['| Year Ended | 2026 | 2025', 'Revenue | 42 | 30']
        selector = semantic_selector(*lines)
        with self.assertRaisesRegex(PlanningError, 'missing units/scale'):
            selector.source_context({'id': 'x', 'period': '2026-01-25'},
                                    'fiction.txt', {1})

    def test_conflicting_scale_still_fails(self):
        lines = ['| Year Ended | 2026 | 2025', '(in millions)', '(in thousands)',
                 'Revenue | $42 | $30']
        selector = semantic_selector(*lines)
        with self.assertRaisesRegex(PlanningError, 'conflicting units/scale'):
            selector.source_context({'id': 'x', 'period': '2026-01-25'},
                                    'fiction.txt', {3})

    def test_missing_period_still_fails(self):
        lines = ['(in millions)', 'Revenue | $42 | $30']
        selector = semantic_selector(*lines)
        with self.assertRaisesRegex(PlanningError, 'missing period/column'):
            selector.source_context({'id': 'x', 'period': '2026-01-25'},
                                    'fiction.txt', {1})

    def test_other_table_caption_cannot_supply_scale(self):
        lines = ['| Year Ended | 2026 | 2025', '($ in millions)',
                 'Revenue | $42 | $30', 'Unrelated narrative ends.',
                 '| Year Ended | 2026 | 2025', 'Revenue | $12 | $10']
        selector = semantic_selector(*lines)
        with self.assertRaisesRegex(PlanningError, 'missing units/scale'):
            selector.source_context({'id': 'x', 'period': '2026-01-25'},
                                    'fiction.txt', {5})

    def test_amd_and_panw_formats_remain_recognized(self):
        amd = 'Q3\'26 | Q3\'25 | Y/Y | Q2\'26 | Q/Q'
        panw = '| Three Months Ended | October 31, 2026 | October 31, 2025'
        self.assertTrue(_period_header(amd))
        self.assertTrue(_period_header(panw))


if __name__ == '__main__':
    unittest.main()
