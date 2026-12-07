"""Read-only saved failure reproduction and fictional status separation."""
import copy
import json
from pathlib import Path
import threading
import time
import unittest

import desk_verifier
import fresh_date_verification as dates
import optimized_agent_team_ui as fast
from gui_status_views import dashboard_data

ROOT=Path(__file__).parent
FAILED=ROOT/'runs/desk/VEEV_2026-12-04_21-54-58_751324'


class FailureStatusTests(unittest.TestCase):
    def test_actual_saved_failure_is_completion_gate_not_budget_or_coordinator(self):
        if not FAILED.exists():self.skipTest('Optional saved fixture unavailable')
        read=lambda name:json.loads((FAILED/name).read_text(encoding='utf-8'))
        self.assertTrue(all(c['passed'] for c in read('review_final.json')['checks'].values()))
        self.assertTrue(all(c['mark']=='correct' for c in read('verifier_code_checks.json')))
        budget=read('fresh_request_budget.json')
        self.assertEqual(budget['requests_sent'],6)
        self.assertGreater(budget['remaining_seconds_at_checkpoint'],700)
        self.assertEqual(read('research_analyst_correction_audit.json')['status'],'accepted')
        negative={k for k,v in read('verifier_semantic_results.json')['checks'].items() if not v['supported']}
        self.assertEqual(negative,{'number_26','number_27','number_83'})
        with self.assertRaisesRegex(ValueError,'unresolved numerical or semantic findings'):
            desk_verifier.require_verified_completion(FAILED)
        self.assertFalse((FAILED/'desk_manifest.json').exists())
        findings=fast.saved_gate_findings(FAILED)
        self.assertEqual(len(findings),3)
        advisor=next(f for f in findings if 'number_83' in f['field'])
        self.assertEqual(advisor['section'],'Investment Recommendation')
        self.assertEqual(advisor['responsible_role'],'Investment Advisor')

    def test_exact_saved_fiscal_list_metadata_repair_preserves_span_value_and_checks(self):
        if not FAILED.exists():self.skipTest('Optional saved fixture unavailable')
        rows=json.loads((FAILED/'verifier_code_checks.json').read_text(encoding='utf-8'))
        saved=next(row for row in rows if row['id']=='number_26')
        source=(FAILED/saved['file']).read_text(encoding='utf-8').splitlines()[682]
        self.assertEqual(source,saved['quote'])
        dates.install()
        verifier=desk_verifier.Verifier(None)
        verifier.meaning_metadata=verifier.precise_targets=True
        token=dates.ACTIVE.set(True)
        try:
            checks=verifier.target_checks(source,source,True,file=saved['file'],quote=source,
                source='10-K.txt: line 683',period=saved['period'],definition=saved['definition'],
                binding={'quotation':saved['source_binding']['quotation']})
        finally:dates.ACTIVE.reset(token)
        for old in [r for r in rows if r['id'] in ('number_26','number_27')]:
            target=old['source_binding']['target']
            new=next(c['source_binding']['target'] for c in checks if c['source_binding']['target']['start']==target['start'])
            self.assertEqual(new['text'],target['text'])
            self.assertEqual(new['end'],target['end'])
            self.assertEqual(new['kind'],'reporting_period')
            self.assertEqual(new['meaning']['period_end'],target['text']+'-01-31')
        # Actual independent negative answers remain immutable and blocking.
        with self.assertRaises(ValueError):desk_verifier.require_verified_completion(FAILED)

    def test_year_list_parser_never_masks_amounts_or_invented_source_context(self):
        for text in ('Income was $2025 and $2024 million.',
                     'Revenue in 2025 and 2024 grew.',
                     'Fiscal years ended February 30, 2025, and 2024.',
                     'Fiscal years ended January 31, 2025, and 2024 million.'):
            self.assertEqual(dates.listed_fiscal_years(text),[],text)
        self.assertEqual([p['year'] for p in dates.listed_fiscal_years(
            'Fiscal years ended January 31, 2031, 2030, and 2029.')],['2031','2030','2029'])

    def test_live_snapshot_separates_execution_from_approval_without_changing_status(self):
        service=fast.RunService.__new__(fast.RunService)
        service._lock=threading.Lock()
        service._active=None
        for status,blocked,execution,approval in [('failed',True,'completed','unapproved'),
                ('failed',False,'failed','not_established'),('review_required',False,'completed','unapproved'),
                ('completed',False,'completed','verified'),('running',False,'running','not_established')]:
            service._jobs={'fictional':{'id':'fictional','status':status,'approval_blocked':blocked,
                '_started':time.monotonic(),'_stage_started':None}}
            view=service.snapshot('fictional')
            self.assertEqual(view['status'],status)
            self.assertEqual(view['execution_status'],execution)
            self.assertEqual(view['approval_status'],approval)

    def test_invalid_source_checks_cannot_be_overridden_by_period_metadata(self):
        dates.install()
        verifier=desk_verifier.Verifier(None)
        verifier.meaning_metadata=verifier.precise_targets=True
        source='For fiscal years ended January 31, 2031, 2030, and 2029, income was $2025 million.'
        token=dates.ACTIVE.set(True)
        try:
            rows=verifier.target_checks(source,source,False,file='fiction.txt',quote=source,
                source='fiction.txt: line 1',period='Fictional period',definition='Source-bound statement',
                binding={'quotation':{'file':'fiction.txt','line':1,'sha256':'invalid'}})
        finally:dates.ACTIVE.reset(token)
        self.assertTrue(all(row['mark']=='unsupported' for row in rows))
        money=next(row for row in rows if row['source_binding']['target']['start']==source.index('$2025')+1)
        self.assertEqual(money['source_binding']['target']['kind'],'financial_number')

    def test_code_owned_gate_message_is_classified_but_api_error_is_technical(self):
        for line,blocked in [('Error: Agent team: Independent verification has unresolved numerical or semantic findings; completed publication is blocked.',True),
                             ('Error: Agent team: Verifier: API connection failed (ReadTimeout); no automatic retry.',False)]:
            service=fast.RunService.__new__(fast.RunService)
            service._lock=threading.RLock()
            service._jobs={'fictional':{'_started':time.monotonic(),'stages':[],'stage':None}}
            service._consume_line('fictional',line)
            self.assertEqual(service._jobs['fictional'].get('approval_blocked',False),blocked)

    def test_optional_inputs_are_not_blocking_but_negative_gates_are(self):
        data={'metrics':{'pe':{'value':None,'reason':'Annual EPS unavailable'},
                         'free_cash_flow':{'value':None,'reason':'Aligned CapEx unavailable'}},
              'review':{'checks':{'Overview':{'passed':False,'issues':['Unsupported market claim']}}},
              'semantic':{'checks':{'claim_1':{'supported':False,'reason':'Wrong reporting period'}}},
              'marks':[{'mark':'unsupported'}], 'view':{'original_view':{'recommendation':'Buy'}}}
        before=copy.deepcopy(data)
        view=dashboard_data(data,'REVIEW_REQUIRED')
        self.assertEqual(view['status'],'REVIEW_REQUIRED')
        self.assertIsNone(view['recommendation'])
        notices=view['analysis_notices']
        self.assertEqual(sum(not n['blocking'] for n in notices),2)
        self.assertEqual(sum(n['blocking'] for n in notices),2)
        self.assertEqual(view['verification_details'][1]['value'],'0/1 correct')
        self.assertEqual(view['verification_details'][2]['value'],'0/1 supported')
        self.assertEqual(data,before)


if __name__=='__main__':unittest.main()
