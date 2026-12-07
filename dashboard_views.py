"""Read-only GUI view models. Never supplies approvals or changes evidence."""
import copy
from datetime import date

from presentation_reports import number, period
from presentation_design import chart_specs, headline_revenue, human_timestamp


HEALTH_LABELS = {'current_ratio':'Current ratio','quick_ratio':'Quick ratio','operating_margin':'Operating margin',
                 'total_debt_equity':'Total debt / equity','interest_coverage':'Interest coverage'}


def health_comparisons(records, charts):
    """Add the remaining two indicators under the same compatibility rules."""
    for key in ['operating_margin','total_debt_equity']:
        pair=records.get(key) or {}
        cur,prev=pair.get('current') or {},pair.get('previous') or {}
        compatible=(cur.get('value') is not None and prev.get('value') is not None
                    and bool(cur.get('formula')) and cur.get('formula')==prev.get('formula')
                    and bool(cur.get('unit')) and cur.get('unit')==prev.get('unit')
                    and bool((cur.get('period') or {}).get('start'))==bool((prev.get('period') or {}).get('start')))
        if compatible:
            periods=[item.get('period') or {} for item in [prev,cur]]
            compatible=all(p.get('end') for p in periods)
            if compatible and periods[0].get('start'):
                durations=[(date.fromisoformat(p['end'])-date.fromisoformat(p['start'])).days for p in periods]
                compatible=min(durations)>=350 and max(durations)<=380 and abs(durations[0]-durations[1])<=7
        series=[{'value':item['value'],'label':item['period']['end'],'period':item['period'],
                 'source':f'financial_health.json: metrics.{key}.{which}','unit':item['unit']}
                for which,item in [('previous',prev),('current',cur)]] if compatible else []
        charts['health'].append({'title':HEALTH_LABELS[key],'unit':'Percent (%)' if key=='operating_margin' else 'Times (x)',
                                 'divisor':0.01 if key=='operating_margin' else 1,'series':series,
                                 'unavailable':'Comparable evidence unavailable'})
    return charts


def dashboard_data(data, status='COMPLETED'):
    """Format already validated saved data, keeping judgments separate."""
    facts, metrics, price = data.get('facts',{}), data.get('metrics',{}), data.get('price') or {}
    company = {**data.get('run',{}).get('company',{}), **facts.get('company',{})}
    filing, review = data.get('filing',{}), data.get('review',{})
    annual = period(facts.get('current_period'))
    def metric(key):
        item=metrics.get(key,{})
        return number(item.get('value'),item.get('unit','multiple'))
    revenue=(facts.get('concepts',{}).get('revenue',{}).get('current') or {}).get('val')
    revenue_display=f'USD {revenue:,.2f}' if revenue is not None and abs(revenue)<1e6 else headline_revenue(revenue,number)
    indicators=[{'label':'Annual revenue','value':revenue_display,'period':annual,'unit':facts.get('currency','USD')},
                {'label':'Annual revenue growth','value':metric('revenue_growth'),'period':annual,'unit':'%'},
                {'label':'Annual operating margin','value':metric('operating_margin'),'period':annual,'unit':'%'},
                {'label':'Annual-EPS P/E','value':metric('pe'),'period':'Historical reference close / annual EPS · '+annual,'unit':'x'},
                {'label':'Historical LSEG close','value':f"{price.get('currency','')} {float(price['price']):,.2f}" if price.get('price') is not None else 'N/A',
                 'period':price.get('observed_at') or 'No sealed observation available','unit':price.get('currency','')}]
    health=[]
    health_records=data.get('health',{}).get('metrics',{})
    for key,label in HEALTH_LABELS.items():
        pair=health_records.get(key,{})
        cur,prev=pair.get('current') or {},pair.get('previous') or {}
        unit='fraction' if key=='operating_margin' else 'multiple'
        health.append({'label':label,'value':number(cur.get('value'),unit),'previous':number(prev.get('value'),unit),
                       'period':period(cur.get('period')),'previous_period':period(prev.get('period')),
                       'definition':cur.get('formula') or data.get('health',{}).get('formulas',{}).get(key,'Definition unavailable'),
                       'reason':cur.get('reason'),'previous_reason':prev.get('reason')})
    # Empty slots remain unavailable; chart construction still uses the existing
    # date/definition compatibility rules, never fabricated zero observations.
    chart_input={'facts':{'concepts':{key:facts.get('concepts',{}).get(key,{}) for key in ['revenue','operating_income']},
                          'current_period':facts.get('current_period') or {},'prior_period':facts.get('prior_period') or {}},
                 'health':{'metrics':{key:health_records.get(key) or {'current':{'label':HEALTH_LABELS[key]}} for key in HEALTH_LABELS}}}
    complete=status=='COMPLETED'
    checks=review.get('checks',{})
    qual=sum(item.get('passed') is True for item in checks.values())
    marks=data.get('marks',[]) if complete else []
    semantic=data.get('semantic',{}).get('checks',{}) if complete else {}
    verification=[{'label':'Qualitative sections','value':f'{qual}/{len(checks)} passed' if checks else 'Not available',
                   'detail':'Section review; separate from independent verification.'},
                  {'label':'Independent verification marks','value':f"{sum(m.get('mark')=='correct' for m in marks)}/{len(marks)} correct" if complete and marks else 'Not reached',
                   'detail':'Includes numeric, source and semantic marks; not all are numeric tests.'},
                  {'label':'Semantic decisions','value':f"{sum(c.get('supported') is True for c in semantic.values())}/{len(semantic)} supported" if complete and semantic else 'Not reached',
                   'detail':'Independent source-bound claim verification.'},
                  {'label':'Worksheet','value':'Completed' if complete else 'Not reached','detail':'Saved production stage and report/view provenance.'},
                  {'label':'Numeric Hook','value':'Completed' if complete else 'Not reached','detail':'Mandatory stage in the validated completed-run manifest.'}]
    view=data.get('view',{}).get('original_view',{}) if complete else {}
    accepted=filing.get('accepted') or filing.get('effective_filing_time')
    try:
        filing_display=human_timestamp(accepted,filing.get('timezone')) if accepted else 'Filing time unavailable'
    except (ValueError,TypeError):
        filing_display='Filing time unavailable; see exact source metadata'
    return {'company':company.get('name',company.get('ticker','Saved issuer')),'ticker':company.get('ticker',''),
            'status':status,'annual_period':annual,'filing':filing,'filing_display':filing_display,
            'recommendation':view.get('recommendation'),'thesis':view.get('thesis'),
            'deciding_evidence_id':view.get('deciding_evidence_id'),
            'indicators':indicators,'financial_health':health,'charts':health_comparisons(health_records,chart_specs(chart_input)),
            'price':price or None,'verification_details':verification,
            'qualitative_sections':[{'section':key,'disposition':value.get('disposition','Not available')} for key,value in checks.items()],
            'verification':'Completed saved verification' if complete else 'Deterministic records only; qualitative approval unresolved',
            'evidence_scope':'Saved verified analysis' if complete else 'Source/arithmetic-checked deterministic records only. Independent semantic/numerical publication verification has not completed.'}


