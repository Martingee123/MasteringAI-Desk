"""Fictional issuer through real One Desk stages, with service-call fixtures.

No successful saved issuer evidence is reused. SEC HTTP, LSEG SDK service calls
and model HTTP are the only service substitutions. GUI IPC replays the *actual*
captured CLI output; it does not invent a success marker or report artifact.
"""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd
import requests

import one_desk
import agent_team_ui as ui
import research_roles as roles
from test_insight_verifier_compatibility import target_echo

ROOT = Path(__file__).parent
ISSUER = 'Fictional Integration Devices Inc.'
TICKER = 'FICT'
CIK = '0000000042'
CLAIM = 'Revenue includes recurring customer service contracts.'
BUSINESS = 'Fictional Integration Devices develops industrial tools.'
INSIGHT_CLAIM = 'Annual operating income was USD 24 million in fiscal 2025.'
BAD_ARITHMETIC = 'Operating margin is 25%, defined as operating income "USD 24 million" divided by revenue "USD 120 million".'


def read(folder, name):
    return json.loads((folder/name).read_text(encoding='utf-8'))


def response(url, payload):
    result = requests.Response()
    result.status_code, result.url, result.encoding = 200, url, 'utf-8'
    result._content = (json.dumps(payload) if isinstance(payload, dict) else payload).encode('utf-8')
    return result


