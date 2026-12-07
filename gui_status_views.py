"""Additive display-only status projection over the frozen dashboard renderer."""
import dashboard_views as base
import copy
import re

ORIGINAL = base.dashboard_data


def group_findings(notices):
    """Display groups only; no severity, status or saved finding is changed.

    A shared field alone never proves a duplicate. Only identical field/text
    findings or exact quoted duplicate-Insight claims share a key.
    Unlocated/ambiguous findings remain separate.
    """
    groups = []
    indexed = {}
    for index, original in enumerate(notices):
        row = copy.deepcopy(original)
        text = row['explanation']
        field = re.search(r'sections\["[^"]+"\]\[\d+\]\.\w+|\binsight\.text\b', text)
        quotes = re.findall(r'["\u201c]([^"\u201d]+)["\u201d]', text)
        duplicate = bool(re.match(r'^(?:insight\.text:\s*)?(?:Insight duplicates\b|Exact duplicate of\b)', text, re.I)
                         and 'insight' in text.lower() and len(quotes) == 1)
        if duplicate:
            key = (row['section'], 'duplicate_insight', ' '.join(quotes[0].split()))
            row['field'] = 'insight.text'
        elif field:
            row['field'] = field[0]
            key = (row['section'], 'exact_finding', field[0], text)
        else:
            key = ('unlocated', index)
        if key not in indexed:
            grouped = {**row, 'raw_findings': [], 'finding_count': 0,
                       'grouping_basis': 'Exact duplicate Insight claim' if duplicate else
                           'Exact same field and finding text' if field else 'Unlocated finding; not merged'}
            indexed[key] = grouped
            groups.append(grouped)
        group = indexed[key]
        group['raw_findings'].append(row)
        group['finding_count'] += 1
        if group['finding_count'] > 1:
            group['explanation'] = (f"{group['finding_count']} saved findings affect this "
                                    + ('duplicate Insight claim.' if duplicate else 'exact finding. See all original findings below.'))
    return groups


def dashboard_data(data, status='COMPLETED'):
    view = ORIGINAL(data, status)
    notices=[]
    for section, check in data.get('review',{}).get('checks',{}).items():
        for issue in check.get('issues',[]):
            text=issue.get('text','') if isinstance(issue,dict) else str(issue)
            notices.append({'section':section,'blocking':True,'explanation':text,
                            'original_finding':copy.deepcopy(issue)})
    raw_findings = copy.deepcopy(notices)
    notices = group_findings(notices)
    for key in ('pe','free_cash_flow'):
        record=data.get('metrics',{}).get(key)
        if record and record.get('value') is None:
            notices.append({'section':'Valuation','field':key,'blocking':False,
                'explanation':record.get('reason') or 'This calculation is unavailable in the saved evidence; N/A is not zero.'})
    for item in view['financial_health']:
        if item['reason']:
            notices.append({'section':'Financial Health','field':item['label'],'blocking':False,'explanation':item['reason']})
    semantic=data.get('semantic',{}).get('checks',{})
    for key, decision in semantic.items():
        if decision.get('supported') is not True:
            notices.append({'section':'Independent verification','field':key,'blocking':True,
                            'explanation':decision.get('reason') or 'Independent semantic support is unresolved.'})
    # Saved negative checks must never appear as "Not reached" when supplied.
    marks=data.get('marks',[])
    if marks:
        view['verification_details'][1]['value']=f"{sum(m.get('mark')=='correct' for m in marks)}/{len(marks)} correct"
    if semantic:
        view['verification_details'][2]['value']=f"{sum(c.get('supported') is True for c in semantic.values())}/{len(semantic)} supported"
    view['qualitative_sections'] = [{'section': section, 'disposition': check.get('disposition'),
                                     'passed': check.get('passed')}
                                    for section, check in data.get('review', {}).get('checks', {}).items()]
    view['review_notes'] = [{'section': section,
                            'explanation': note.get('text', '') if isinstance(note, dict) else str(note),
                            'original_finding': copy.deepcopy(note)}
                           for section, check in data.get('review', {}).get('checks', {}).items()
                           for note in check.get('notes', [])]
    view['analysis_notices']=notices
    view['analysis_raw_findings']=raw_findings
    view['view_contract']='team9.gui-status.v1'
    return view


def install():
    base.dashboard_data = dashboard_data
