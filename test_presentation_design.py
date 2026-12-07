"""Presentation-only adversarial tests; no provider or model calls."""
import copy
import unittest

from presentation_design import chart_specs, compose_design, headline_revenue, human_timestamp
from presentation_reports import number, table, period


def fictional():
    annual = {'start':'2025-01-01','end':'2025-12-31'}
    previous = {'start':'2024-01-01','end':'2024-12-31'}
    concepts = {key:{'current':dict(annual,val=value,unit='USD'),
                     'prior':dict(previous,val=value/2,unit='USD')}
                for key,value in [('revenue',120000000),('operating_income',24000000)]}
    metrics = {}
    for key in ['current_ratio','quick_ratio','interest_coverage']:
        metrics[key] = {'current':{'label':key,'value':4,'formula':'same definition','unit':'multiple','period':annual},
                        'previous':{'label':key,'value':2,'formula':'same definition','unit':'multiple','period':previous}}
    return {'facts':{'concepts':concepts,'current_period':annual,'prior_period':previous},
            'health':{'metrics':metrics}}


class FinancialChartTests(unittest.TestCase):
    def test_headline_precision_does_not_change_saved_amount_or_detail_format(self):
        value=315938000000  # Explicitly fictional formatting-only amount.
        self.assertEqual(headline_revenue(value,number),'USD 315.94bn')
        self.assertEqual(number(value,'USD'),'USD 315.938bn')
        self.assertEqual(value,315938000000)
        self.assertEqual(headline_revenue(120000000,number),'USD 120.00m')
        self.assertEqual(headline_revenue(None,number),'N/A')

    def test_human_timestamps_keep_zone_and_exact_original_strings(self):
        original='2025-12-03T17:41:11.679024+00:00'
        self.assertEqual(human_timestamp(original,'UTC'),'03 Dec 2025, 17:41:11 UTC (UTC+00:00)')
        self.assertEqual(original,'2025-12-03T17:41:11.679024+00:00')
        self.assertIn('EST (UTC-05:00)',human_timestamp('2025-11-17 16:20:51','America/New_York'))
        self.assertIn('EDT (UTC-04:00)',human_timestamp('2025-07-17T16:00:00-04:00','America/New_York'))
        with self.assertRaises(ValueError):human_timestamp('2025-11-17 16:20:51')

    def test_charts_preserve_exact_saved_values_sources_and_periods(self):
        data = fictional()
        charts = chart_specs(data)
        for key,chart in zip(['revenue','operating_income'],charts['annual']):
            self.assertEqual(len(chart['series']),2)
            for which,entry in zip(['prior','current'],chart['series']):
                original = data['facts']['concepts'][key][which]
                self.assertEqual(entry['value'],original['val'])
                self.assertEqual(entry['period'],{key:original[key] for key in ['start','end']})
                self.assertEqual(entry['source'],f'facts.json: concepts.{key}.{which}')
        self.assertEqual(len(charts['health']),3)
        self.assertTrue(all([x['value'] for x in chart['series']]==[2,4] for chart in charts['health']))

    def test_incompatible_definitions_periods_currency_and_missing_values_not_compared(self):
        for field,value in [('formula','different financial definition'),('unit','USD'),('value',None),
                            ('period',{'start':'2024-10-01','end':'2024-12-31'})]:
            with self.subTest(field=field):
                data=fictional();data['health']['metrics']['quick_ratio']['previous'][field]=value
                self.assertEqual(chart_specs(data)['health'][1]['series'],[])
        for field,value in [('unit','EUR'),('start','2025-10-01'),('end','2026-03-31')]:
            with self.subTest(field=field):
                data=fictional();data['facts']['concepts']['revenue']['current'][field]=value
                self.assertEqual(chart_specs(data)['annual'][0]['series'],[])


if __name__ == '__main__':
    unittest.main()
