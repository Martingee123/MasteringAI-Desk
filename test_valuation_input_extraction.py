"""Fictional offline tests for exact SEC-backed worksheet inputs."""
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

import equity_desk
import financial_health
import spinoff_worksheet as worksheet
from verify_spinoff_worksheet import Audit, Failure


CIK = '0000000001'
ACCESSION = '0000000001-26-000001'
FILED = '2026-02-01'
START = '2025-01-01'
END = '2025-12-31'


def make_fixture(rows=None, *, accession=ACCESSION, form='10-K', filed=FILED,
                 cik=CIK, dimension=False, unit_override=None):
    rows = rows or [
        ('us-gaap:NetIncomeLoss', 'USD', '1000', 0, START, END),
        ('us-gaap:Depreciation', 'USD', '100', 0, START, END),
        ('us-gaap:DepreciationDepletionAndAmortization', 'USD', '150', 0, START, END),
        ('us-gaap:PaymentsToAcquirePropertyPlantAndEquipment', 'USD', '300', 0, START, END),
        ('us-gaap:PaymentsToAcquireProductiveAssets', 'USD', '400', 0, START, END),
        ('us-gaap:EarningsPerShareDiluted', 'USD/shares', '2.5', 0, START, END),
        ('us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding', 'shares', '400', 0, START, END),
        ('us-gaap:NetCashProvidedByUsedInOperatingActivities', 'USD', '900', 0, START, END),
        ('us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations', 'USD', '750', 0, START, END),
        ('dei:EntityCommonStockSharesOutstanding', 'shares', '420', 0, None, '2025-12-31'),
    ]
    xbrl = [
        '<html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">',
        '<body><xbrli:context id="duration"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">'+cik+'</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>'+START+'</xbrli:startDate><xbrli:endDate>'+END+'</xbrli:endDate></xbrli:period>' + ('<xbrli:segment><xbrli:explicitMember dimension="x">y</xbrli:explicitMember></xbrli:segment>' if dimension else '') + '</xbrli:context>',
        '<xbrli:context id="instant"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">'+cik+'</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>',
        '<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>',
        '<xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>',
        '<xbrli:unit id="eps"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator></xbrli:divide></xbrli:unit>',
    ]
    raw_facts = {'facts': {'us-gaap': {}, 'dei': {}}}
    for index, (tag, unit, value, scale, start, end) in enumerate(rows):
        namespace, name = tag.split(':', 1)
        unit_ref = {'USD': 'usd', 'shares': 'shares', 'USD/shares': 'eps'}[unit_override or unit]
        context_ref = 'duration' if start else 'instant'
        xbrl.append(f'<ix:nonFraction name="{tag}" contextRef="{context_ref}" unitRef="{unit_ref}" scale="{scale}">{value}</ix:nonFraction>')
        raw_facts['facts'].setdefault(namespace, {}).setdefault(name, {'units': {}})['units'].setdefault(unit, []).append({
            'val': float(value) if '.' in value else int(value), 'start': start, 'end': end,
            'accn': accession, 'form': form, 'filed': filed, 'fy': 2025, 'fp': 'FY',
        })
    xbrl.append('</body></html>')
    company = {'ticker': 'XYZ', 'cik': cik, 'name': 'FICTIONAL CORP', 'currency': 'USD'}
    doc = worksheet.Document('10-K.html', form, accession, filed, cik, '', ''.join(xbrl))
    records = equity_desk.worksheet_input_records(raw_facts, company)
    return company, doc, raw_facts, records


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.company, self.doc, self.raw, self.records = make_fixture()
        self.facts = worksheet.company_fact_worksheet_inputs(
            [self.doc], self.company, self.records, date(2026, 3, 1))

    def test_exact_annual_period_and_accession(self):
        self.assertEqual((self.facts['diluted_eps'].value, self.facts['diluted_eps'].unit),
                         (Decimal('2.5'), 'USD/shares'))
        self.assertEqual(self.facts['diluted_eps'].start, START)
        self.assertEqual(self.facts['diluted_eps'].accession, ACCESSION)
        self.assertEqual(self.facts['diluted_eps'].form, '10-K')
        self.assertEqual(self.facts['diluted_eps'].filing_date, FILED)

    def test_duration_weighted_shares_and_instant_shares_are_separate(self):
        self.assertEqual(self.facts['diluted_weighted_average_shares'].start, START)
        self.assertEqual(self.facts['diluted_weighted_average_shares'].value, Decimal(400))
        self.assertEqual(self.facts['shares_outstanding'].start, '')
        self.assertEqual(self.facts['shares_outstanding'].value, Decimal(420))

    def test_depreciation_and_da_are_distinct(self):
        self.assertEqual(self.facts['depreciation'].value, Decimal(100))
        self.assertEqual(self.facts['depreciation_and_amortization'].value, Decimal(150))
        self.assertNotEqual(self.facts['depreciation'].tag, self.facts['depreciation_and_amortization'].tag)

    def test_ppe_and_productive_asset_spending_are_distinct(self):
        self.assertEqual(self.facts['capital_spending'].value, Decimal(300))
        self.assertEqual(self.facts['capital_spending'].definition, 'PP&E purchases only')
        self.assertEqual(self.facts['productive_asset_spending'].value, Decimal(400))
        self.assertEqual(self.facts['productive_asset_spending'].definition,
                         'broader productive-asset purchases; not PP&E-only')

    def test_broader_spending_fallback_is_explicit_and_same_period(self):
        rows = [row for row in self.records if row['tag'] != 'us-gaap:PaymentsToAcquirePropertyPlantAndEquipment']
        result = worksheet.company_fact_worksheet_inputs([self.doc], self.company, rows, date(2026, 3, 1))
        self.assertEqual(result['capital_spending'].value, Decimal(400))
        self.assertEqual(result['capital_spending'].definition,
                         'broader productive-asset purchases; not PP&E-only')
        value = worksheet.compute_values(result, SimpleNamespace(low_rate=Decimal('.1'), mid_rate=Decimal('.2'),
                                      conviction_multiple=Decimal(2)), None)
        self.assertEqual(value['owner_cash_flow'], Decimal(700))

    def test_owner_cash_flow_formula_and_period_provenance(self):
        value = worksheet.compute_values(self.facts,
            SimpleNamespace(low_rate=Decimal('.1'), mid_rate=Decimal('.2'), conviction_multiple=Decimal(2)), None)
        self.assertEqual(value['owner_cash_flow'], Decimal(800))
        self.assertEqual(value['arithmetic'], '1000 + 100 - 300 = 800')
        self.facts['capital_spending'].accession = '0000000001-26-000002'
        self.assertEqual(worksheet.compute_values(self.facts,
            SimpleNamespace(low_rate=Decimal('.1'), mid_rate=Decimal('.2'), conviction_multiple=Decimal(2)), None)['owner_cash_flow'],
            worksheet.NC)

    def test_cfo_continuing_operations_is_not_substituted_for_total(self):
        self.assertEqual(self.facts['cash_from_operations'].value, Decimal(900))
        self.assertEqual(self.facts['cash_from_continuing_operations'].value, Decimal(750))
        self.assertNotEqual(self.facts['cash_from_operations'].tag,
                            self.facts['cash_from_continuing_operations'].tag)

    def test_missing_depreciation_does_not_use_da(self):
        rows = [row for row in self.records if row['tag'] != 'us-gaap:Depreciation']
        result = worksheet.company_fact_worksheet_inputs([self.doc], self.company, rows, date(2026, 3, 1))
        self.assertFalse(result['depreciation'].known)
        self.assertTrue(result['depreciation'].reason)
        self.assertEqual(result['depreciation_and_amortization'].value, Decimal(150))
        self.assertEqual(worksheet.compute_values(result,
            SimpleNamespace(low_rate=Decimal('.1'), mid_rate=Decimal('.2'), conviction_multiple=Decimal(2)), None)['owner_cash_flow'],
            worksheet.NC)

    def test_conflicting_depreciation_aliases_fail_closed(self):
        rows = list(self.records)
        extra = ('ifrs-full:DepreciationExpense', 'USD', '101', 0, START, END)
        _, doc, raw, records = make_fixture(rows=[*[(r['tag'], r['unit'], str(r['val']), 0, r.get('start'), r['end'])
                                                    for r in rows], extra])
        result = worksheet.company_fact_worksheet_inputs([doc], self.company, records, date(2026, 3, 1))
        self.assertFalse(result['depreciation'].known)
        self.assertIn('Conflicting', result['depreciation'].reason)

    def test_wrong_period_accession_or_issuer_is_rejected(self):
        altered = [dict(row) for row in self.records]
        for row in altered:
            if row['tag'] == 'us-gaap:Depreciation':
                row['accn'] = '0000000001-26-000002'
        result = worksheet.company_fact_worksheet_inputs([self.doc], self.company, altered, date(2026, 3, 1))
        self.assertFalse(result['depreciation'].known)
        altered = [dict(row, issuer_cik='0000000002') for row in self.records]
        result = worksheet.company_fact_worksheet_inputs([self.doc], self.company, altered, date(2026, 3, 1))
        self.assertFalse(result['after_tax_earnings'].known)
        altered = [dict(row) for row in self.records]
        for row in altered:
            if row['tag'] == 'us-gaap:Depreciation':
                row['start'] = '2024-12-31'
        result = worksheet.company_fact_worksheet_inputs([self.doc], self.company, altered, date(2026, 3, 1))
        self.assertFalse(result['depreciation'].known)

    def test_facts_in_another_currency_are_not_selected(self):
        company = {**self.company, 'currency': 'EUR'}
        result = worksheet.company_fact_worksheet_inputs([self.doc], company, self.records, date(2026, 3, 1))
        self.assertFalse(result['after_tax_earnings'].known)
        self.assertIn('incompatible unit', result['after_tax_earnings'].reason)
        altered = [dict(row) for row in self.records]
        for row in altered:
            if row['tag'] == 'us-gaap:Depreciation':
                row['unit'] = 'EUR'
        result = worksheet.company_fact_worksheet_inputs([self.doc], self.company, altered, date(2026, 3, 1))
        self.assertFalse(result['depreciation'].known)

    def test_dimensional_context_is_rejected(self):
        company, doc, raw, records = make_fixture(dimension=True)
        result = worksheet.company_fact_worksheet_inputs([doc], company, records, date(2026, 3, 1))
        self.assertFalse(result['after_tax_earnings'].known)

    def test_acquisition_and_securities_flows_are_not_capex_aliases(self):
        self.raw['facts']['us-gaap']['PaymentsToAcquireBusinessesNetOfCashAcquired'] = {'units': {'USD': [
            {'val': 9999, 'start': START, 'end': END, 'accn': ACCESSION, 'form': '10-K', 'filed': FILED}]}}
        self.raw['facts']['us-gaap']['PaymentsToAcquireInvestments'] = {'units': {'USD': [
            {'val': 8888, 'start': START, 'end': END, 'accn': ACCESSION, 'form': '10-K', 'filed': FILED}]}}
        records = equity_desk.worksheet_input_records(self.raw, self.company)
        result = worksheet.company_fact_worksheet_inputs([self.doc], self.company, records, date(2026, 3, 1))
        self.assertEqual(result['capital_spending'].value, Decimal(300))
        self.assertNotIn('PaymentsToAcquireBusinessesNetOfCashAcquired', {row['tag'].split(':')[-1] for row in records})
        self.assertNotIn('PaymentsToAcquireInvestments', {row['tag'].split(':')[-1] for row in records})

    def test_amended_filing_is_retained_as_a_distinct_accession(self):
        raw = {'facts': {'us-gaap': {'Depreciation': {'units': {'USD': [
            {'val': 100, 'start': START, 'end': END, 'accn': ACCESSION, 'form': '10-K', 'filed': FILED},
            {'val': 101, 'start': START, 'end': END, 'accn': '0000000001-26-000002', 'form': '10-K/A', 'filed': '2026-03-01'},
        ]}}}}}
        records = equity_desk.worksheet_input_records(raw, self.company)
        self.assertEqual({(row['accn'], row['form'], row['val']) for row in records}, {
            (ACCESSION, '10-K', 100), ('0000000001-26-000002', '10-K/A', 101)})

    def test_same_date_accession_ambiguity_fails_closed(self):
        alternate = '0000000001-26-000002'
        rows = self.records + [dict(row, accn=alternate, form='10-K/A') for row in self.records]
        second_doc = worksheet.Document('10-K-A.html', '10-K/A', alternate, FILED, CIK,
                                        self.doc.text, self.doc.raw)
        result = worksheet.company_fact_worksheet_inputs([self.doc, second_doc], self.company,
                                                          rows, date(2026, 3, 1))
        self.assertFalse(result['after_tax_earnings'].known)
        self.assertIn('Multiple accessions/forms', result['after_tax_earnings'].reason)

    def test_latest_incomplete_filing_does_not_fall_back_to_older_complete_group(self):
        alternate, amended_date = '0000000001-26-000002', '2026-03-01'
        latest_earnings = next(row for row in self.records if row['tag'] == 'us-gaap:NetIncomeLoss')
        latest_earnings = dict(latest_earnings, accn=alternate, form='10-K/A', filed=amended_date, val=1100)
        second_doc = worksheet.Document('10-K-A.html', '10-K/A', alternate, amended_date, CIK,
                                        self.doc.text, self.doc.raw.replace('>1000<', '>1100<'))
        result = worksheet.company_fact_worksheet_inputs([self.doc, second_doc], self.company,
            [*self.records, latest_earnings], date(2026, 3, 1))
        self.assertEqual(result['after_tax_earnings'].value, Decimal(1100))
        self.assertFalse(result['depreciation'].known)
        self.assertEqual(result['depreciation'].reason,
            'No eligible accepted-tag fact exists for the exact filing and reporting period')

    def test_saved_run_uses_compact_facts_json_only_as_inline_verified_candidates(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder/'run.json').write_text(json.dumps({'company': self.company}), encoding='utf-8')
            (folder/'facts.json').write_text(json.dumps({'company': self.company,
                'worksheet_inputs': self.records}), encoding='utf-8')
            (folder/'filings.json').write_text(json.dumps({'10-K': {'form': '10-K',
                'accessionNumber': ACCESSION, 'filingDate': FILED}}), encoding='utf-8')
            (folder/'10-K.html').write_text(self.doc.raw, encoding='utf-8')
            _, company, facts, docs = worksheet.load_saved_run(folder)
            self.assertEqual(facts['_worksheet_input_source'], 'facts.json')
            records = facts['_worksheet_input_records']
            self.assertTrue(all(row['accn'] and row['form'] and row['filed'] and row['issuer_cik'] == CIK
                                for row in records))
            selected = worksheet.company_fact_worksheet_inputs(docs, company, records,
                date(2026, 3, 1), 'facts.json')
            self.assertEqual(selected['after_tax_earnings'].value, Decimal(1000))
            self.assertEqual(selected['after_tax_earnings'].facts_file, 'facts.json')


