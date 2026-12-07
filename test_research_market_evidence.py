"""Fictional citation-binding cases; review judgments are offline fixtures.

These exercise the existing review boundary, not a new lexical support checker.
"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_team
import research_roles as roles
from qualitative_review import require_review, QualitativeReviewError

INSTRUCTION = (
    "Each block containing a quantitative market description must select, in that block's evidence_ids, "
    "the exact supplied record supporting that description; evidence cited only in another block or Insight "
    "does not bind it. If no eligible record supports the description, omit it or qualify it to what the eligible evidence supports."
)


class ResearchMarketEvidenceTests(unittest.TestCase):
    def review_case(self, refs, *, unsupported=False, elsewhere=False):
        from test_review_responsibilities import ReviewResponsibilityTests
        claim = ('Widget serves several trillion-dollar end markets.' if unsupported else
                 'Widget serves several multi-billion-dollar end markets.')
        finding = None if refs == ['text.fictional.L2'] and not unsupported else {
            'code': 'unsupported_claim',
            'text': 'sections["Overview"][0].text: The quantitative market description lacks supporting evidence in this block.'}
        manager, _ = ReviewResponsibilityTests()._manager(finding, text=claim)
        manager.catalog.records['text.fictional.L2'] = {'kind': 'text', 'source_id': 'fictional', 'line': 2,
            'text': 'Widget serves several multi-billion-dollar end markets.'}
        manager.results[roles.RESEARCH]['sections'][roles.PARTS[0]][0]['evidence_ids'] = refs
        manager.results[roles.RESEARCH]['sections'][roles.PARTS[1]] = [{
            'text': 'Widget serves several multi-billion-dollar end markets.' if elsewhere else 'Fictional business develops tools.',
            'evidence_ids': ['text.fictional.L2'] if elsewhere else ['text.fictional.L1']}]
        manager.results[roles.RESEARCH] = manager.enrich(roles.RESEARCH, manager.results[roles.RESEARCH])
        before = copy.deepcopy(manager.results)
        review = manager.review()
        self.assertEqual(manager.results, before)
        context = manager.client.call.call_args.args[2]
        block = context['outputs'][roles.RESEARCH]['sections'][roles.PARTS[0]][0]
        self.assertEqual(block['evidence_ids'], refs)
        return review, context

    def test_supported_market_description_selects_direct_same_block_record(self):
        review, context = self.review_case(['text.fictional.L2'])
        self.assertTrue(require_review(review))
        self.assertIn('text.fictional.L2', context['supplied_evidence'])

    def test_missing_block_level_evidence_remains_unapproved(self):
        review, _ = self.review_case([])
        with self.assertRaises(QualitativeReviewError):
            require_review(review)

    def test_a_real_citation_does_not_approve_unsupported_quantitative_meaning(self):
        review, _ = self.review_case(['text.fictional.L2'], unsupported=True)
        with self.assertRaises(QualitativeReviewError):
            require_review(review)

    def test_evidence_only_in_another_block_does_not_bind_overview(self):
        review, context = self.review_case(['text.fictional.L1'], elsewhere=True)
        self.assertIn('text.fictional.L2', context['supplied_evidence'])
        self.assertNotIn('text.fictional.L2', context['outputs'][roles.RESEARCH]['sections'][roles.PARTS[0]][0]['evidence_ids'])
        self.assertIn('text.fictional.L2', context['outputs'][roles.RESEARCH]['sections'][roles.PARTS[1]][0]['evidence_ids'])
        with self.assertRaises(QualitativeReviewError):
            require_review(review)

    def test_instruction_reaches_initial_and_revision_without_id_insertion(self):
        from test_agent_generation_guide import GenerationGuideTests
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            helper = GenerationGuideTests()
            manager = helper.manager(folder)
            manager.catalog.records.update({
                'text.fictional.L9': {'kind': 'text', 'source_id': 'fictional:10-K.txt', 'line': 9,
                    'text': 'Widget serves several multi-billion-dollar end markets.'},
                'text.fictional.L10': {'kind': 'text', 'source_id': 'fictional:10-K.txt', 'line': 10,
                    'text': 'Widget develops tools.'}})
            initial = helper.research_result()
            initial['sections'][roles.PARTS[0]][0] = {
                'text': 'Widget serves several multi-billion-dollar end markets.', 'evidence_ids': ['text.fictional.L10']}
            revised = {'sections': {roles.PARTS[0]: [{
                'text': initial['sections'][roles.PARTS[0]][0]['text'], 'evidence_ids': ['text.fictional.L9']}]}, 'limitations': []}

            class Response:
                ok = True
                def __init__(self, result): self.result = result
                def json(self):
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(self.result)}}]}

            manager.client = agent_team.NodeClient('unused-fictional-key', folder)
            with patch.object(agent_team, 'research_evidence_ids', return_value=set(manager.catalog.records) & {
                    'text.fictional.L8', 'text.fictional.L9', 'text.fictional.L10'}), \
                    patch('agent_team.requests.post', side_effect=[Response(initial), Response(revised)]) as post:
                manager.specialist(roles.RESEARCH)
                self.assertEqual(manager.results[roles.RESEARCH]['sections'][roles.PARTS[0]][0]['evidence_ids'], ['text.fictional.L10'])
                previous_insight = copy.deepcopy(manager.results[roles.RESEARCH]['insight'])
                manager.specialist(roles.RESEARCH, {roles.PARTS[0]: ['Bind the market description to its direct supplied source.']})
                self.assertEqual(post.call_count, 2)
                for call in post.call_args_list:
                    self.assertIn(INSTRUCTION, call.kwargs['json']['messages'][0]['content'])
                for attempt, result in ((1, initial), (2, revised)):
                    instructions = json.loads((folder/f'research_analyst_{attempt}_instructions.json').read_text(encoding='utf-8'))
                    self.assertIn(INSTRUCTION, instructions['instructions'])
                    saved = json.loads((folder/f'research_analyst_{attempt}_output.json').read_text(encoding='utf-8'))
                    self.assertEqual(saved, result)
                self.assertEqual(manager.results[roles.RESEARCH]['sections'][roles.PARTS[0]][0]['evidence_ids'], ['text.fictional.L9'])
                self.assertEqual(manager.results[roles.RESEARCH]['insight'], previous_insight)


if __name__ == '__main__':
    unittest.main()
