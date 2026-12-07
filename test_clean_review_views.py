"""Display-only projections of real saved review records; no workflow calls."""
import copy
import json
from pathlib import Path
import unittest

import gui_status_views as gui

RUN = Path('runs/desk/VEEV_2026-12-05_13-28-39_003917')


class CleanReviewTests(unittest.TestCase):
    def test_saved_review_statuses_and_every_finding_survive_projection(self):
        read = lambda name: json.loads((RUN/name).read_text(encoding='utf-8'))
        data = {'review': read('review_final.json'), 'facts': read('facts.json'),
                'metrics': read('metrics.json'), 'health': read('financial_health.json')}
        original = copy.deepcopy(data)
        view = gui.dashboard_data(data, 'REVIEW_REQUIRED')
        self.assertEqual(view['status'], 'REVIEW_REQUIRED')
        expected = data['review']['checks']
        self.assertEqual(len(view['analysis_raw_findings']), 8)
        for section in view['qualitative_sections']:
            saved = expected[section['section']]
            self.assertIs(section['passed'], saved['passed'])
            self.assertEqual(section['disposition'], saved['disposition'])
        raw = [item['explanation'] for item in view['analysis_raw_findings']]
        projected = [item['explanation'] for group in view['analysis_notices']
                     for item in group.get('raw_findings', [])]
        self.assertCountEqual(raw, projected)
        self.assertEqual(sum(not n['blocking'] for n in view['analysis_notices']), 3)
        self.assertEqual(data, original)

    def test_same_field_does_not_prove_duplicate_cause(self):
        first = {'section': 'Overview', 'blocking': True,
                 'explanation': 'sections["Overview"][0].text: Wrong period.'}
        second = {**first, 'explanation': 'sections["Overview"][0].text: Wrong currency.'}
        self.assertEqual(len(gui.group_findings([first, second])), 2)
        groups = gui.group_findings([first, first, second])
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]['finding_count'], 2)
        self.assertEqual(groups[0]['raw_findings'], [first | {'field':'sections["Overview"][0].text'}] * 2)

    def test_approved_notes_are_preserved_separately_from_missing_inputs(self):
        data = {'review': {'checks': {'Overview': {'passed': True,
                'disposition': 'APPROVED_WITH_NOTES', 'issues': [],
                'notes': [{'text': 'Saved presentation note.', 'code': 'presentation'}]}}}}
        view = gui.dashboard_data(data)
        self.assertEqual(view['review_notes'][0]['explanation'], 'Saved presentation note.')
        self.assertEqual(view['review_notes'][0]['original_finding'],
                         data['review']['checks']['Overview']['notes'][0])
        self.assertTrue(view['qualitative_sections'][0]['passed'])


if __name__ == '__main__':
    unittest.main()
