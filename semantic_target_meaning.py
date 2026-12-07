"""Literal target descriptions, not semantic verdicts or generated claims."""
import re
from decimal import Decimal

RELATIONS = {'more than':'gt', 'over':'gt', '>':'gt', 'at least':'gte', '>=':'gte',
             'less than':'lt', 'fewer than':'lt', 'under':'lt', '<':'lt',
             'at most':'lte', '<=':'lte', 'exactly':'eq',
             'about':'approx', 'approximately':'approx', 'no more than':'lte',
             'not more than':'lte', 'no fewer than':'gte', 'not less than':'gte',
             'up to':'lte'}


_CURRENCY = r'(?:[$\u20ac\u00a3]|\b(?:USD|EUR|GBP|CAD|AUD|JPY))'
_AMOUNT = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_SCALE = r'(?:thousand|million|billion|trillion)s?'
_SHARED_RANGE = re.compile(
    rf'(?<!\w)(?P<currency>{_CURRENCY})[ \t]*(?P<lower>{_AMOUNT})'
    rf'(?P<join>[ \t]*(?:[-\u2010-\u2014]|\bto\b|\band\b)[ \t]*)'
    rf'(?P<upper_currency>{_CURRENCY})?[ \t]*(?P<upper>{_AMOUNT})'
    rf'[ \t]+(?P<scale>{_SCALE})\b', re.I)


def currency_unit(value):
    return {'$':'USD', '\u20ac':'EUR', '\u00a3':'GBP'}.get(value, value.upper())


def shared_range(statement, match, unit):
    """Describe only a literal, same-currency range's shared trailing scale.

    Never borrow a unit across another amount, sentence, line or endpoint scale.
    `and` alone is not a range: it must immediately follow `between <amount>`.
    This metadata is not source validation or semantic approval.
    """
    for span in _SHARED_RANGE.finditer(statement):
        if span.span('lower') != match.span():
            continue
        if span['join'].strip().casefold() == 'and' and not re.search(
                r'\bbetween[ \t]+$', statement[:span.start()], re.I):
            continue
        if (currency_unit(span['currency']) != unit or
                span['upper_currency'] and currency_unit(span['upper_currency']) != unit):
            continue
        if Decimal(span['lower'].replace(',', '')) > Decimal(span['upper'].replace(',', '')):
            continue
        def literal(group):
            start, end = span.span(group)
            return {'text': statement[start:end], 'start': start, 'end': end}
        return {'relation': 'inclusive_range', 'endpoint': 'lower',
                'text': span[0], 'start': span.start(), 'end': span.end(),
                'lower': literal('lower'), 'upper': literal('upper'),
                'unit': unit, 'scale': span['scale'].casefold().rstrip('s'),
                'scale_source': literal('scale')}
    return None


def describe(statement, match):
    """All spans refer to the unmodified statement, with end exclusive."""
    before, after = statement[:match.start()], statement[match.end():]
    start, end = match.span()
    details = None
    percent = re.match(r'\s*(?:%|percent\b)(?:\s+pricing(?:[- ]model))?', after, re.I)
    rank = re.search(r'\b(top|bottom)[\s\u2010-\u2014-]+$', before, re.I)
    count = re.match(r'\s+(customers?|commitments?|employees?|sites?|trials?)\b', after, re.I)
    currency = re.search(r'([$€£]|\b(?:USD|EUR|GBP|CAD|AUD|JPY))\s*$', before)
    if percent:
        end += percent.end()
        details = {'category':'percentage', 'unit':'percent', 'relation':'as_stated',
                   'qualifier':'', 'role':'pricing_model' if 'pricing' in percent[0].casefold() else 'stated_percentage'}
    elif rank:
        start = rank.start()
        details = {'category':'ranking_category', 'unit':'rank_threshold',
                   'relation':rank[1].casefold()+'_n', 'qualifier':rank[0].strip(),
                   'role':'ranked_group_boundary_not_population_count'}
    elif count and not currency:
        end += count.end()
        qualifier = re.search(r'\b(no more than|not more than|no fewer than|not less than|more than|over|at least|less than|fewer than|under|at most|up to|exactly|about|approximately)\s+$|([<>]=?)\s*$', before, re.I)
        if qualifier:start=qualifier.start()
        wording=qualifier[0].strip() if qualifier else ''
        details = {'category':'operational_count', 'unit':count[1].casefold().rstrip('s'),
                   'relation':RELATIONS[wording.casefold()] if qualifier else 'eq',
                   'qualifier':wording, 'role':'population_count_or_bound'}
    elif currency:
        start=currency.start()
        unit=currency_unit(currency[1])
        scale=re.match(r'\s+(thousand|million|billion|trillion)s?\b',after,re.I)
        if scale:end+=scale.end()
        details={'category':'monetary_amount','unit':unit,'relation':'as_stated','qualifier':'',
                 'scale':scale[1].casefold() if scale else None,'role':'stated_amount'}
        if scale is None:
            shared = shared_range(statement, match, unit)
            if shared is not None:
                details['scale'] = shared['scale']
                details['shared_range'] = shared
    if details is not None:
        details.update(value=match.group(), phrase={'text':statement[start:end],'start':start,'end':end})
    return details


def conflicts(statement, match, quote, number_pattern):
    """Reject explicit incompatible units/categories/operators, never approve.

    Only compare like numeric values. Missing values/source identity are checked
    independently. Broader causality, period and meaning remain semantic checks.
    """
    claimed=describe(statement,match)
    if claimed is None:return False
    value=Decimal(match.group().replace(',',''))
    candidates=[describe(quote,m) for m in number_pattern.finditer(quote)
                if Decimal(m.group().replace(',',''))==value]
    candidates=[c for c in candidates if c is not None]
    if not candidates:return False
    fields=('category','unit','relation')
    return not any(all(claimed.get(k)==source.get(k) for k in fields)
                   and (not claimed.get('scale') or not source.get('scale')
                        or claimed['scale']==source['scale']) for source in candidates)