class FictionalServices:
    """Scripted external replies; real validators decide acceptance."""
    def __init__(self, root, mode='valid'):
        self.root, self.mode = root, mode
        self.http_calls, self.model_calls, self.lseg_calls = [], [], []
        self.urls = self.sec_documents()

    def sec_documents(self):
        base = 'https://www.sec.gov/Archives/edgar/data/42/'
        rows = []
        urls = {'https://www.sec.gov/files/company_tickers.json': {
            '0': {'ticker': TICKER, 'cik_str': 42, 'title': ISSUER}}}
        annual = '<html><body>' + ''.join('<p>'+line+'</p>' for line in (
            'Explicitly fictional test filing', 'Item 1. Business', 'Business', BUSINESS, CLAIM, INSIGHT_CLAIM,
            'The service agreement expires at the end of its contractual term.',
            'Item 1A. Risk Factors', 'Supply interruptions may delay deliveries.',
            'Item 7. Management Discussion and Analysis', CLAIM, INSIGHT_CLAIM, 'Item 8. Financial Statements')) + '</body></html>'
        if self.mode == 'numeric':
            # Adversarial provider text deliberately contradicts arithmetic.
            # Source presence and a positive model judgment cannot make it true.
            annual = annual.replace('<p>Item 1A.', '<p>'+BAD_ARITHMETIC+'</p><p>Item 1A.')
        for form, accn, filed, report_date, content in (
            ('10-K', '0000000042-26-000001', '2026-02-10', '2025-12-31', annual),
            ('10-Q', '0000000042-26-000002', '2026-05-05', '2026-03-31', '<html><p>Explicitly fictional quarterly filing.</p><p>'+CLAIM+'</p></html>'),
            ('8-K', '0000000042-26-000003', '2026-05-06', '2026-03-31', '<html><p>Item 2.02 Results of Operations.</p><p>Explicitly fictional earnings exhibit furnished.</p></html>'),
        ):
            directory = base+accn.replace('-', '')+'/'
            rows.append({'form': form, 'accessionNumber': accn, 'filingDate': filed,
                         'reportDate': report_date, 'primaryDocument': 'primary.html',
                         'items': '2.02' if form == '8-K' else ''})
            urls[directory+'primary.html'] = content
            exhibit = '<tr><td>2</td><td>Earnings release</td><td><a href="release.html">release</a></td><td>EX-99.1</td></tr>' if form == '8-K' else ''
            urls[directory+accn+'-index.html'] = '<html><div class="infoHead">Accepted</div><div class="info">'+filed+' 17:00:00</div><table class="tableFile"><tr><td>1</td><td>Primary</td><td><a href="primary.html">primary</a></td><td>'+form+'</td></tr>'+exhibit+'</table></html>'
            if form == '8-K':
                urls[directory+'release.html'] = '<html><p>Fictional Integration Devices announces quarterly results.</p><p>Quarter ended March 31, 2026; amounts in USD millions except per share.</p><p>Revenue | 32</p><p>Diluted earnings per share | 0.48</p></html>'
        urls[f'https://data.sec.gov/submissions/CIK{CIK}.json'] = {
            'cik': 42, 'name': ISSUER, 'filings': {'recent': {k: [r[k] for r in rows] for k in rows[0]}, 'files': []}}
        facts = {}
        values = {
            'Revenues': (120_000_000, 100_000_000), 'OperatingIncomeLoss': (24_000_000, 20_000_000),
            'NetIncomeLoss': (18_000_000, 15_000_000), 'EarningsPerShareDiluted': (1.8, 1.5),
            'StockholdersEquity': (90_000_000, 75_000_000), 'LongTermDebtNoncurrent': (20_000_000, 18_000_000),
            'LongTermDebtCurrent': (5_000_000, 4_000_000), 'NetCashProvidedByUsedInOperatingActivities': (30_000_000, 25_000_000),
            'PaymentsToAcquirePropertyPlantAndEquipment': (8_000_000, 7_000_000),
            'DepreciationDepletionAndAmortization': (4_000_000, 3_000_000),
            'CommonStockSharesOutstanding': (10_000_000, 10_000_000)}
        for tag, amounts in values.items():
            unit = 'USD/shares' if tag == 'EarningsPerShareDiluted' else 'shares' if tag == 'CommonStockSharesOutstanding' else 'USD'
            records = []
            for year, amount in zip((2025, 2024), amounts):
                row = {'end': f'{year}-12-31', 'val': amount, 'accn': '0000000042-26-000001',
                       'fy': 2025, 'fp': 'FY', 'form': '10-K', 'filed': '2026-02-10'}
                if tag not in ('StockholdersEquity', 'LongTermDebtNoncurrent', 'LongTermDebtCurrent', 'CommonStockSharesOutstanding'):
                    row['start'] = f'{year}-01-01'
                records.append(row)
            facts[tag] = {'units': {unit: records}}
        urls[f'https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json'] = {
            'cik': 42, 'entityName': ISSUER, 'facts': {'us-gaap': facts}}
        return urls

    def get(self, session, url, **kwargs):
        self.http_calls.append(url)
        if url not in self.urls:
            raise AssertionError('Unscripted SEC URL: '+url)
        return response(url, self.urls[url])

    def model(self, url, **kwargs):
        if url != roles.ENDPOINT:
            raise AssertionError('Unexpected model endpoint')
        body = kwargs['json']
        envelope = json.loads(body['messages'][1]['content'])
        context, schema = envelope['context'], envelope['expected_output']
        props = schema['properties']
        self.model_calls.append(copy.deepcopy(envelope))
        if self.mode == 'technical':
            raise requests.ConnectionError('Fictional transport secret must not appear in GUI')
        if 'cheapness_view' in props:
            if self.mode == 'worksheet':
                result = {'cheapness_view': 'supported', 'cheapness_reason': 'Invented guaranteed profit', 'next_filing_change': 'Invented'}
            else:
                result = {'cheapness_view': 'not_established',
                          'cheapness_reason': 'No forced-selling explanation is established by the supplied evidence.',
                          'next_filing_change': next(k for k, v in context['allowed_claims']['next_filing_change'].items() if 'not_established' in v['views'])}
        elif 'checks' in props and set(props['checks']['properties']) == set(roles.PARTS):
            result = {'checks': {part: {'passed': True, 'issues': []} for part in roles.PARTS}}
            for part in (roles.PARTS[1], roles.PARTS[2], roles.PARTS[4]):
                result['checks'][part].update(insight_present=True, insight_not_headline_restatement=True)
            if self.mode in ('qualitative', 'unsupported'):
                result['checks'][roles.PARTS[0]].update(passed=False, issues=[{
                    'code': 'unsupported_claim', 'text': 'sections["Overview"][0].text: Guaranteed financial returns are not supported by the supplied filing.'}])
        elif 'checks' in props:
            # These are external independent judgments, not replacements for
            # numerical checks, evidence selection, batching or source binding.
            result = {'checks': {key: {'supported': self.mode != 'semantic',
                'reason': 'Fictional independent judgment against supplied issuer evidence.', 'correction': None,
                **target_echo(schema, key)}
                for key in props['checks']['required']}}
        else:
            role = roles.ADVISOR if 'recommendation' in props else roles.FINANCIAL if 'calculator_requests' in props else roles.RESEARCH
            guide = context['generation_guide']
            examples = guide['citation_examples_not_approved_claims']
            def citation(key):
                prefix, line = key.rsplit('.L', 1)
                example = next(e for e in examples if e['evidence_id'].rsplit('.L', 1)[0] == prefix)
                return '['+example['file']+', line '+str(int(line))+']'
            # Both annual Business and MD&A contain CLAIM; exact line determined
            # from supplied citation metadata, never by invented stable IDs.
            # Select the CLAIM line from the supplied scope, not just any real ID.
            raw = context.get('evidence', {})
            if role == roles.RESEARCH:
                text_id = next(k for k, v in raw.items() if v == CLAIM)
                insight_id = next(k for k, v in raw.items() if v == INSIGHT_CLAIM)
            elif role == roles.FINANCIAL:
                text_id = next(k for k, v in raw.items() if v == CLAIM)
                insight_id = next(k for k, v in raw.items() if v == INSIGHT_CLAIM)
            else:
                text_id = next(k for value in context.values() if isinstance(value, dict)
                    for k, row in value.get('cited_evidence', {}).items() if row.get('text') == CLAIM)
                insight_id = next(k for value in context.values() if isinstance(value, dict)
                    for k, row in value.get('cited_evidence', {}).items() if row.get('text') == INSIGHT_CLAIM)
            result = {'sections': {part: [{'text': CLAIM, 'evidence_ids': [text_id]}]
                      for part in props['sections']['properties']}, 'limitations': []}
            if 'insight' in props:
                result['insight'] = {'part': props['insight']['properties']['part']['enum'][0],
                    'text': 'Insight: '+INSIGHT_CLAIM+' '+citation(insight_id), 'evidence_ids': [insight_id]}
                if self.mode == 'numeric' and role == roles.RESEARCH:
                    bad_id = next(k for k, v in raw.items() if v == BAD_ARITHMETIC)
                    result['insight'] = {'part': result['insight']['part'],
                        'text': 'Insight: '+BAD_ARITHMETIC+' '+citation(bad_id), 'evidence_ids': [bad_id]}
            if role == roles.FINANCIAL:
                result['calculator_requests'] = []
                for blocks in result['sections'].values():
                    blocks[0]['evidence_ids'].extend(['subject.operating_margin', 'subject.free_cash_flow', 'subject.pe'])
            if role == roles.ADVISOR:
                result.update(recommendation='Hold', thesis='Recurring service contracts alone do not establish a valuation discount.',
                    reason='A neutral stance reflects the absence of a demonstrated valuation discount.',
                    thesis_evidence_ids=[text_id], reason_evidence_ids=[text_id], deciding_evidence_id=None, direction='not computed')
            if self.mode in ('unsupported', 'qualitative') and role == roles.RESEARCH:
                for blocks in result['sections'].values():
                    blocks[0]['text'] = 'Revenue will grow by 999% with guaranteed investment profits.' if self.mode == 'unsupported' else 'Guaranteed investment profits are assured.'
            if self.mode == 'unknown' and role == roles.RESEARCH:
                for blocks in result['sections'].values():blocks[0]['evidence_ids'] = ['text.invented.L999']
        return response(url, {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(result)}}]})

    def open_session(self, **kwargs):
        self.lseg_calls.append(('session', kwargs['name']))
        return SimpleNamespace(open_state='Opened')

    def lookup(self, **kwargs):
        self.lseg_calls.append(('lookup', kwargs))
        return SimpleNamespace(get_data=lambda: SimpleNamespace(data=SimpleNamespace(df=pd.DataFrame([
            {'TickerSymbol': TICKER, 'RIC': 'FICT.O', 'PrimaryRIC': True}]))))

    def lseg_data(self, universe, fields, parameters=None):
        self.lseg_calls.append(('data', fields))
        if fields == ['CURRENCY']:
            return pd.DataFrame([{'Instrument': 'FICT.O', 'CURRENCY': 'USD'}])
        return pd.DataFrame([{'Instrument': 'FICT.O', 'Date': '2026-05-05', 'Close Price': 12.5},
                             {'Instrument': 'FICT.O', 'Date': '2026-05-06', 'Close Price': 13.0}])


