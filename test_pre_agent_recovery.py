"""Offline regressions for pre-agent table context and close timestamp binding."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import closes_reader
from research_context import _bundles
from test_research_table_context import PlanningError, research_rows
from test_lseg_closes_reader import _SeriesReader


class PreAgentRegressionTests(unittest.TestCase):
    def test_zero_width_spacers_preserve_split_table_caption_and_years(self):
        rows = research_rows('Financial Performance', '($ in millions)', '\u200b',
                             '\u200b | January 31, | February 1,',
                             '\u200b | 2026 | 2025',
                             'Revenue | $42 | $30',
                             'Net earnings per diluted share | $2 | $1')
        bundle = next(b for b in _bundles(rows, PlanningError) if 5 in range(b[0], b[1]))
        self.assertEqual(bundle[3], [])
        self.assertTrue({1, 2, 3, 4, 5, 6} <= bundle[2])
        self.assertEqual(rows[2]['text'], '\u200b')

    def test_wrapped_table_labels_do_not_detach_rows_from_headers(self):
        rows = research_rows('(in millions, except per share amounts)',
                             '| Third Quarter | Year-to-date', '| 2026 | 2025',
                             'Revenue | $42 | $30',
                             'NET EARNINGS ATTRIBUTABLE',
                             'TO THE FICTIONAL CO. | $4 | $3',
                             'Net earnings per diluted common',
                             'share | $2 | $1')
        bundle = _bundles(rows, PlanningError)[0]
        self.assertEqual(bundle[1], len(rows))
        self.assertEqual(bundle[3], [])

    def test_split_percentage_header_and_company_abbreviation(self):
        rows = research_rows('($ in millions)', '\u200b',
                             '| January 31, | Percentage | February 1,',
                             '| 2026 | Change | 2025', 'Revenue | $42 | 40% | $30',
                             'NET EARNINGS ATTRIBUTABLE TO FICTIONAL CO.',
                             'PER DILUTED SHARE | $2 | 100% | $1')
        bundle = _bundles(rows, PlanningError)[0]
        self.assertEqual(bundle[1], len(rows))
        self.assertEqual(bundle[3], [])

    def test_explicit_table_disclosures_and_scale_are_retained(self):
        rows = research_rows('(in millions, except per share amounts)', '(unaudited)',
                             'The purpose of this table is to explain adjusted results.',
                             'The following table summarizes the adjustments.',
                             '| 2026 | 2025', 'Revenue | $42 | $30')
        bundle = next(b for b in _bundles(rows, PlanningError) if 5 in range(b[0], b[1]))
        self.assertEqual(bundle[3], [])
        self.assertTrue(set(range(6)) <= bundle[2])

    def test_table_disclosure_cannot_bridge_unrelated_prose(self):
        rows = research_rows('(in millions)', 'Unrelated business narrative ends.',
                             'The following table summarizes the adjustments.',
                             '| 2026 | 2025', 'Revenue | $42 | $30')
        bundle = next(b for b in _bundles(rows, PlanningError) if 4 in range(b[0], b[1]))
        self.assertIn('units/scale for table', bundle[3])

    def test_close_timestamp_binds_selected_day_not_last_iterated_day(self):
        for observations in (
                [{'date': '2026-12-02', 'close': '42'}, {'date': '2026-12-03', 'close': '43'}],
                [{'date': '2026-12-03', 'close': '43'}, {'date': '2026-12-02', 'close': '42'}]):
            with self.subTest(observations=observations):
                selected = closes_reader.select_filing_close(
                    'FIC', '2026-12-03T07:04:21-05:00', 'USD',
                    lseg_reader=_SeriesReader(observations))
                self.assertEqual(selected['date'], '2026-12-02')
                self.assertEqual(selected['price'], '42')
                self.assertEqual(selected['observed_at'], '2026-12-02T16:00:00-05:00')
                self.assertLess(datetime.fromisoformat(selected['observed_at']),
                                datetime.fromisoformat(selected['filing_time']))

    def test_saved_kroger_research_contract_reaches_model_boundary_without_calls(self):
        from unittest.mock import patch
        import agent_team
        import research_roles as roles
        folder = Path(__file__).parent / 'runs/desk/KR_2026-12-03_16-42-50_938034'
        if not folder.is_dir():
            self.skipTest('Optional read-only saved Kroger contract unavailable')

        class BoundaryReached(Exception):
            pass

        with tempfile.TemporaryDirectory() as temp:
            client = agent_team.NodeClient('fictional-offline-key', Path(temp))
            with patch('socket.socket.connect', side_effect=AssertionError('network blocked')), \
                 patch.object(agent_team.requests, 'post', side_effect=BoundaryReached) as transport:
                with self.assertRaises(BoundaryReached):
                    agent_team.TeamManager(folder, client).specialist(roles.RESEARCH)
            transport.assert_called_once()  # Transport intercepted; no API call.
            self.assertEqual(client.counts, {roles.RESEARCH: 1})
            self.assertTrue((Path(temp) / 'research_analyst_1_input.json').is_file())

    def test_saved_observations_can_rebuild_valid_price_in_temporary_copy_only(self):
        from unittest.mock import patch
        from market_price_provenance import validate_record
        import agent_team
        folder = Path(__file__).parent / 'runs/desk/KR_2026-12-03_16-42-50_938034'
        if not folder.is_dir():
            self.skipTest('Optional read-only saved Kroger contract unavailable')
        saved = json.loads((folder / 'market_price.json').read_text(encoding='utf-8'))

        class SavedObservations:
            def daily_closes(self, ticker, start, end):
                return {**saved, 'start_date': saved['requested_start'],
                        'end_date': saved['requested_end']}

        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            for name in ('filings.json', 'facts.json', 'run.json'):
                shutil.copyfile(folder / name, target / name)
            select = closes_reader.select_filing_close
            with patch('socket.socket.connect', side_effect=AssertionError('network blocked')), \
                 patch.object(agent_team, 'select_filing_close', side_effect=lambda *a, **kw:
                              select(*a, **kw, lseg_reader=SavedObservations())):
                agent_team.filing_valuation(target, 'KR')
            corrected = validate_record(target, required=True)
            self.assertEqual(corrected['price'], saved['price'])
            self.assertEqual(corrected['date'], saved['date'])
            self.assertEqual(corrected['observed_at'], '2026-12-02T16:00:00-05:00')
            self.assertEqual(corrected['observations'], saved['observations'])
        # The immutable failed record is still rejected, rather than bypassed.
        with self.assertRaisesRegex(ValueError, 'timestamp does not match'):
            validate_record(folder, required=True)


if __name__ == '__main__':
    unittest.main()