class VerifierProvenanceTests(unittest.TestCase):
    def _saved_fixture(self, *, tag='us-gaap:NetIncomeLoss', unit='USD', end=END,
                       accession=ACCESSION, form='10-K', filed=FILED, cik=CIK,
                       value=1000, display='1000', inline_scale=0):
        temp = tempfile.TemporaryDirectory()
        folder = Path(temp.name)
        start = START if end == END else ''
        context = (f'<xbrli:context id="c"><xbrli:entity><xbrli:identifier>{cik}</xbrli:identifier></xbrli:entity>'
                   + (f'<xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate></xbrli:period>' if start
                      else f'<xbrli:period><xbrli:instant>{end}</xbrli:instant></xbrli:period>') + '</xbrli:context>')
        unit_xml = ('<xbrli:unit id="u"><xbrli:measure>iso4217:'+unit+'</xbrli:measure></xbrli:unit>'
                    if unit != 'shares' else '<xbrli:unit id="u"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>')
        (folder/'10-K.html').write_text('<html>'+context+unit_xml+
            f'<ix:nonFraction name="{tag}" contextRef="c" unitRef="u" scale="{inline_scale}">{display}</ix:nonFraction></html>', encoding='utf-8')
        (folder/'run.json').write_text(json.dumps({'company': {'cik': cik, 'ticker': 'XYZ'}}), encoding='utf-8')
        (folder/'filings.json').write_text(json.dumps({'10-K': {'form': form, 'accessionNumber': accession,
            'filingDate': filed}}), encoding='utf-8')
        namespace, _, name = tag.partition(':')
        (folder/'facts.json').write_text(json.dumps({'currency': 'USD'}), encoding='utf-8')
        (folder/'companyfacts.json').write_text(json.dumps({'facts': {namespace: {name: {'units': {unit: [{
            'val': value, 'start': start or None, 'end': end, 'accn': accession, 'form': form, 'filed': filed}]}}}}}), encoding='utf-8')
        text = (f'After tax earnings: {value} {unit} | filing {form} {accession} 10-K.html | section Inline XBRL fact context '
                f'| date {end} | historical | period {start+" through " if start else ""}{end} | unit {unit} '
                f'| facts companyfacts.json | tag {tag} | scale 0 | accession {accession} | form {form} | filed {filed} '
                f'| issuer CIK {cik} | filing value {display} | filing scale {inline_scale}')
        (folder/'worksheet.md').write_text(text, encoding='utf-8')
        return temp, folder, text

    def test_valid_saved_company_fact_provenance(self):
        temp, folder, text = self._saved_fixture()
        try:
            audit = Audit(folder/'worksheet.md')
            audit.text = text
            audit.line = 1
            audit.facts()
        finally:
            temp.cleanup()

    def test_independent_verifier_accepts_exact_facts_json_projection(self):
        temp, folder, text = self._saved_fixture()
        try:
            row = {'tag': 'us-gaap:NetIncomeLoss', 'val': 1000, 'start': START, 'end': END,
                   'unit': 'USD', 'scale': 0, 'accn': ACCESSION, 'form': '10-K', 'filed': FILED}
            (folder/'facts.json').write_text(json.dumps({'currency': 'USD', 'worksheet_inputs': [row]}), encoding='utf-8')
            text = text.replace('facts companyfacts.json', 'facts facts.json')
            audit = Audit(folder/'worksheet.md')
            audit.text, audit.line = text, 1
            audit.facts()
        finally:
            temp.cleanup()

    def test_independent_verifier_rejects_reporting_currency_mismatch(self):
        temp, folder, text = self._saved_fixture()
        try:
            (folder/'facts.json').write_text(json.dumps({'currency': 'EUR'}), encoding='utf-8')
            audit = Audit(folder/'worksheet.md')
            audit.text, audit.line = text, 1
            with self.assertRaises(Failure):
                audit.facts()
        finally:
            temp.cleanup()

    def test_source_value_tag_unit_period_accession_and_display_tampering_rejected(self):
        cases = [
            ('After tax earnings', 'us-gaap:PaymentsToAcquireProductiveAssets'),
            ('| unit USD |', '| unit EUR |'),
            ('period 2025-01-01 through 2025-12-31', 'period 2025-01-02 through 2025-12-31'),
            ('accession '+ACCESSION, 'accession 0000000001-26-000002'),
            ('filing value 1000', 'filing value 1001'),
            ('filing scale 0', 'filing scale 1'),
        ]
        for old, new in cases:
            with self.subTest(old=old):
                temp, folder, original = self._saved_fixture()
                try:
                    changed = original.replace(old, new, 1)
                    audit = Audit(folder/'worksheet.md')
                    audit.text = changed
                    audit.line = 1
                    with self.assertRaises(Failure):
                        audit.facts()
                finally:
                    temp.cleanup()

    def test_modified_saved_inline_value_is_rejected(self):
        temp, folder, text = self._saved_fixture()
        try:
            filing = folder/'10-K.html'
            filing.write_text(filing.read_text(encoding='utf-8').replace('>1000<', '>1001<'), encoding='utf-8')
            audit = Audit(folder/'worksheet.md')
            audit.text, audit.line = text, 1
            with self.assertRaises(Failure):
                audit.facts()
        finally:
            temp.cleanup()

    def test_form_filing_date_issuer_and_spending_label_tampering_rejected(self):
        for old, new in [
            ('| form 10-K |', '| form 10-K/A |'),
            ('| filed '+FILED+' |', '| filed 2026-03-01 |'),
            ('| issuer CIK '+CIK+' |', '| issuer CIK 0000000002 |'),
        ]:
            with self.subTest(change=new):
                temp, folder, text = self._saved_fixture()
                try:
                    audit = Audit(folder/'worksheet.md')
                    audit.text, audit.line = text.replace(old, new, 1), 1
                    with self.assertRaises(Failure):
                        audit.facts()
                finally:
                    temp.cleanup()
        temp, folder, text = self._saved_fixture(tag='us-gaap:PaymentsToAcquireProductiveAssets')
        try:
            altered = text.replace('After tax earnings:', 'Capital spending:', 1) + ' | spending definition PP&E purchases only'
            audit = Audit(folder/'worksheet.md')
            audit.text, audit.line = altered, 1
            with self.assertRaises(Failure):
                audit.facts()
        finally:
            temp.cleanup()

    def test_point_in_time_shares_use_one_verifier_accepted_label(self):
        temp, folder, text = self._saved_fixture(
            tag='dei:EntityCommonStockSharesOutstanding', unit='shares',
            end='2025-12-31', value=420, display='420')
        try:
            text = text.replace('After tax earnings:', 'Point-in-time shares outstanding:', 1)
            (folder/'worksheet.md').write_text(text, encoding='utf-8')
            audit = Audit(folder/'worksheet.md')
            audit.text, audit.line = text, 1
            audit.facts()
            audit.computed['low case'] = Decimal(4200)
            audit.arithmetic('low case per share', '4200 / 420 = 10')
            self.assertEqual(audit.computed['low case per share'], Decimal(10))
            with self.assertRaises(Failure):
                audit.input('shares outstanding')
        finally:
            temp.cleanup()

    def test_render_does_not_emit_generic_duplicate_share_fact(self):
        names = set(equity_desk.WORKSHEET_TAGS)
        names.update(('parent', 'distribution_ratio', 'record_date', 'distribution_date',
            'first_official_close', 'price', 'market_value', 'index', 'window_end', 'debt_raised',
            'cash_destination', 'liabilities_left', 'parent_restrictions', 'parent_after_spin',
            'insider_purchases', 'buybacks', 'restrictions', 'catalysts', 'diluted_eps',
            'diluted_weighted_average_shares', 'cash_from_operations',
            'cash_from_continuing_operations', 'depreciation_and_amortization',
            'ppe_capital_spending', 'productive_asset_spending'))
        facts = {name: worksheet.Fact() for name in names}
        facts['shares_outstanding'] = worksheet.Fact(value=Decimal(420), unit='shares',
            filing='10-K '+ACCESSION+' 10-K.html', section='Inline XBRL fact context', date='2025-12-31',
            classification='historical', quote='420', tag='dei:EntityCommonStockSharesOutstanding',
            facts_source=True, accession=ACCESSION, form='10-K', filing_date=FILED, issuer_cik=CIK)
        rules = SimpleNamespace(headings=[f'Section {index}' for index in range(9)],
            sha256='fictional', low_rate=Decimal('.1'), mid_rate=Decimal('.2'),
            conviction_multiple=Decimal(2), purchase=Decimal(100))
        values = {'statement_basis': 'fictional annual statements', 'currency': 'USD', 'arithmetic': 'not computed',
            'owner_cash_flow': Decimal(800), 'low_total': Decimal(8000), 'mid_total': Decimal(4000),
            'low_per_share': Decimal(19), 'mid_per_share': Decimal(9), 'comparison': 'not computed',
            'view': 'not established', 'conviction': 'not established'}
        judgment = {'cheapness_reason': 'x', 'next_filing_change': 'y', 'cheapness_view': 'not established'}
        contract = {'allowed_claims': {'cheapness_reason': {'x': {'text':
                'Cheapness relative to value is not established.', 'evidence_ids': []}},
            'next_filing_change': {'y': {'text': 'No prospective change is established.', 'evidence_ids': []}}},
            'availability': {'value_comparison_available': False}}
        rendered = worksheet.render(rules, 'XYZ', '2026-03-01', facts, values, judgment,
            'Liquidity: not available', [], [], contract)
        self.assertEqual(rendered.count('Point-in-time shares outstanding:'), 1)
        self.assertNotIn('Shares_outstanding:', rendered)
        self.assertNotIn('Shares outstanding:', rendered)

    def test_financial_health_formula_contract_unchanged(self):
        self.assertEqual(financial_health.FORMULAS, {
            'current_ratio': 'current assets / current liabilities',
            'quick_ratio': '(cash and cash equivalents + net current receivables) / current liabilities; excludes inventory and investments',
            'operating_margin': 'operating income / revenue for the same annual period',
            'total_debt_equity': "(current and noncurrent carrying-value long-term and convertible debt components) / stockholders' equity; an available same-filing broad debt total must reconcile to the component sum; excludes fair-value debt, leases, maturity schedules, debt securities, and other short-term borrowings",
            'interest_coverage': 'operating income / interest expense for the same annual period',
        })


if __name__ == '__main__':
    unittest.main()