class ProductionEndToEndTests(unittest.TestCase):
    def execute(self, root, mode='valid', boundary_context=None):
        import lseg.data as ld
        from lseg.data.content.search import lookup
        from openpyxl import Workbook
        services = FictionalServices(root, mode)
        # Configuration/resources are relocated; no original runs or SEC cache
        # are read as fixture evidence or written by the fictional workflow.
        (root/'roles').mkdir()
        for filename in ('spinoff_worksheet.txt', 'spinoff_factors.txt'):
            shutil.copyfile(ROOT/filename, root/filename)
        for filename in ('investment_advisor.txt', 'verifier.txt'):
            shutil.copyfile(ROOT/'roles'/filename, root/'roles'/filename)
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['Instrument', 'Date', 'Price Close', 'Volume', 'Currency'])
        sheet.append(['FICT.O', '2026-05-05', 12.5, 100000, 'USD'])
        sheet.append(['FICT.O', '2026-05-06', 13, 110000, 'USD'])
        workbook.save(root/'fictional_closes.xlsx')
        config = {'API_KEY': 'fictional-offline-key', 'LSEG_APP_KEY': 'fictional-desktop-key',
                  'SEC_USER_AGENT': 'Fictional integration test test@example.invalid', 'CLOSES_FILE': str(root/'fictional_closes.xlsx')}
        log = io.StringIO()
        error, path = None, None
        with ExitStack() as stack:
            stack.enter_context(patch.object(one_desk, 'ROOT', root))
            stack.enter_context(patch('closes_reader.dotenv_values', return_value=config))
            stack.enter_context(patch('lseg_closes_reader.dotenv_values', return_value=config))
            stack.enter_context(patch.object(ld, 'open_session', side_effect=services.open_session))
            stack.enter_context(patch.object(ld, 'close_session'))
            stack.enter_context(patch.object(lookup, 'Definition', side_effect=services.lookup))
            stack.enter_context(patch.object(ld, 'get_data', side_effect=services.lseg_data))
            stack.enter_context(patch.object(requests.Session, 'get', autospec=True, side_effect=services.get))
            stack.enter_context(patch.object(requests, 'post', side_effect=services.model))
            if boundary_context is not None:
                stack.enter_context(boundary_context)
            with redirect_stdout(log):
                try:
                    path = one_desk.run(TICKER, root=root/'runs/desk', settings=config,
                        now=datetime(2026, 12, 3, 18, tzinfo=timezone.utc))
                except Exception as exc:
                    error = exc
                    print('Error: '+str(exc))
        folder = next((root/'runs/desk').iterdir())
        return SimpleNamespace(path=path, folder=folder, error=error, services=services, log=log.getvalue())

    def gui(self, root, result):
        class CapturedProcess:
            stdout = io.StringIO(result.log)
            def __enter__(self):return self
            def __exit__(self, *args):pass
            def wait(self):return 1 if result.error else 0
        service = ui.RunService(root=root, popen=lambda *a, **kw: CapturedProcess())
        job_id = service.submit({'ticker': TICKER, 'mode': 'analysis'})
        deadline = time.monotonic()+10
        while service.snapshot(job_id)['status'] == 'running' and time.monotonic() < deadline:
            time.sleep(.01)
        return service, job_id, service.snapshot(job_id)

    def test_fictional_completed_production_path(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result = self.execute(root)
            if result.error:raise result.error
            self.assertEqual(result.path.name, 'desk_report.md')
            manifest = read(result.folder, 'desk_manifest.json')
            self.assertEqual(manifest['status'], 'completed')
            self.assertTrue(all(c['passed'] for c in read(result.folder, 'review_final.json')['checks'].values()))
            marks = read(result.folder, 'verification_marks.json')
            self.assertTrue(marks)
            self.assertTrue(all(c['mark'] == 'correct' for c in marks))
            self.assertTrue(read(result.folder, 'verifier_semantic_results.json')['complete'])
            self.assertTrue(read(result.folder, 'verifier_semantic_batches.json')['expected_ids'])
            self.assertTrue(all(c['supported'] for c in read(result.folder, 'verifier_semantic_results.json')['checks'].values()))
            self.assertTrue((result.folder/manifest['worksheet']).is_file())
            self.assertTrue((result.folder/manifest['worksheet']).with_suffix('.json').is_file())
            for step in range(1, 8):
                self.assertTrue((result.folder/f'step_{step}_output.json').is_file())
            for name, digest in manifest['evidence'].items():
                self.assertEqual(hashlib.sha256((result.folder/name).read_bytes()).hexdigest(), digest)
            from market_price_provenance import validate_record
            price = validate_record(result.folder, required=True)
            self.assertEqual((price['instrument'], price['currency'], float(price['price'])), ('FICT.O', 'USD', 13))
            self.assertEqual(read(result.folder, 'metrics.json')['free_cash_flow']['value'], 22_000_000)
            self.assertEqual(len([c for c in result.services.lseg_calls if c[0] == 'lookup']), 1)
            self.assertTrue(result.services.http_calls)
            self.assertEqual(result.path.read_bytes(), one_desk.compose(result.folder, manifest))
            service, job_id, status = self.gui(root, result)
            self.assertEqual(status['status'], 'completed')
            self.assertTrue(all(stage['status'] == 'complete' for stage in status['stages']))
            self.assertTrue(service.report(job_id)['desk_report'])
            # GUI revalidates hashes on access, rather than trusting job status.
            with (result.folder/'facts.json').open('a', encoding='utf-8') as handle:handle.write(' ')
            with self.assertRaises(ui.ReportValidationError):service.report(job_id)

    def test_failure_paths_never_publish_completed(self):
        for mode in ('unsupported', 'unknown', 'qualitative', 'semantic', 'numeric', 'worksheet', 'technical'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                result = self.execute(root, mode)
                manifest = result.folder/'desk_manifest.json'
                self.assertFalse(manifest.exists() and read(result.folder, manifest.name).get('status') == 'completed')
                service, job_id, status = self.gui(root, result)
                self.assertNotEqual(status['status'], 'completed')
                if mode in ('unsupported', 'qualitative'):
                    self.assertIsNone(result.error)
                    self.assertEqual(status['status'], 'review_required')
                    self.assertTrue(service.report(job_id)['diagnostic_report'])
                    self.assertFalse((result.folder/'verified_report.md').exists())
                    self.assertTrue((result.folder/'research_analyst_2_output.json').exists())
                    self.assertTrue((result.folder/'investment_advisor_2_output.json').exists())
                    self.assertFalse((result.folder/'research_analyst_3_output.json').exists())
                    self.assertFalse((result.folder/'investment_advisor_3_output.json').exists())
                    from qualitative_review import require_saved_review
                    with self.assertRaises(ValueError):require_saved_review(result.folder)
                    with self.assertRaises(ValueError):one_desk.continuation_prerequisites(result.folder)
                else:
                    self.assertIsNotNone(result.error)
                    self.assertEqual(status['status'], 'failed')
                    self.assertNotIn('Fictional transport secret', status['error'])
                    if mode in ('semantic', 'numeric'):
                        marks = read(result.folder, 'verification_marks.json')
                        self.assertTrue(any(c['mark'] != 'correct' for c in marks))
                        self.assertTrue(all(c['passed'] for c in read(result.folder, 'review_final.json')['checks'].values()))
                        if mode == 'numeric':
                            self.assertTrue(any(c['mark'] != 'correct' for c in read(result.folder, 'verifier_code_checks.json')))
                        self.assertIn('Independent verification has unresolved', str(result.error))

    def test_completion_policy_requires_nonempty_correct_marks_and_supported_semantics(self):
        from desk_verifier import require_verified_completion
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for marks, checks in (([], {}), ([{'mark': 'unsupported'}], {}),
                                 ([{'mark': 'wrong'}], {'c': {'supported': True}}),
                                 ([{'mark': 'correct'}], {'c': {'supported': False}})):
                (folder/'verification_marks.json').write_text(json.dumps(marks))
                (folder/'verifier_semantic_results.json').write_text(json.dumps({'complete': True, 'checks': checks}))
                with self.subTest(marks=marks, checks=checks), self.assertRaises(ValueError):
                    require_verified_completion(folder)


if __name__ == '__main__':
    unittest.main()
