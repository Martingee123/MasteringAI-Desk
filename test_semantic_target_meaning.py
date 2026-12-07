"""Source-bound metadata and gates; fictional replies do not predict model accuracy."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from desk_verifier import (Verifier, NUMBER, require_verified_completion,
                           semantic_targets, semantic_response_schema, normalized,
                           SemanticResponseError, semantic_request_report)
from semantic_batches import plan_batches
from semantic_target_meaning import describe
from test_insight_verifier_compatibility import SemanticFixture

ROOT=Path(__file__).parent
SAVED=ROOT/'runs/desk/VEEV_two_insight_candidate_20261204T181337Z'


class TargetMeaningTests(unittest.TestCase):
    def record(self,quote,source=None,line=None):
        row={'kind':'text','text':quote}
        if line is not None:row['line']=line
        sources={'saved_filing_texts':{'10-K.txt':source or quote},'saved_facts':{}}
        _,checks=Verifier(None).check_record({'record':row,'source':{'file':'10-K.txt'}},'> '+quote+'\n',sources)
        return checks

    def run_insight(self,claim,source,supported):
        sources={'compiled_report':'Filings read: 10-K.txt\n\nInsight: '+claim+' [10-K.txt, line 1].\n',
                 'saved_filing_texts':{'10-K.txt':source},'saved_facts':{}}
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            client=SemanticFixture(supported)
            verifier=Verifier(client)
            verifier.run(sources,folder)
            accepted=True
            try:require_verified_completion(folder)
            except ValueError:accepted=False
        return verifier.checks,client.calls,accepted

    def test_percentage_rank_and_bound_phrases_preserve_literal_spans(self):
        examples=[('We use a 10% pricing model.','percentage','as_stated','percent','10% pricing model'),
                  ('We serve top 20 biopharmas.','ranking_category','top_n','rank_threshold','top 20'),
                  ('More than 200 customers are live.','operational_count','gt','customer','More than 200 customers')]
        for text,category,relation,unit,phrase in examples:
            with self.subTest(text=text):
                check=self.record(text)[0]
                target=check['source_binding']['target'];meaning=target['meaning']
                self.assertEqual((meaning['category'],meaning['relation'],meaning['unit']), (category,relation,unit))
                span=meaning['phrase']
                self.assertEqual(span['text'],phrase)
                self.assertEqual(text[span['start']:span['end']],phrase)
                self.assertEqual(text[target['start']:target['end']],target['text'])
                self.assertTrue(check['semantic'])
                self.assertEqual(check['source_binding']['quotation'],{'file':'10-K.txt','line':1,'sha256':hashlib.sha256(text.encode()).hexdigest()})

    def test_six_saved_failures_receive_bound_meaning_without_changing_verdicts(self):
        if not SAVED.exists():self.skipTest('Saved VEEV fixture unavailable')
        verdict_file=SAVED/'verifier_semantic_results.json';before=verdict_file.read_bytes()
        verdicts=json.loads(before)['checks']
        codes=json.loads((SAVED/'verifier_code_checks.json').read_text(encoding='utf-8'))
        for number in (2,4,5,7,8,9):
            old=next(c for c in codes if c['id']==f'number_{number}')
            source=(SAVED/old['file']).read_text(encoding='utf-8')
            line=23 if number==2 else 19
            payload={'record':{'kind':'text','text':old['quote'],'line':line},'source':{'file':old['file']}}
            _,checks=Verifier(None).check_record(payload,'> '+old['quote']+'\n',{'saved_filing_texts':{old['file']:source},'saved_facts':{}})
            target=old['source_binding']['target']
            current=next(c for c in checks if c['source_binding']['target']['start']==target['start'])
            meaning=current['source_binding']['target']['meaning']
            self.assertEqual(meaning['category'],'percentage' if number==2 else 'operational_count' if number==8 else 'ranking_category')
            self.assertEqual(meaning['relation'],'as_stated' if number==2 else 'gt' if number==8 else 'top_n')
            self.assertEqual(current['source_binding']['quotation']['line'],line)
            self.assertEqual(current['original'],old['original'])
            self.assertEqual(current['quote'],old['quote'])
            self.assertTrue(current['semantic'])
            self.assertFalse(verdicts[old['id']]['supported'])
        self.assertEqual(verdict_file.read_bytes(),before)

    def test_invented_values_and_fabricated_line_cannot_pass_quote_binding(self):
        for quote,source,line in [('We use a 15% pricing model.','We use a 10% pricing model.',1),
                                  ('We serve top 25 biopharmas.','We serve top 20 biopharmas.',1),
                                  ('Exactly 200 customers are live.','More than 200 customers are live.',1),
                                  ('We have 201 customers.','We have 200 customers.',1),
                                  ('We use a 10% pricing model.','We use a 10% pricing model.',99)]:
            self.assertTrue(any(c['mark']=='unsupported' for c in self.record(quote,source,line)))

    def test_altered_units_rankings_qualifiers_fail_even_positive_semantic_fixture(self):
        pairs=[('We use a 15% pricing model.','We use a 10% pricing model.'),
               ('We serve bottom 20 customers.','We serve top 20 customers.'),
               ('Exactly 200 customers are live.','More than 200 customers are live.'),
               ('At most 200 customers are live.','More than 200 customers are live.'),
               ('We charge USD 10.','We use a 10% pricing model.'),
               ('Revenue was EUR 42 million.','Revenue was USD 42 million.'),
               ('Revenue was USD 42 billion.','Revenue was USD 42 million.')]
        for claim,source in pairs:
            with self.subTest(claim=claim):
                checks,calls,accepted=self.run_insight(claim,source,True)
                self.assertFalse(accepted)
                self.assertTrue(calls)
                self.assertTrue(any(c['mark']!='correct' for c in checks))

    def test_supported_paraphrases_still_require_independent_support(self):
        for claim,source in [('We use a 10% pricing model.','We use a 10% pricing model.'),
                             ('We serve top 20 biopharmas.','We serve top 20 biopharmas.'),
                             ('Over 200 customers are live.','More than 200 customers are live.')]:
            for supported in (False,True):
                checks,calls,accepted=self.run_insight(claim,source,supported)
                self.assertEqual(accepted,supported)
                self.assertTrue(calls)

    def test_wrong_period_and_causality_remain_independent_semantic_failures(self):
        for claim,source in [('Annual revenue guidance is USD 950 million.','Quarterly revenue guidance is USD 950 million.'),
                             ('Our pricing caused 10% revenue growth.','Our pricing model is 10%.'),
                             ('We will gain 200 customers.','We have 200 customers.')]:
            _,calls,accepted=self.run_insight(claim,source,False)
            self.assertFalse(accepted)
            self.assertTrue(calls)

    def test_qualified_operators_are_not_silently_equalities(self):
        for word,relation in [('More than','gt'),('At least','gte'),('Fewer than','lt'),
                              ('At most','lte'),('Exactly','eq'),('About','approx'),
                              ('No more than','lte'),('No fewer than','gte')]:
            text=word+' 200 customers are live.'
            meaning=describe(text,next(NUMBER.finditer(text)))
            self.assertEqual(meaning['relation'],relation)
            self.assertEqual(meaning['qualifier'],word)

    def test_historical_persona_does_not_add_new_meaning_metadata(self):
        source='We have more than 200 customers.'
        sources={'compiled_report':'Filings read: 10-K.txt\n\nInsight: '+source+' [10-K.txt, line 1].\n',
                 'saved_filing_texts':{'10-K.txt':source},'saved_facts':{}}
        persona=(ROOT/'roles/verifier.txt').read_text(encoding='utf-8').split('Semantic target meaning v3:')[0]
        with tempfile.TemporaryDirectory() as temp:
            verifier=Verifier(SemanticFixture(False))
            verifier.run(sources,Path(temp),instructions=persona)
        self.assertFalse(verifier.meaning_metadata)
        self.assertTrue(all('meaning' not in c.get('source_binding',{}).get('target',{}) for c in verifier.checks))

    def test_existing_batch_limits_preserve_single_saved_veev_batch(self):
        if not SAVED.exists():self.skipTest('Saved VEEV fixture unavailable')
        sources=json.loads((SAVED/'verifier_input.json').read_text(encoding='utf-8'))
        old=json.loads((SAVED/'verifier_code_checks.json').read_text(encoding='utf-8'))
        from insight_contract import parse_insight
        required=json.loads((SAVED/'verifier_semantic_batches.json').read_text(encoding='utf-8'))['expected_ids']
        checks=[];cache={}
        for c in old:
            if c['id'] not in required:continue
            identity=(c['file'],c['quote'],c.get('quoted_input'))
            if identity not in cache:
                verifier=Verifier(None)
                if c.get('quoted_input'):
                    parsed=parse_insight(c['quoted_input'])
                    created=verifier.check_insight_paraphrase(parsed,c['quoted_input'],c['quote'],sources)
                else:
                    _,created=verifier.check_record({'record':{'kind':'text','text':c['quote']},'source':{'file':c['file']}},'> '+c['quote']+'\n',sources)
                cache[identity]=created
            target=c['source_binding']['target']
            row=copy.deepcopy(next(row for row in cache[identity]
                if row['source_binding']['target']['start']==target['start']))
            row['id']=c['id']
            row['source_binding']['target']['key']=c['id']+':'+row['source_binding']['target']['key'].split(':',1)[1]
            checks.append(row)
        targets=semantic_targets(checks)
        self.assertEqual(len(checks),20)
        batches=plan_batches(checks,sources,semantic_request_report(sources['compiled_report']),(ROOT/'roles/verifier.txt').read_text(encoding='utf-8'),
            lambda ids:semantic_response_schema(ids,targets),normalized,SemanticResponseError)
        self.assertEqual(len(batches),1)

    def test_isolated_fictional_verification_never_mutates_frozen_source(self):
        # Existing production Verifier API can write only to a fresh separate
        # output, with no live_run.reference/continuation/publication call.
        text='More than 200 customers are live.'
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);frozen=root/'frozen';frozen.mkdir()
            (frozen/'compiled_report.md').write_text('Filings read: 10-K.txt\n\nInsight: '+text+' [10-K.txt, line 1].\n',encoding='utf-8')
            (frozen/'10-K.txt').write_text(text,encoding='utf-8')
            before={p.name:p.read_bytes() for p in frozen.iterdir()}
            sources={'compiled_report':(frozen/'compiled_report.md').read_text(encoding='utf-8'),
                     'saved_filing_texts':{'10-K.txt':text},'saved_facts':{}}
            for supported in (False,True):
                output=root/str(supported);output.mkdir()
                Verifier(SemanticFixture(supported)).run(copy.deepcopy(sources),output)
                if supported:require_verified_completion(output)
                else:
                    with self.assertRaises(ValueError):require_verified_completion(output)
                self.assertFalse((output/'desk_manifest.json').exists())
            self.assertEqual({p.name:p.read_bytes() for p in frozen.iterdir()},before)


if __name__=='__main__':unittest.main()