def diagnostic_dashboard(folder):
    """Use exactly the diagnostic report's existing Python record checks."""
    from desk_evidence import EvidenceCatalog
    from desk_verifier import Verifier, load_verifier_sources
    from review_required_report import read
    sources=load_verifier_sources(folder)
    snapshot=read(folder,'evidence_catalog.json')
    catalog=EvidenceCatalog.__new__(EvidenceCatalog)
    catalog.records,catalog.sources=snapshot['evidence'],snapshot['sources']
    verified={}; verifier=Verifier(None)
    for key,row in sorted(catalog.records.items()):
        if row['kind'] not in {'xbrl_fact','calculation'}:
            continue
        shallow=copy.deepcopy(row);shallow['references']=[]
        payload={'id':key,'record':row,'source':catalog.sources[row['source_id']],
                 'inputs':{ref:catalog.records[ref] for ref in row.get('references',[])}}
        catalog.records[key]=shallow
        try:
            visible='\n'.join(catalog.render(key))
        finally:
            catalog.records[key]=row
        _,checks=verifier.check_record(payload,visible,sources)
        if checks and all(c['mark']=='correct' and not c.get('semantic') for c in checks):
            verified[key]=row
    facts=copy.deepcopy(read(folder,'facts.json'))
    for key,pair in facts.get('concepts',{}).items():
        for which in ['current','prior']:
            if 'subject.'+key+'.'+which not in verified:
                pair[which]=None
    metrics=read(folder,'metrics.json') if (folder/'metrics.json').is_file() else {}
    for key in metrics:
        if 'subject.'+key not in verified:
            metrics[key]={**metrics[key],'value':None}
    # load_verifier_sources recomputes/validates any saved Financial Health
    # artifact from its source inputs. Absence remains explicit N/A.
    health=read(folder,'financial_health.json') if (folder/'financial_health.json').is_file() else {}
    filing=read(folder,'filing_time.json') if (folder/'filing_time.json').is_file() else {}
    return dashboard_data({'facts':facts,'metrics':metrics,'health':health,'price':sources.get('market_price'),
                           'filing':filing,'review':read(folder,'review_final.json'),'run':read(folder,'run.json')},'REVIEW_REQUIRED')
