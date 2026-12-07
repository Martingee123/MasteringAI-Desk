"""Fictional offline checks for agent evidence use and the unchanged review gate."""

import unittest
from unittest.mock import Mock, patch
import copy
import tempfile
from pathlib import Path

import agent_team
import equity_desk
import research_roles as roles
from desk_evidence import EvidenceCatalog
from claim_validation import claim_errors
from insight_contract import insight_errors
from qualitative_review import QualitativeReviewError, require_review


def fictional_evidence():
    return {
        "text.fictional.L12": {
            "kind": "text",
            "text": "Fictional revenue increased during the reported period.",
            "source_id": "10-K:0000000001-26-000001:10-K.txt",
            "line": 12,
        },
        "calc.fictional.revenue_growth": {
            "kind": "calculation",
            "statement": "Fictional revenue growth calculation.",
            "value": 0.1,
            "unit": "fraction",
            "inputs": ["fact.fictional.current", "fact.fictional.prior"],
            "references": ["fact.fictional.current", "fact.fictional.prior"],
            "definition": "Fictional current divided by prior, less one.",
            "arithmetic": "110 / 100 - 1",
        },
        "peer_comparison.fictional": {
            "kind": "peer_comparison",
            "statement": "Fictional comparison statement.",
        },
    }


class AgentEvidenceDisciplineTests(unittest.TestCase):
    def _assert_semantic_rejection(self, text):
        # A fixture supplies the semantic verdict; test the production mandatory
        # review boundary, not an invented lexical entailment algorithm.
        from test_review_responsibilities import ReviewResponsibilityTests
        manager, _ = ReviewResponsibilityTests()._manager(
            {'code': 'unsupported_claim', 'text': 'sections["Overview"][0].text: ' + text + ' lacks support.'}, text=text)
        with self.assertRaises(QualitativeReviewError):
            require_review(manager.review())

    def test_supported_research_numeric_source_claim_keeps_exact_source_boundary(self):
        sentence = 'Fictional revenue was 110 million.'
        supplied = {'text.fictional.L12': {**fictional_evidence()['text.fictional.L12'],
                                           'text': sentence}}
        result = {'sections': {roles.PARTS[0]: [{'text': sentence,
                   'evidence_ids': ['text.fictional.L12']}]}, 'limitations': []}
        self.assertEqual(roles.validate_content(roles.RESEARCH, result, supplied)[roles.PARTS[0]], [])
        result['sections'][roles.PARTS[0]][0]['text'] = 'Fictional revenue was 120 million.'
        self.assertTrue(roles.validate_content(roles.RESEARCH, result, supplied)[roles.PARTS[0]])

    def test_research_permitted_peer_facts_are_not_rejected_as_subject_step_four(self):
        records = self._financial_catalog().records
        fact = copy.deepcopy(records['subject.revenue.current'])
        supplied = {'peer.FIC.revenue.current': fact}
        result = {'sections': {roles.PARTS[1]: [{'text': 'The peer reported revenue.',
                   'evidence_ids': list(supplied)}]}, 'limitations': []}
        self.assertEqual(roles.validate_content(roles.RESEARCH, result, supplied)[roles.PARTS[1]], [])
        result['sections'][roles.PARTS[1]][0]['evidence_ids'] = ['subject.revenue.current']
        errors = roles.validate_content(roles.RESEARCH, result, records)[roles.PARTS[1]]
        self.assertTrue(any('Research claims must select' in issue for issue in errors))

    def test_unavailable_metric_keeps_dependencies_without_duplicate_limitation_placement(self):
        supplied = self._financial_catalog().select({'subject.free_cash_flow'})
        self.assertIn('subject.capex.current', supplied)
        result = self._advisor_result('The selected measure is unavailable.', ref='subject.free_cash_flow')
        errors = roles.validate_content(roles.ADVISOR, result, supplied)
        self.assertFalse(any('Material required limitation omitted' in e for values in errors.values() for e in values))

    def test_research_peer_margin_requires_valid_numeric_inputs_and_peer_only_scope(self):
        fact = copy.deepcopy(self._financial_catalog().records['subject.revenue.current'])
        supplied = {
            'peer.FIC.operating_income.current': {**fact, 'val': 20},
            'peer.FIC.revenue.current': {**fact, 'val': 100},
            'peer.FIC.operating_margin': {
                'kind': 'calculation', 'value': 0.2, 'unit': 'fraction',
                'inputs': ['peer.FIC.operating_income.current', 'peer.FIC.revenue.current'],
                'references': ['peer.FIC.operating_income.current', 'peer.FIC.revenue.current'],
                'definition': 'Operating income / revenue.', 'arithmetic': '20 / 100'},
        }
        result = {'sections': {roles.PARTS[1]: [{'text': 'The peer reported an operating margin.',
                   'evidence_ids': ['peer.FIC.operating_margin']}]}, 'limitations': []}
        self.assertEqual(roles.validate_content(roles.RESEARCH, result, supplied)[roles.PARTS[1]], [])
        supplied['peer.FIC.operating_margin']['value'] = 0.9
        self.assertTrue(any('arithmetic' in issue for issue in
                            roles.validate_content(roles.RESEARCH, result, supplied)[roles.PARTS[1]]))
        supplied['peer.FIC.operating_margin']['inputs'] = ['subject.revenue.current']
        self.assertTrue(any('Research claims must select' in issue for issue in
                            roles.validate_content(roles.RESEARCH, result, supplied)[roles.PARTS[1]]))

    def test_advisor_revision_receives_previous_decision_with_its_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = agent_team.TeamManager.__new__(agent_team.TeamManager)
            manager.output = Path(directory)
            manager.catalog = self._financial_catalog()
            supplied = manager.catalog.select({'subject.revenue_growth'})
            previous = self._advisor_result('The company reported its results.')
            previous.update(direction='not computed', deciding_evidence_id='subject.revenue_growth',
                            reason_evidence_ids=['subject.revenue_growth'])
            manager.results = {roles.ADVISOR: previous}
            manager.supplied, manager.errors = {}, {}
            manager.advisor_context = Mock(return_value=({}, supplied))
            revised = copy.deepcopy(previous)
            revised['sections'] = {roles.PARTS[4]: previous['sections'][roles.PARTS[4]]}
            manager.client = Mock()
            manager.client.call.return_value = revised
            with patch.object(manager, 'enrich', side_effect=lambda role, value: value):
                manager.specialist(roles.ADVISOR, {roles.PARTS[4]: ['Reconcile the deciding reason.']})
            context = manager.client.call.call_args.args[2]
            decision = context['revision'][roles.PARTS[4]]['previous_decision']
            for key in ('thesis', 'thesis_evidence_ids', 'recommendation', 'reason',
                        'reason_evidence_ids', 'deciding_evidence_id', 'direction'):
                self.assertEqual(decision[key], previous[key])
            self.assertEqual(manager.results[roles.ADVISOR]['sections'][roles.PARTS[3]],
                             previous['sections'][roles.PARTS[3]])

    def test_all_four_role_prompts_prioritize_supported_evidence(self):
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR, roles.MANAGER):
            with self.subTest(role=role):
                prompt = roles.load_instructions(role).lower()
                self.assertIn("evidence", prompt)
                self.assertIn("unsupported", prompt)
                self.assertIn("insight", prompt)
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
            prompt = roles.load_instructions(role).lower()
            self.assertIn("financial numbers", prompt)
            self.assertIn("evidence ids", prompt)
            self.assertIn("sole insight", prompt)
            self.assertIn("faithful paraphrase", prompt)
        research = roles.load_instructions(roles.RESEARCH).lower()
        self.assertNotIn("result must include the calculated number", research)
        self.assertIn("do not derive annual or quarterly growth", research)

    def test_unsupported_numeric_claim_is_rejected(self):
        supplied = fictional_evidence()
        issues = claim_errors(
            "Revenue grew 45%.", ["text.fictional.L12"], supplied)
        self.assertTrue(any("numeric prose" in issue for issue in issues))

    def test_claim_without_citation_is_rejected(self):
        issues = claim_errors("The fictional business improved.", [], {})
        self.assertTrue(any("no supplied evidence ID" in issue for issue in issues))

    def test_unsupported_peer_comparison_is_rejected(self):
        self._assert_semantic_rejection('The company outperforms its peers on revenue growth.')

    def test_multiline_insight_fails_but_supported_paraphrase_is_allowed(self):
        supplied = fictional_evidence()
        malformed = {'text': 'Insight: Revenue improved.\n[10-K.txt, line 12]', 'evidence_ids': ['text.fictional.L12']}
        self.assertTrue(insight_errors(malformed, supplied))
        paraphrase = {'text': 'Insight: Revenue rose. [10-K.txt, line 12]', 'evidence_ids': ['text.fictional.L12']}
        self.assertEqual(insight_errors(paraphrase, supplied), [])

    def test_exact_evidence_supported_claim_and_insight_are_accepted(self):
        supplied = fictional_evidence()
        sentence = supplied["text.fictional.L12"]["text"]
        self.assertEqual(claim_errors(sentence, ["text.fictional.L12"], supplied), [])
        insight = {
            "text": f"Insight: {sentence} [10-K.txt, line 12]",
            "evidence_ids": ["text.fictional.L12"],
        }
        self.assertEqual(insight_errors(insight, supplied), [])

    def test_unsupported_causal_claim_is_rejected_by_mandatory_review(self):
        self._assert_semantic_rejection('The platform strategy caused the fictional revenue increase.')
        sentence = fictional_evidence()['text.fictional.L12']['text']
        self.assertEqual(claim_errors(sentence, ['text.fictional.L12'], fictional_evidence()), [])

    def _financial_catalog(self):
        source = 'https://www.sec.gov/Archives/edgar/data/1/000000000126000001/0000000001-26-000001-index.html'
        fact = lambda value, tag, end: {
            'kind': 'xbrl_fact', 'ticker': 'FIC', 'val': value, 'unit': 'USD',
            'accn': '0000000001-26-000001', 'tag': 'us-gaap:' + tag, 'form': '10-K',
            'start': '2025-01-01', 'end': end, 'filing_url': source, 'label': tag,
        }
        current = fact(110, 'RevenueFromContractWithCustomerExcludingAssessedTax', '2025-12-31')
        prior = fact(100, 'RevenueFromContractWithCustomerExcludingAssessedTax', '2024-12-31')
        missing_capex = {'kind': 'missing_input', 'label': 'PP&E purchases (current annual input)',
                         'reason': 'No exact-period PP&E purchases fact for 2025-01-01 through 2025-12-31.',
                         'required_for': [roles.FINANCIAL, roles.ADVISOR]}
        records = {
            'subject.revenue.current': current,
            'subject.revenue.prior': prior,
            'subject.capex.current': missing_capex,
        }
        metrics = {
            'subject.revenue_growth': {
                'value': 0.1, 'arithmetic': '110 / 100 - 1', 'unit': 'fraction', 'reason': None,
                'inputs': ['subject.revenue.current', 'subject.revenue.prior'],
                'definition': 'Fictional current annual revenue / prior annual revenue - 1.',
            },
            'subject.free_cash_flow': {
                'value': None, 'arithmetic': 'N/A - N/A', 'unit': 'USD',
                'reason': 'missing aligned inputs: PP&E purchases unavailable for the current annual period',
                'inputs': ['subject.cash_from_operations.current', 'subject.capex.current'],
                'definition': 'Operating cash flow minus PP&E purchases.',
            },
        }
        financial = {'company': {'ticker': 'FIC'}, 'facts': records, 'metrics': metrics,
                     'step4_facts': list(records), 'step5_metrics': list(metrics),
                     'step6_quarter': {}, 'step7_peers': {}, 'definition_sources': {}}
        return EvidenceCatalog({}, {'company': {'ticker': 'FIC'}, 'sources': {}}, financial)

    def test_advisor_receives_all_deterministic_calculations_independent_of_upstream_citations(self):
        manager = agent_team.TeamManager.__new__(agent_team.TeamManager)
        manager.catalog = self._financial_catalog()
        manager.analyst_context = Mock(return_value={
            roles.RESEARCH: {'cited_evidence': {}},
            roles.FINANCIAL: {'cited_evidence': {}},
        })
        context, supplied = manager.advisor_context()
        self.assertIn('subject.revenue_growth', supplied)
        self.assertIn('subject.free_cash_flow', supplied)
        self.assertIn('subject.revenue.current', supplied)
        self.assertIn('subject.revenue.prior', supplied)
        self.assertIn('subject.capex.current', supplied)
        self.assertIn('subject.revenue_growth', context['_deterministic_evidence'])
        self.assertEqual(supplied['subject.revenue_growth']['value'], 0.1)
        self.assertEqual(supplied['subject.revenue_growth']['inputs'],
                         ['subject.revenue.current', 'subject.revenue.prior'])
        choices = roles.analyst_schema(roles.ADVISOR, supplied)['properties']['deciding_evidence_id']['enum']
        self.assertIn('subject.revenue_growth', choices)
        self.assertNotIn('subject.free_cash_flow', choices)

    def test_prompts_match_deterministic_handoff_and_material_limitation_contract(self):
        advisor = roles.load_instructions(roles.ADVISOR)
        self.assertIn('_deterministic_evidence', advisor)
        self.assertNotIn('outputs in context are my entire evidence universe', advisor)
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR, roles.MANAGER):
            prompt = roles.load_instructions(role)
            self.assertIn('material', prompt)
            self.assertIn('irrelevant limitations', prompt)

    def test_empty_peer_data_is_an_explicit_run_limitation(self):
        catalog = self._financial_catalog()
        status = catalog.records['missing.peer_data']
        self.assertEqual(status['status'], 'not_supplied')
        self.assertIn('peer comparisons are unavailable', status['statement'])
        scaffold = roles.evidence_scaffold(catalog.select(catalog.financial_ids), roles.ADVISOR,
                                          catalog.records)
        self.assertEqual(scaffold['peer_data_status']['status'], 'unavailable')
        self.assertIn('missing.peer_data', scaffold['limitation_ids_and_reasons'])

    def test_fcf_unavailability_names_missing_ppe_input_and_keeps_definition(self):
        concepts = {}
        for name, label, tag, value in (
                ('revenue', 'Revenue', 'RevenueFromContractWithCustomerExcludingAssessedTax', 100),
                ('operating_income', 'Operating income', 'OperatingIncomeLoss', 20),
                ('net_income', 'Net income', 'NetIncomeLoss', 10),
                ('equity', 'Equity', 'StockholdersEquity', 50),
                ('long_term_debt', 'Long-term debt', 'LongTermDebtNoncurrent', 5),
                ('current_debt', 'Current debt', 'LongTermDebtCurrent', 1),
                ('cash_from_operations', 'Cash from operations', 'NetCashProvidedByUsedInOperatingActivities', 30),
                ('diluted_eps', 'Diluted EPS', 'EarningsPerShareDiluted', 2)):
            row = {'val': value, 'tag': 'us-gaap:' + tag, 'start': '2025-01-01', 'end': '2025-12-31'}
            concepts[name] = {'label': label, 'selected_tag': row['tag'], 'current': row, 'prior': row}
        concepts['capex'] = {'label': 'Additions to property and equipment',
                             'selected_tag': 'us-gaap:PaymentsToAcquirePropertyPlantAndEquipment',
                             'latest_available_end': None, 'current': None, 'prior': None}
        facts = {'currency': 'USD', 'current_period': {'start': '2025-01-01', 'end': '2025-12-31'},
                 'prior_period': {'start': '2024-01-01', 'end': '2024-12-31'}, 'concepts': concepts}
        fcf = equity_desk.calculate(facts, price=20)['free_cash_flow']
        self.assertIsNone(fcf['value'])
        self.assertIn('Additions to property and equipment', fcf['reason'])
        self.assertIn('2025-01-01 through 2025-12-31', fcf['reason'])
        self.assertIn('PaymentsToAcquirePropertyPlantAndEquipment', fcf['reason'])
        self.assertIn('PP&E-only capex definition retained', fcf['reason'])

    def test_contradictory_recommendation_review_remains_fail_closed(self):
        review = {part: {"passed": True, "issues": []} for part in roles.PARTS}
        review["Investment Recommendation"] = {
            "passed": False,
            "issues": ["Fictional recommendation contradicts its deciding evidence."],
        }
        with self.assertRaises(QualitativeReviewError):
            require_review({"checks": review})

    @staticmethod
    def _advisor_inputs():
        source = {
            "kind": "text", "text": "Fictional company reported its annual results.",
            "source_id": "10-K:0000000001-26-000001:10-K.txt", "line": 12,
        }
        return {
            "text.fictional.L12": source,
            "missing.peer_data": {
                "kind": "missing_input", "label": "Peer data",
                "reason": "No peer companies were supplied; peer comparisons are unavailable.",
                "required_for": [roles.ADVISOR],
            },
            "subject.capex.current": {
                "kind": "missing_input", "label": "Current annual PP&E purchases",
                "reason": "No exact-period PP&E purchases fact was selected.",
                "required_for": [roles.ADVISOR],
            },
        }

    @staticmethod
    def _advisor_result(text, *, limitations=None, ref="text.fictional.L12"):
        block = {"text": text, "evidence_ids": [ref]}
        return {
            "sections": {
                roles.PARTS[3]: [block],
                roles.PARTS[4]: [block],
            },
            "limitations": list(limitations or []),
            "deciding_evidence_id": None,
            "recommendation": "Hold",
            "thesis": text,
            "thesis_evidence_ids": [ref],
            "reason": text,
            "reason_evidence_ids": [ref],
        }

    def test_unsupported_peer_claim_is_reviewed_regardless_of_limitation_field(self):
        self._assert_semantic_rejection('The company outperforms its peers.')

    def test_unsupported_fcf_claim_is_reviewed_regardless_of_limitation_field(self):
        self._assert_semantic_rejection('Free cash flow is strong despite missing cash-flow evidence.')

    def test_irrelevant_limitation_is_not_required_in_unrelated_advisor_parts(self):
        supplied = self._advisor_inputs()
        result = self._advisor_result("Fictional company reported its annual results.")
        result["sections"][roles.PARTS[3]] = [{
            "text": "Fictional company reported its annual results.",
            "evidence_ids": ["text.fictional.L12"],
        }]
        result["sections"][roles.PARTS[4]] = [{
            "text": "Fictional company reported its annual results.",
            "evidence_ids": ["text.fictional.L12"],
        }]
        errors = roles.validate_content(roles.ADVISOR, result, supplied)
        self.assertFalse(any("Material required limitation omitted" in issue
                             for part_errors in errors.values() for issue in part_errors))

    def test_research_interpretation_is_reviewed_against_text_not_forced_calculator_wording(self):
        supplied = {'text.fictional.L12': fictional_evidence()['text.fictional.L12']}
        self.assertEqual(claim_errors('Revenue growth improved.', list(supplied), supplied), [])
        self._assert_semantic_rejection('Growth proves durable competitive superiority.')

    def test_unsupported_segment_classification_is_rejected(self):
        self._assert_semantic_rejection('The platform is a separate reportable segment.')

    def test_unsupported_compound_inference_is_rejected_without_keyword_bans(self):
        self._assert_semantic_rejection('The platform caused all revenue growth and guarantees future outperformance.')

    def test_exact_sourced_segment_quote_remains_valid(self):
        sentence = "The fictional filing identifies Widget as a reportable segment."
        supplied = {"text.fictional.L15": {"kind": "text", "text": sentence,
                                             "source_id": "10-K:fictional", "line": 15}}
        self.assertEqual(claim_errors(sentence, ["text.fictional.L15"], supplied), [])

    def test_revision_guidance_preserves_meaning_without_verbatim_requirements(self):
        guidance = agent_team.revision_guidance(roles.RESEARCH).casefold()
        self.assertIn('paraphrases are allowed', guidance)
        self.assertIn('do not invent', guidance)
        self.assertNotIn('exact supplied filing sentence', guidance)
        self.assertIn('recommendation', agent_team.revision_guidance(roles.ADVISOR))

    def test_supported_calculation_statement_remains_accepted(self):
        supplied = {
            "fact.current": {"kind": "xbrl_fact", "val": 110, "unit": "USD", "accn": "0000000001-26-000001",
                             "tag": "us-gaap:Revenue", "form": "10-K", "end": "2025-12-31", "filing_url": "fictional"},
            "fact.prior": {"kind": "xbrl_fact", "val": 100, "unit": "USD", "accn": "0000000001-26-000001",
                           "tag": "us-gaap:Revenue", "form": "10-K", "end": "2024-12-31", "filing_url": "fictional"},
            "calc.revenue_growth": {"kind": "calculation", "statement": "Revenue growth was 10%.", "value": 0.1,
                                     "unit": "fraction", "inputs": ["fact.current", "fact.prior"],
                                     "references": ["fact.current", "fact.prior"], "definition": "Current / prior - 1.",
                                     "arithmetic": "110 / 100 - 1"},
        }
        result = {"text": "Revenue growth was 10%.", "evidence_ids": ["calc.revenue_growth"]}
        self.assertEqual(claim_errors(result["text"], result["evidence_ids"], supplied), [])

    def test_one_revision_limit_remains_enforced(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        class Response:
            ok = True
            def json(self):
                return {"choices": [{"finish_reason": "stop", "message": {"content": '{"answer":"ok"}'}}]}

        with tempfile.TemporaryDirectory() as directory:
            client = agent_team.NodeClient("fictional-key", directory)
            schema = {"type": "object", "properties": {"answer": {"type": "string"}},
                      "required": ["answer"], "additionalProperties": False}
            with patch("agent_team.requests.post", return_value=Response()) as post:
                client.call(roles.RESEARCH, "fictional task", {}, schema)
                client.call(roles.RESEARCH, "bounded revision", {}, schema)
                with self.assertRaises(roles.RoleError):
                    client.call(roles.RESEARCH, "third attempt", {}, schema)
            self.assertEqual(post.call_count, 2)

    def test_material_limitation_feedback_uses_one_bounded_revision(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock, patch

        initial_checks = {part: {"passed": True, "issues": []} for part in roles.PARTS}
        issue = ("Material required limitation omitted for this claim: subject.capex.current. "
                 "Add the supplied limitation ID or remove/qualify the dependent claim.")
        initial_checks[roles.PARTS[3]] = {"passed": False, "issues": [issue]}
        final_checks = {part: {"passed": True, "issues": []} for part in roles.PARTS}

        with tempfile.TemporaryDirectory() as directory, patch("agent_team.freeze_view"):
            manager = agent_team.TeamManager.__new__(agent_team.TeamManager)
            manager.output = Path(directory)
            manager.results = {roles.ADVISOR: {}}
            manager.review = Mock(side_effect=[{"checks": initial_checks}, {"checks": final_checks}])
            manager.specialist = Mock()
            manager.compile_report = Mock(return_value="fictional report")
            manager.catalog = Mock()
            manager.catalog.snapshot.return_value = {}
            manager.supplied = {}
            self.assertEqual(manager.finish(), "fictional report")
            manager.specialist.assert_called_once_with(
                roles.ADVISOR, {roles.PARTS[3]: [issue]})


if __name__ == "__main__":
    unittest.main()
