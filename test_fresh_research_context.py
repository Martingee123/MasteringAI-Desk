"""Offline source-context regressions; saved contracts are read, never edited."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import agent_team
import research_context
import research_roles as roles
import fresh_research_context as fresh
from test_research_table_context import research_rows, PlanningError

ROOT = Path(__file__).parent


class StoppedAtModelBoundary(Exception):
    pass


class Capture:
    def call(self, role, task, context, schema):
        self.context = copy.deepcopy(context)
        raise StoppedAtModelBoundary()


class FreshResearchTests(unittest.TestCase):
    def setUp(self):
        import fresh_validation
        self.enterContext(fresh_validation.preserve())
        import semantic_batches
        self.enterContext(patch.object(semantic_batches, 'CLASSIFIED_TASK', semantic_batches.CLASSIFIED_TASK))
        self.enterContext(patch.object(research_context, '_bundles', research_context._bundles))
        self.enterContext(patch.object(agent_team, 'generation_guide', agent_team.generation_guide))
        self.enterContext(patch.object(agent_team.TeamManager, 'specialist', agent_team.TeamManager.specialist))
        fresh.install()

    def request(self, name, feedback=None):
        folder = ROOT/'runs/desk'/name
        if not folder.is_dir():
            self.skipTest('Optional read-only saved contract unavailable')
        capture = Capture()
        manager = agent_team.TeamManager(folder, capture)
        with self.assertRaises(StoppedAtModelBoundary):
            manager.specialist(roles.RESEARCH, feedback)
        return capture.context

    def test_saved_veev_reproduces_omission_then_production_request_has_both_periods(self):
        name = 'VEEV_2026-12-04_11-46-19_369333'
        with patch.object(research_context, '_bundles', fresh._original_bundles):
            before = self.request(name)
        after = self.request(name)
        ids = {n: f'text.02c4973a1307.L{n}' for n in (26, 27, 30, 31)}
        self.assertNotIn(ids[26], before['evidence'])
        self.assertIn(ids[27], before['evidence'])
        for n, key in ids.items():
            self.assertIn(key, after['evidence'])
        self.assertIn('fiscal fourth quarter ending January 31, 2027', after['evidence'][ids[26]])
        self.assertIn('fiscal year ending January 31, 2027', after['evidence'][ids[30]])
        self.assertIn('$950', after['evidence'][ids[27]])
        self.assertIn('$3,714', after['evidence'][ids[31]])
        for key in before['evidence'].keys() & after['evidence'].keys():
            self.assertEqual(before['evidence'][key], after['evidence'][key])

    def test_general_paragraph_and_table_context_preserves_original_rows(self):
        for value in ('Revenue between $42 and $45 million.', 'Revenue | $42-$45 million'):
            rows = research_rows('Fictional Company', 'Financial Outlook:',
                'Guidance for the fiscal fourth quarter ending January 31, 2031:', value,
                'Guidance for the fiscal year ending January 31, 2031:',
                'Revenue between $140 and $145 million.')
            original = copy.deepcopy(rows)
            bundles = fresh.guidance_bundles(rows, PlanningError)
            quarter = next(b for b in bundles if 3 in range(b[0], b[1]))
            annual = next(b for b in bundles if 5 in range(b[0], b[1]))
            self.assertIn(2, quarter[2])
            self.assertNotIn(4, quarter[2])
            self.assertIn(4, annual[2])
            self.assertNotIn(2, annual[2])
            self.assertEqual(rows, original)

    def test_missing_heading_never_borrows_previous_outlook_period(self):
        rows = research_rows('Fictional Company', 'Guidance for fiscal year 2030:',
            'Revenue between $140 and $145 million.', 'Updated Outlook:',
            'Revenue between $42 and $45 million.')
        target = next(b for b in fresh.guidance_bundles(rows, PlanningError)
                      if 4 in range(b[0], b[1]))
        self.assertNotIn(1, target[2])
        self.assertIn('governing reporting period for financial guidance', target[3])

    def test_guidance_word_in_value_row_does_not_discard_governing_heading(self):
        rows = research_rows('Outlook:', 'Fiscal year ending January 31, 2031:',
                             'Revenue guidance between $140 and $145 million.')
        target = next(b for b in fresh.guidance_bundles(rows, PlanningError)
                      if 2 in range(b[0], b[1]))
        self.assertIn(1, target[2])
        self.assertEqual(target[3], [])

    def test_bare_numeric_table_retains_governing_guidance_period(self):
        rows = research_rows('Financial Outlook:',
            'Guidance for fiscal year ending January 31, 2031:',
            '(in millions)', 'Revenue | 140 | 145')
        target = next(b for b in fresh.guidance_bundles(rows, PlanningError)
                      if 3 in range(b[0], b[1]))
        self.assertIn(1, target[2])

    def select(self, rows, budget):
        records = {f'line.{row["line"]}': {'text': row['text'], 'kind': 'text'} for row in rows}
        catalog = SimpleNamespace(records=records, research_ids=[], quarter_ids=[],
            line_ids={('release', row['line']): f'line.{row["line"]}' for row in rows},
            select=lambda keys: {key: records[key] for key in keys})
        research = {'sources': {'release': {'lines': rows}}}
        with patch.object(research_context, 'TEXT_BRIEF_LIMIT', budget):
            result = research_context.research_evidence_ids(catalog, research, {}, PlanningError)
        size = len(json.dumps({key: records[key]['text'] for key in sorted(result)}, ensure_ascii=False))
        self.assertLessEqual(size, budget)
        return result

    def test_budget_cannot_keep_value_while_dropping_its_governing_heading(self):
        rows = research_rows('Fictional Company', 'irrelevant ' * 1000 + '.',
            'Financial Outlook:', 'Guidance for the fiscal fourth quarter ending January 31, 2031:',
            '\u2022 Revenue between $42 and $45 million.')
        enough = self.select(rows, 240)
        self.assertTrue({'line.4', 'line.5'} <= enough)
        tight = self.select(rows, 90)
        self.assertNotIn('line.5', tight)
        required = copy.deepcopy(rows)
        required[-1]['text'] = 'Revenue $42 million.'  # Mandatory CORE_ROW.
        with self.assertRaisesRegex(PlanningError, 'budget intact'):
            self.select(required, 90)

    def test_initial_and_bounded_revision_receive_same_concise_guidance(self):
        from test_agent_generation_guide import GenerationGuideTests
        helper = GenerationGuideTests()
        with tempfile.TemporaryDirectory() as temp:
            manager = helper.manager(Path(temp))
            manager.client.call.return_value = helper.research_result()
            with patch.object(agent_team, 'research_evidence_ids', return_value={'text.fictional.L8'}):
                manager.specialist(roles.RESEARCH)
                initial = manager.client.call.call_args.args[2]
                previous = copy.deepcopy(manager.results[roles.RESEARCH])
                manager.client.call.return_value = {'sections': {roles.PARTS[0]: previous['sections'][roles.PARTS[0]]}, 'limitations': []}
                manager.specialist(roles.RESEARCH, {roles.PARTS[0]: ['Keep the actual guidance period.']})
                revised = manager.client.call.call_args.args[2]
            for ctx in (initial, revised):
                self.assertEqual(ctx['generation_guide']['source_discipline'], list(fresh.DISCIPLINE))
            self.assertIn('only these failed parts once', manager.client.call.call_args.args[1])
            self.assertEqual(manager.results[roles.RESEARCH]['insight'], previous['insight'])
            self.assertEqual(manager.client.call.call_count, 2)

    def test_incorrect_citation_still_fails_without_rewriting_insight(self):
        from insight_contract import insight_errors
        evidence = {'text.fictional.L8': {'kind': 'text', 'source_id': 'fictional:10-K.txt',
            'line': 8, 'text': 'Widget faces supply delays.'}}
        block = {'text': 'Insight: Widget faces supply delays. [10-K.txt, line 9]',
                 'evidence_ids': ['text.fictional.L8']}
        original = copy.deepcopy(block)
        self.assertTrue(insight_errors(block, evidence))
        self.assertEqual(block, original)

    def test_wrong_period_and_prior_comparison_still_need_independent_support(self):
        from test_semantic_target_reliability import SemanticTargetTests
        helper = SemanticTargetTests()
        for claim in ('Guidance covers the fiscal year ending January 31, 2031.',
                      'Quarterly guidance was reaffirmed against prior guidance.'):
            _, calls, accepted = helper.insight(claim,
                'Guidance covers the fiscal fourth quarter ending January 31, 2031.', supported=False)
            self.assertTrue(calls)
            self.assertFalse(accepted)

    def test_saved_nvidia_production_request_remains_in_scope(self):
        ctx = self.request('NVDA_2026-12-03_12-40-51_629123')
        self.assertTrue(ctx['evidence'])
        self.assertEqual(ctx['generation_guide']['source_discipline'], list(fresh.DISCIPLINE))

    def test_saved_veev_actual_serialized_request_stays_within_model_budget(self):
        folder = ROOT/'runs/desk/VEEV_2026-12-04_11-46-19_369333'
        if not folder.is_dir():
            self.skipTest('Optional read-only saved contract unavailable')
        with tempfile.TemporaryDirectory() as temp:
            client = agent_team.NodeClient('fictional-offline-key', Path(temp))
            with patch.object(agent_team.requests, 'post', side_effect=StoppedAtModelBoundary) as transport:
                with self.assertRaises(StoppedAtModelBoundary):
                    agent_team.TeamManager(folder, client).specialist(roles.RESEARCH)
            transport.assert_called_once()  # Intercepted boundary: zero requests.
            request = json.loads((Path(temp)/'research_analyst_1_input.json').read_text(encoding='utf-8'))
            self.assertIn('text.02c4973a1307.L26', request['context']['evidence'])
            self.assertIn('text.02c4973a1307.L27', request['context']['evidence'])

    def test_gui_standard_dispatch_only_changes_fresh_entrypoint(self):
        import agent_team_ui as ui
        import optimized_agent_team_ui as fast
        with tempfile.TemporaryDirectory() as temp:
            service = fast.RunService(root=Path(temp))
            for mode in ('analysis', 'live'):
                service._jobs['fictional'] = {'mode': mode}
                command = ui.command_for({'ticker': 'FICT', 'mode': mode}, service.root)
                original = list(command)
                with patch.object(ui.RunService, '_execute', return_value=None) as execute:
                    service._execute('fictional', command)
                sent = execute.call_args.args[1]
                self.assertEqual(Path(sent[3]).name, 'course_standard_run.py' if mode == 'analysis' else 'one_desk.py')
                self.assertEqual(sent[:3] + sent[4:], command[:3] + command[4:])
                self.assertEqual(command, original)

    def test_fresh_adapter_preserves_actual_fictional_completed_production_path(self):
        from test_one_desk_end_to_end import ProductionEndToEndTests
        ProductionEndToEndTests().test_fictional_completed_production_path()


if __name__ == '__main__':
    unittest.main()
