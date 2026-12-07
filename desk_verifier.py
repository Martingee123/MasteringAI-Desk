"""Independent verification: inputs are report, saved filing texts, and saved facts only."""

import ast
import copy
import html
import hashlib
import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path

from quoted_calculations import parse_quoted_calculation, correction_text, AMOUNT, DATE
from semantic_batches import plan_batches, blocks
from semantic_evidence import EvidenceSelector
from sourced_claims import check_claim, finish_claim
from insight_contract import parse_insight
from claim_validation import mask_source_context_numbers
from semantic_target_meaning import describe as describe_target, conflicts as target_meaning_conflicts


NUMBER = re.compile(r"(?<![\w.])-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?(?!\w|\.\d)")
RECORD = re.compile(r"<!-- desk-record (.*?) -->\s*\n(.*?)<!-- /desk-record -->", re.S)
PROSE = re.compile(r"<!-- desk-prose -->\s*\n(.*?)<!-- /desk-prose -->", re.S)
PROSE_EVIDENCE = re.compile(r"<!-- desk-prose-evidence (.*?) -->\s*\n<!-- desk-prose -->\s*\n(.*?)<!-- /desk-prose -->", re.S)
THESIS = re.compile(r"<!-- advisor-thesis -->.*?<!-- /advisor-thesis -->", re.S)
LEGACY_THESIS = re.compile(r"(?ms)^Thesis:.*?(?=^Deciding number:|^## |\Z)")
DESK_RECORD_METADATA = re.compile(r"<!-- desk-record .*? -->")
XBRL = re.compile(r"^(.+?):\s+(-?[\d.,]+(?:[eE][+-]?\d+)?)\s+(\S+)\s+\[([^;]+);\s*([^;]+);\s*(instant|\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2});\s*(.*?)\]$")


def prose_evidence_contexts(report, sources):
    """Bind prose to rendered records, independently checking their saved lines.

    Legacy reports without bindings keep their existing strict numeric fallback.
    No role artifacts or evidence catalog enter the independent Verifier.
    """
    records, duplicates = {}, set()
    for match in RECORD.finditer(report):
        try:
            payload = json.loads(match[1])
            key, row = payload['id'], payload['record']
            if key in records:
                if records[key] != payload:
                    duplicates.add(key)
            else:
                records[key] = payload
        except (ValueError, KeyError, TypeError):
            continue  # The normal record verifier reports malformed records.
    contexts = []
    for match in PROSE_EVIDENCE.finditer(report):
        selected = {}
        try:
            refs = json.loads(match[1])
            if not isinstance(refs, list) or any(not isinstance(key, str) for key in refs):
                raise ValueError('Invalid prose evidence references')
            for key in refs:
                if key in duplicates:
                    raise ValueError('Conflicting rendered evidence')
                payload = records[key]
                row = payload['record']
                if row['kind'] != 'text':
                    continue
                filename, line = payload['source']['file'], row['line']
                lines = sources['saved_filing_texts'].get(filename, '').splitlines()
                if (type(line) is not int or not 0 < line <= len(lines)
                        or normalized(row['text']) != normalized(lines[line - 1])):
                    raise ValueError('Prose evidence differs from its saved source line')
                selected[key] = row
        except (ValueError, KeyError, TypeError):
            selected = {}  # Fail closed: no contextual numeric exemptions.
        contexts.append((*match.span(2), selected))
    return contexts


class SemanticResponseError(ValueError):
    """Incomplete or invalid model verification must never produce a verified report."""


def require_verified_completion(folder):
    """A reproducible marked report is not necessarily an approved report."""
    folder = Path(folder)
    marks = json.loads((folder / 'verification_marks.json').read_text(encoding='utf-8'))
    semantic = json.loads((folder / 'verifier_semantic_results.json').read_text(encoding='utf-8'))
    if (not isinstance(marks, list) or not marks
            or any(not isinstance(row, dict) or row.get('mark') != 'correct' for row in marks)
            or semantic.get('complete') is not True
            or not isinstance(semantic.get('checks'), dict)
            or any(not isinstance(row, dict) or row.get('supported') is not True
                   for row in semantic['checks'].values())):
        raise ValueError('Independent verification has unresolved numerical or semantic findings; completed publication is blocked.')


def semantic_targets(checks):
    return {c['id']: c['source_binding']['target']['key'] for c in checks
            if (c.get('source_binding') or {}).get('target')}


def semantic_response_schema(ids, targets=None):
    correction = {"type": ["object", "null"], "properties": {
        name: {"type": "string"} for name in ("file", "line", "value", "period", "definition")},
        "required": ["file", "line", "value", "period", "definition"], "additionalProperties": False}
    check = {"type": "object", "properties": {
        "supported": {"type": "boolean"}, "reason": {"type": "string", "minLength": 1},
        "correction": correction}, "required": ["supported", "reason", "correction"],
        "additionalProperties": False}
    properties = {key: {"$ref": "#/$defs/semantic_check"} for key in ids}
    for key in ids:
        if key in (targets or {}):
            properties[key] = copy.deepcopy(check)
            properties[key]['properties']['target'] = {'type': 'string', 'enum': [targets[key]]}
            properties[key]['required'].append('target')
    return {"type": "object", "properties": {"checks": {
        "type": "object", "properties": properties,
        "required": list(ids), "additionalProperties": False}}, "required": ["checks"],
        "additionalProperties": False, "$defs": {"semantic_check": check}}


def semantic_request_report(original):
    """Return the exact compiled-report text used to plan semantic requests.

    Keep thesis redaction and desk-record metadata removal in one place so
    saved-request validation can compare the same line-numbered text.
    """
    report = THESIS.sub("[Investment Advisor thesis skipped by Verifier]", original)
    if not THESIS.search(original):
        report = LEGACY_THESIS.sub("[Investment Advisor thesis skipped by Verifier]\n\n", report, count=1)
    return DESK_RECORD_METADATA.sub("", report)


def load_semantic_response(content):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise SemanticResponseError(f"Verifier semantic response contains a duplicate JSON key: {key}.")
            result[key] = value
        return result
    return json.loads(content, object_pairs_hook=unique_object)


def validate_semantic_response(answer, expected_ids, targets=None):
    """Validate coverage independently of whether the API enforces its JSON schema."""
    if not isinstance(answer, dict) or set(answer) != {"checks"} or not isinstance(answer["checks"], dict):
        raise SemanticResponseError("Verifier semantic response must contain a checks object keyed by every requested number ID.")
    checks = answer["checks"]
    expected = set(expected_ids)
    missing, unexpected = sorted(expected - checks.keys()), sorted(checks.keys() - expected)
    if missing or unexpected:
        raise SemanticResponseError(
            f"Verifier semantic check coverage mismatch: expected {len(expected)}, received {len(checks)}; "
            f"missing: {', '.join(missing) or 'none'}; unexpected: {', '.join(unexpected) or 'none'}.")
    for key, check in checks.items():
        fields = {'supported', 'reason', 'correction'}
        if (targets is not None and key in targets) or (targets is None and isinstance(check, dict) and 'target' in check):
            fields.add('target')
        if (not isinstance(check, dict) or set(check) != fields
                or type(check["supported"]) is not bool or not isinstance(check["reason"], str)
                or not check["reason"].strip()):
            raise SemanticResponseError(f"Verifier semantic check {key} must contain a boolean supported, a nonempty reason, and a correction.")
        if 'target' in fields and (not isinstance(check['target'], str)
                or (targets is not None and check['target'] != targets[key])):
            raise SemanticResponseError(f'Verifier semantic check {key} has an incorrect target association.')
        correction = check["correction"]
        if correction is not None and (not isinstance(correction, dict)
                or set(correction) != {"file", "line", "value", "period", "definition"}
                or any(not isinstance(value, str) for value in correction.values())):
            raise SemanticResponseError(f"Verifier semantic check {key} has an invalid correction.")
    return checks


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def normalized(text):
    text = html.unescape(unicodedata.normalize("NFKC", text))
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"[*_`#>|]", "", text)
    return re.sub(r"\s+", "", text).casefold()


def decimal(value):
    if isinstance(value, bool):
        raise ValueError("A boolean is not a financial number")
    result = Decimal(str(value).replace(",", ""))
    if not result.is_finite():
        raise ValueError("A non-finite number is not supported")
    return result


def fact_records(saved):
    records = {}
    def add(data, prefix):
        for name, concept in data.get("concepts", {}).items():
            for period in ("current", "prior"):
                row = concept.get(period)
                if row:
                    records[f"{prefix}.{name}.{period}"] = {**row, "ticker": data["company"]["ticker"],
                                                           "label": concept["label"]}
    subject = saved.get("facts.json", {})
    add(subject, "subject")
    for filename, data in saved.items():
        if filename.endswith("_facts.json") and filename != "input_facts.json":
            add(data, "peer." + data.get("company", {}).get("ticker", filename[:-11]))
    price = saved.get("input_facts.json", {})
    if price.get("price") is not None:
        records["price"] = {"val": price["price"], "unit": price.get("currency", subject.get("currency")),
                            "source": price.get("source", "CLI --price"), "label": "Share price used for valuation",
                            "instrument": price.get("instrument"), "date": price.get("date"),
                            "observed_at": price.get("observed_at"), "field": price.get("field"),
                            "adjustment": price.get("adjustment"),
                            "market_price_sha256": price.get("market_price_sha256"),
                            "filing_accession": price.get("accession"),
                            "accepted_at": price.get("accepted"),
                            "effective_filing_time": price.get("effective_filing_time"),
                            "supplied_at": price.get("run_time")}
    return records


def load_verifier_sources(folder):
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"Required Lab 03 saved run missing: {folder}")
    report_path = next((folder / name for name in ("compiled_report.md", "report.md") if (folder / name).is_file()), None)
    if report_path is None:
        raise ValueError(f"Required Lab 03 input missing: compiled_report.md or report.md in {folder}")
    if not (folder / "facts.json").is_file():
        raise ValueError(f"Required Lab 03 input missing: facts.json in {folder}")
    # An explicit allowlist prevents role requests, outputs, instructions and metrics
    # from becoming Verifier inputs. Ratios must be recomputed, not trusted caches.
    texts = {p.name: p.read_text(encoding="utf-8") for p in folder.glob("*.txt")
             if p.name in {"10-K.txt", "10-Q.txt", "8-K.txt", "earnings_release.txt"}}
    if not texts:
        raise ValueError(f"Required Lab 03 input missing: saved filing texts in {folder}")
    facts = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*facts.json")
             if p.name == "facts.json" or p.name.endswith("_facts.json")}
    run_path = folder / "run.json"
    run = json.loads(run_path.read_text(encoding="utf-8")) if run_path.is_file() else {}
    market_price = None
    if (folder / "market_price.json").is_file() or run.get("market_price_sha256"):
        from market_price_provenance import validate_record
        market_price = validate_record(folder, required=True)
    health_path = folder / "financial_health.json"
    health = None
    if health_path.is_file():
        import financial_health
        raw_path = folder / "companyfacts.json"
        history_path = folder / "filing_history.json"
        submissions_path = folder / "submissions.json"
        if not all(p.is_file() for p in (raw_path, history_path, submissions_path)):
            raise ValueError("Financial health verification is missing saved SEC source inputs.")
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
        history = json.loads(history_path.read_text(encoding="utf-8"))
        submissions = json.loads(submissions_path.read_text(encoding="utf-8"))
        subject = facts.get("facts.json", {})
        company = subject.get("company", {})
        health = financial_health.calculate(raw, subject, history, submissions, company)
        saved_health = json.loads(health_path.read_text(encoding="utf-8"))
        if saved_health != health:
            raise ValueError("Saved financial health inputs or scorecard differ from SEC Company Facts.")
    report = report_path.read_text(encoding="utf-8")
    if not report.splitlines() or not report.splitlines()[0].startswith("Filings read:"):
        raise ValueError("Required Lab 03 filings line is missing from the compiled report.")
    if health is not None:
        import financial_health
        scorecard_records = []
        for match in RECORD.finditer(report):
            payload = json.loads(match[1])
            if payload.get('record', {}).get('kind') == 'financial_health':
                scorecard_records.append((payload, match[2]))
        expected_payload = {"id": "financial_health",
                            "record": {"kind": "financial_health", "scorecard": health},
                            "source": {"file": "financial_health.json"}}
        if (len(scorecard_records) != 1 or scorecard_records[0][0] != expected_payload or
                scorecard_records[0][1].rstrip("\n") != financial_health.render_section(health).rstrip("\n")):
            raise ValueError("Compiled financial health section differs from its verified SEC inputs.")
    result = {"compiled_report": report, "saved_filing_texts": texts, "saved_facts": facts}
    if market_price is not None:
        result["market_price"] = market_price
    if health is not None:
        result["financial_health"] = health
    return result


def find_fact(claim, records):
    fields = ("tag", "start", "end", "unit", "accn", "ticker")
    matches = [r for r in records.values() if r.get("tag") and all(r.get(k) == claim.get(k) for k in fields)]
    return matches[0] if matches and len({str(r["val"]) for r in matches}) == 1 else None


def source_label(row):
    return (f"{row.get('ticker', '')} {row.get('tag', '')}; {row.get('start', 'instant')} to {row.get('end', '')}; "
            f"{row.get('accn', '')}; {row.get('filing_url', '')}")


def evaluate(expression):
    """Decimal arithmetic on a small whitelist, without eval or executable model code."""
    expression = re.sub(r"(?<=\d),(?=\d)", "", expression)
    tree = ast.parse(expression, mode="eval")
    if len(list(ast.walk(tree))) > 64:
        raise ValueError("Oversized arithmetic")
    literals = []
    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = decimal(ast.get_source_segment(expression, node))
            literals.append(value)
            return value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = walk(node.operand)
            if isinstance(node.op, ast.USub):
                literals[-1] = -literals[-1]
                return -value
            return value
        if isinstance(node, ast.BinOp):
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add): return a + b
            if isinstance(node.op, ast.Sub): return a - b
            if isinstance(node.op, ast.Mult): return a * b
            if isinstance(node.op, ast.Div): return a / b
        raise ValueError("Only arithmetic on numeric literals is permitted")
    return walk(tree.body), literals


def canonical_calculation(key, refs, facts):
    """Rebuild known desk formulas using the saved source values, including price."""
    prefix, _, metric = key.rpartition(".")
    definitions = {
        "revenue_growth": (["revenue.current", "revenue.prior"], "{0} / {1} - 1"),
        "operating_margin": (["operating_income.current", "revenue.current"], "{0} / {1}"),
        "return_on_average_equity": (["net_income.current", "equity.current", "equity.prior"], "{0} / (({1} + {2}) / 2)"),
        "debt_to_equity": (["long_term_debt.current", "current_debt.current", "equity.current"], "({0} + {1}) / {2}"),
        "free_cash_flow": (["cash_from_operations.current", "capex.current"], "{0} - {1}"),
        "pe": (["price", "diluted_eps.current"], "{0} / {1}"),
    }
    if metric not in definitions:
        return None
    suffixes, template = definitions[metric]
    expected = [r if r == "price" else prefix + "." + r for r in suffixes]
    if refs != expected or any(r not in facts for r in refs):
        return None
    return template.format(*(str(facts[r]["val"]) for r in refs))


TARGET_CONTRACT = 'Semantic target contract v1'


def context_spans(statement, source):
    """Classify documented context, never erase or approve its meaning."""
    def lexical(text):
        text = re.sub('[\u2010\u2011\u2012\u2013\u2014\u2212]', '-', text)
        return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', text)).casefold()
    masked = mask_source_context_numbers(statement, {'cited': {'kind': 'text', 'text': source}})
    candidates = []
    period = r'\b(?:(?:first|second|third|fourth) quarter (?:of )?)?(?:fiscal(?: year)?\s+|FY\s*)\d{4}\b'
    for match in re.finditer(period, statement, re.I):
        candidates.append(('reporting_period', match,
                           not masked[match.start():match.end()].strip()))
    # Dates and identifiers are reviewed as context claims, not amounts. Only
    # exact source-supported labels get this classification; no digit stripping.
    patterns = (
        ('date', r'\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2},?\s+\d{4}\b'),
        ('identifier', r'\b(?:[A-Z]{1,10}[-\u2010\u2011][A-Z0-9]*\d[A-Z0-9]*|[A-Z]{1,10}\d[A-Z0-9]*|Unit\s+\d+)\b'),
        ('nonfinancial_quantity', r'\b\d+\s+(?:segments|products|offices)\b'),
    )
    for kind, pattern in patterns:
        for match in re.finditer(pattern, statement):
            label = lexical(match.group())
            if re.match(r'(?:USD|EUR|GBP|CAD|AUD|JPY)(?:[-\s]|\d)', match.group()):
                continue
            if kind == 'identifier' and re.fullmatch(r'FY\d{4}', match.group()):
                continue  # Typed fiscal periods use the stricter period matcher.
            supported = bool(re.search(r'(?<!\w)' + re.escape(label) + r'(?!\w)', lexical(source)))
            candidates.append((kind, match, supported))
    return [{'kind': kind, 'text': match.group(), 'start': match.start(), 'end': match.end(), 'supported': supported}
            for kind, match, supported in candidates]


def numeric_target_kind(statement, match):
    """Describe a numeric span without certifying its value or source meaning.

    Unknown numbers remain independently reviewed; lexical classification never
    exempts a claim from source, period, unit or semantic checks.
    """
    before, after = statement[:match.start()], statement[match.end():]
    heading = re.match(r'^\s*(?:ITEM|PART|NOTE|SECTION)\s+\d+[A-Za-z]?\b', statement, re.I)
    if heading and match.end() <= heading.end():
        return 'document_heading'
    if re.search(r'\.\s*\($', before) and re.fullmatch(r'\)\s*', after):
        return 'footnote_marker'
    # Explicit amounts/rates take precedence over operational vocabulary.
    if (re.search(r'(?:[$€£]|\b(?:USD|EUR|GBP|CAD|AUD|JPY))\s*$', before)
            or re.match(r'\s*(?:%|percent\b|(?:thousand|million|billion|trillion)s?\b|[xX]\b)', after)):
        return 'financial_number'
    if (re.search(r'\btop\s*$', before, re.I)
            or re.match(r'\s+top\s+\d+\s+commitments?\b', after, re.I)
            or re.match(r'\s+(?:(?:[A-Z][\w-]*)\s+){0,3}(?:customers?|commitments?|biopharmas?|employees?|sites?|trials?)\b', after)):
        return 'operational_count'
    # Financial labels are local to the target's clause, not another sentence.
    clause = re.split(r'[.;!?\n]', before)[-1]
    if re.search(r'\b(?:revenues?|sales|income|profit|earnings|EPS|margin|growth|ratio|debt|cash|assets?|liabilities|equity|yield|price|costs?|expenses?)\b', clause, re.I):
        return 'financial_number'
    return 'source_number'


class Verifier:
    def __init__(self, client):
        self.client = client
        self.checks = []
        self.precise_targets = True
        self.meaning_metadata = True

    def add(self, original, mark, reason, correction="", source="", **extra):
        row = {"id": f"number_{len(self.checks) + 1}", "original": str(original), "mark": mark,
               "reason": reason, "correction": str(correction), "source": source, **extra}
        self.checks.append(row)
        return row

    def target_checks(self, statement, source_context, valid, *, file, quote,
                      source, period, definition, binding=None, quoted_input=None):
        contexts = context_spans(statement, source_context)
        numbers = [m for m in NUMBER.finditer(statement)
                   if not any(c['start'] <= m.start() and m.end() <= c['end'] for c in contexts)]
        result = []
        for match in numbers or [None]:
            value = match.group() if match else 'Source-bound claim context'
            kind = numeric_target_kind(statement, match) if match else 'context_claim'
            start, end = match.span() if match else (0, len(statement))
            passed = valid(match) if callable(valid) else valid
            passed = bool(passed) and all(c['supported'] for c in contexts)
            if self.meaning_metadata and match and quoted_input is not None:
                passed = passed and not target_meaning_conflicts(statement, match, quote, NUMBER)
            row = self.add(value, 'correct' if passed else 'unsupported',
                'Source binding checked; independent semantic support pending.' if passed else
                'Cited source identity or financial literal is unsupported.',
                source=source, file=file, quote=quote, period=period,
                definition=definition,
                source_binding=copy.deepcopy(binding or {}), semantic=True)
            if quoted_input is not None:
                row['quoted_input'] = quoted_input
                row['source_binding']['statement'] = statement
            row['source_binding']['target'] = {
                'key': f"{row['id']}:{kind}:{start}:{end}:{value}",
                'kind': kind, 'text': match.group() if match else statement,
                'start': start, 'end': end,
                'offset_basis': 'statement' if quoted_input is not None else 'quote', 'context': contexts}
            if self.meaning_metadata and match:
                meaning = describe_target(statement, match)
                if meaning is not None:
                    meaning['offset_basis'] = row['source_binding']['target']['offset_basis']
                    row['source_binding']['target']['meaning'] = meaning
            result.append(row)
        return result

    def check_insight_paraphrase(self, insight, paragraph, actual, sources):
        """Bind to the cited saved line, not to invented quote text.

        A matching literal is provisional. The same independent semantic batch
        must still accept the full claim's meaning, period, units and definition.
        """
        filename, line = insight['file'], int(insight['line'])
        literals = list(NUMBER.finditer(insight['claim']))
        source_numbers = {decimal(m.group()) for m in NUMBER.finditer(actual)}
        masked_claim = insight['claim']
        if actual.strip():
            # A documented fiscal-year label may live in the table header.
            # Use the same bounded context selector as the semantic batch;
            # never borrow dates or units from another table/section.
            lines = sources['saved_filing_texts'][filename].splitlines()
            selector = EvidenceSelector(sources, '', {filename: blocks(lines, filing=True)},
                                        normalized, SemanticResponseError)
            indexes = selector.source_context({'id': 'Insight source context'}, filename, {line - 1})
            context = '\n'.join(lines[i] for i in sorted(indexes))
            masked_claim = mask_source_context_numbers(insight['claim'], {'cited': {'kind': 'text', 'text': context}})
        if self.precise_targets:
            return self.target_checks(insight['claim'], context if actual.strip() else '',
                lambda match: bool(actual.strip()) and (match is None or decimal(match.group()) in source_numbers),
                file=filename, quote=actual, quoted_input=paragraph,
                source=f"{filename}, line {line}: {actual or '[cited line missing]'}",
                period='Period asserted in the Insight and its cited source context',
                definition='Full Insight claim, preserving subject, causality and qualifications: ' + insight['claim'],
                binding={'insight': {'file': filename, 'line': line}, **(
                    {'quotation':{'file':filename,'line':line,
                                  'sha256':hashlib.sha256(actual.encode('utf-8')).hexdigest()}}
                    if self.meaning_metadata and actual else {})})
        checks = []
        for literal in literals or [None]:
            value = literal.group() if literal else 'Insight claim'
            contextual = literal is not None and not masked_claim[literal.start():literal.end()].strip()
            valid = bool(actual.strip()) and (literal is None or contextual or decimal(value) in source_numbers)
            check = self.add(value, 'correct' if valid else 'unsupported',
                'Cited source line and numeric literal validated; independent semantic support pending.' if valid else
                'Cited source line is missing or does not contain this Insight numeric literal.',
                source=f"{filename}, line {line}: {actual or '[cited line missing]'}",
                file=filename, quote=actual, quoted_input=paragraph,
                period='Period asserted in the Insight and its cited source context',
                definition='Full paraphrased Insight claim (including any causal interpretation): ' + insight['claim'],
                source_binding={'insight': {'file': filename, 'line': line}},
                semantic=True, insight=True)
            checks.append(check)
        return checks

    def check_quoted_calculation(self, line, sources):
        calculation = parse_quoted_calculation(line)
        if calculation is None:
            return None
        saved = fact_records(sources["saved_facts"])
        tags = set(re.findall(r"\b(?:us-gaap|ifrs-full):[A-Za-z][A-Za-z0-9]*", line))
        accessions = set(re.findall(r"\b\d{10}-\d{2}-\d{6}\b", line))
        files = [name for name in sources["saved_filing_texts"] if name in line]
        cited_lines = set()
        for match in re.finditer(r"\blines?\s+(\d+)(?:\s*[-–]\s*(\d+))?", line, re.I):
            start, end = int(match[1]), int(match[2] or match[1])
            # Bounds prevent an invented citation range from allocating huge sets.
            if 0 < start <= end and end - start <= 1000:
                cited_lines.update(range(start, end + 1))
        input_checks = []
        canonical_inputs = []
        for operand in calculation.inputs:
            candidates = [row for row in saved.values() if row.get("tag")
                          and decimal(row["val"]) == operand.value
                          and (not operand.period or row.get("end") == operand.period)
                          and (not tags or row["tag"] in tags)
                          and (not accessions or row.get("accn") in accessions)]
            identities = {(r.get("ticker"), r.get("tag"), r.get("start"), r.get("end"), r.get("accn"), r.get("unit")) for r in candidates}
            canonical = candidates[0] if len(identities) == 1 else None
            canonical_inputs.append(canonical)
            found = []
            for filename in files:
                for n, text in enumerate(sources["saved_filing_texts"][filename].splitlines(), 1):
                    if cited_lines and n not in cited_lines:
                        continue
                    if any(decimal(m.group()) == decimal(operand.number) for m in NUMBER.finditer(text)):
                        found.append((filename, n, text))
            problems = []
            if not operand.period and calculation.kind == "growth":
                problems.append("Quoted growth input has no specified period.")
            if tags and canonical is None:
                problems.append("Quoted input has no exact saved XBRL value/tag/period/accession match.")
            if files and not found:
                problems.append("Quoted input does not occur at its cited saved filing line.")
            if not files and not (tags and canonical):
                problems.append("Quoted input has no explicit, validated filing or XBRL citation.")
            if canonical and operand.currency:
                currency = {"€": "EUR", "£": "GBP", "¥": "JPY"}.get(operand.currency, operand.currency)
                if currency != "$" and currency != canonical.get("unit"):
                    problems.append("Quoted currency differs from its saved fact unit.")
            filename, n, quote = found[0] if found else (None, None, "")
            if canonical and filename and filename in {"10-K.txt", "10-Q.txt", "8-K.txt"} and canonical.get("form") != filename[:-4]:
                problems.append("Quoted fact form differs from the cited filing.")
            source = f'{filename}, line {n}: {quote}' if found else source_label(canonical) if canonical else "Unverified quoted input"
            if canonical:
                source += "; " + source_label(canonical)
            check = self.add(operand.number, "unsupported" if problems else "correct",
                             "; ".join(problems) or "Quoted input matches saved source; period/definition review required for filing lines.",
                             source=source, semantic=bool(found), file=filename, quote=quote,
                             period=operand.period or "as specified by the quoted input",
                             definition=calculation.definition + "; financial measure asserted in: " + line[:line.find(operand.text)],
                             quoted_input=operand.text)
            input_checks.append(check)
        errors = list(calculation.errors)
        if all(canonical_inputs):
            if len({r["unit"] for r in canonical_inputs}) != 1:
                errors.append("Saved input currencies/units differ.")
            if calculation.kind == "growth":
                from datetime import date
                periods = [r for r in canonical_inputs if r.get("start")]
                if len(periods) != 2:
                    errors.append("Growth needs two duration facts, not instants.")
                else:
                    days = [(date.fromisoformat(r["end"]) - date.fromisoformat(r["start"])).days for r in periods]
                    if abs(days[0] - days[1]) > 14:
                        errors.append("Quoted growth input periods are not comparable durations.")
            elif len({r.get("end") for r in canonical_inputs}) != 1:
                errors.append("Quoted ratio inputs have different periods.")
        if any(c["mark"] != "correct" for c in input_checks):
            errors.append("Quoted input provenance is unsupported; arithmetic is conditional on those inputs.")
        arithmetic = calculation.expression + " = " + correction_text(calculation)
        quoted = "; ".join(f"{operand.text} (period {operand.period or 'unspecified'}): {c['source']}"
                           for operand, c in zip(calculation.inputs, input_checks))
        result_checks = []
        for check in input_checks:
            check['calculation_context'] = {'definition': calculation.definition,
                'arithmetic': arithmetic, 'operands': [
                    {'quoted_input': operand.text, 'period': operand.period, 'scale': str(operand.scale),
                     'currency': operand.currency, 'source': source_check['source'],
                     'fact': copy.deepcopy(canonical)}
                    for operand, source_check, canonical in zip(calculation.inputs, input_checks, canonical_inputs)]}
        for result in calculation.results:
            equal = calculation.recomputed is not None and abs(result.value - calculation.recomputed) <= result.tolerance
            check = self.add(result.text, "unsupported" if errors else "correct" if equal else "wrong",
                             "; ".join(errors) or "Recomputed from the quoted inputs in code.",
                             correction_text(calculation, exact="/" in result.text), "Arithmetic from quoted inputs: " + arithmetic + "; " + quoted,
                             arithmetic=arithmetic, quoted_calculation=True)
            result_checks.append(check)
        return calculation, result_checks, input_checks

    def unclaimed_calculation_numbers(self, line, calculation):
        """A recognized calculation must not hide other unsupported prose numbers."""
        spans = [m.span() for m in AMOUNT.finditer(line)] + [(r.start, r.end) for r in calculation.results]
        spans += [m.span() for m in DATE.finditer(line)]
        for pattern in (r"https?://\S+", r"\b\d{10}-\d{2}-\d{6}\b", r"\b(?:10-[KQ]|8-K)\b",
                        r"\blines?\s+\d+(?:\s*[-–]\s*\d+)?", r"\b\d+[- ](?:week|month|year)s?\b"):
            spans += [m.span() for m in re.finditer(pattern, line, re.I)]
        remainder = list(line)
        for a, b in spans:
            remainder[a:b] = " " * (b - a)
        checks = []
        for match in NUMBER.finditer("".join(remainder)):
            check = self.add(match.group(), "unsupported", "Additional prose number has no validated source.")
            checks.append((match.start(), match.end(), check))
        return checks

    def check_record(self, payload, visible, sources):
        row = payload["record"]
        kind = row["kind"]
        saved = fact_records(sources["saved_facts"])
        if kind == "financial_health":
            import financial_health
            expected = sources.get("financial_health")
            valid = (expected is not None and payload == {"id": "financial_health",
                     "record": {"kind": "financial_health", "scorecard": expected},
                     "source": {"file": "financial_health.json"}}
                     and visible.rstrip("\n") == financial_health.render_section(expected).rstrip("\n"))
            checks = []
            for key, metric in financial_health.METRICS:
                record = expected["metrics"][key]["current"] if expected else {}
                source_rows = [fact for fact in (record.get("inputs") or {}).values() if fact]
                source = "; ".join(source_label(fact) for fact in source_rows)
                claim = "N/A (" + str(record.get("reason")) + ")" if record.get("value") is None else str(record["value"])
                checks.append(self.add(claim, "correct" if valid else "unsupported",
                    "Recomputed from exact-period SEC Company Facts with formula and source provenance."
                    if valid else "Financial health section or source inputs differ from the saved SEC evidence.",
                    source=source, definition=financial_health.FORMULAS[key],
                    period=str(record.get("period")), financial_health=True))
            return visible, checks
        if kind == "xbrl_fact":
            canonical = find_fact(row, saved)
            displayed = next((XBRL.match(line) for line in visible.splitlines() if XBRL.match(line)), None)
            if not canonical:
                fallback = saved.get(payload.get("id"), {})
                if fallback.get("tag") and fallback.get("label") == row.get("label") and fallback.get("ticker") == row.get("ticker"):
                    check = self.add(row.get("val"), "unsupported", "Citation identity failed; corrected from the named saved fact.",
                                     fallback["val"], source_label(fallback))
                else:
                    check = self.add(row.get("val"), "unsupported", "No exact saved fact for this tag, period, unit, accession and ticker.")
            else:
                valid = (displayed is not None and decimal(displayed[2]) == decimal(canonical["val"])
                         and decimal(row["val"]) == decimal(canonical["val"])
                         and displayed[3] == canonical["unit"] and displayed[5].strip() == canonical["tag"]
                         and displayed[6] == canonical.get("start", "instant") and displayed[7] == canonical["end"]
                         and canonical["accn"] in displayed[4])
                check = self.add(displayed[2] if displayed else row.get("val"), "correct" if valid else "wrong",
                                 "Exact XBRL fact comparison.", canonical["val"], source_label(canonical))
            return self.replacement(check, visible)
        if kind == "text":
            filename = payload["source"].get("file")
            quote = row.get("text", "")
            # Compare the visible quotation as well as its citation, never just metadata.
            displayed = "\n".join(line[2:] for line in visible.splitlines() if line.startswith("> "))
            text = sources["saved_filing_texts"].get(filename, "")
            exists = bool(quote) and normalized(quote) in normalized(text) and normalized(displayed) == normalized(quote)
            quotation = {}
            if self.meaning_metadata:
                lines = text.splitlines()
                selected = row.get('line')
                if selected is not None:
                    if (type(selected) is not int or not 0 < selected <= len(lines)
                            or normalized(lines[selected-1]) != normalized(quote)):
                        exists = False
                        selected = None
                else:
                    matches = [n for n,line in enumerate(lines,1) if line == quote]
                    selected = matches[0] if len(matches) == 1 else None
                if selected is not None:
                    quotation = {'quotation':{'file':filename,'line':selected,
                                 'sha256':hashlib.sha256(lines[selected-1].encode('utf-8')).hexdigest()}}
            # A changed numeric literal can invalidate a quotation while leaving
            # one identifiable source line. Give that real line to the semantic
            # check so it can correct the claim rather than merely reject it.
            skeleton = normalized(NUMBER.sub("", displayed or quote))
            candidates = list(dict.fromkeys(line for line in text.splitlines()
                              if skeleton and normalized(NUMBER.sub("", line)) == skeleton))
            candidate = candidates[0] if not exists and len(candidates) == 1 else None
            if self.precise_targets and (NUMBER.search(displayed or quote)
                    or context_spans(displayed or quote, quote if exists else candidate or '')):
                checks = self.target_checks(displayed or quote, quote if exists else candidate or '', exists,
                    file=filename, quote=displayed or quote,
                    source=f'{filename}: {quote}',
                    period='Period and definition asserted in this source-bound statement',
                    definition='Verify the specified target in its complete statement and cited source context.',
                    binding=quotation)
                if candidate:
                    for check in checks:check['candidate_quote'] = candidate
                return visible, checks
            checks = []
            for match in NUMBER.finditer(displayed or quote):
                check = self.add(match.group(), "correct" if exists else "unsupported",
                                       "Quoted line occurs in the saved filing; semantic check pending." if exists else
                                       "Quoted line does not occur in the specified saved filing.",
                                       source=f"{filename}: {quote}", file=filename, quote=displayed or quote,
                                       period="as stated in quoted line and saved column headers",
                                       filing_report_date=payload["source"].get("period"), definition="as stated in quoted line",
                                       semantic=True)
                if candidate:
                    check["candidate_quote"] = candidate
                checks.append(check)
            return visible, checks
        if kind == "user_input":
            canonical = saved.get("price")
            valid = canonical and decimal(canonical["val"]) == decimal(row["val"])
            if canonical and row.get("price_source") in ("LSEG Workspace Historical Pricing", "CLOSES_FILE"):
                valid = valid and all(row.get(key) == canonical.get(source_key)
                                      for key, source_key in (("price_source", "source"),
                                                              ("unit", "unit"),
                                                              ("instrument", "instrument"),
                                                              ("date", "date"),
                                                              ("observed_at", "observed_at"),
                                                              ("field", "field"),
                                                              ("adjustment", "adjustment"),
                                                              ("market_price_sha256", "market_price_sha256"),
                                                              ("filing_accession", "filing_accession"),
                                                              ("accepted_at", "accepted_at"),
                                                              ("effective_filing_time", "effective_filing_time")))
            elif canonical and canonical.get("market_price_sha256"):
                valid = False
            check = self.add(row.get("val"), "correct" if valid else "unsupported",
                             "Market price and saved source/timing provenance compared with the frozen valuation input.",
                             canonical["val"] if canonical else "", "input_facts.json: " + (canonical.get("source", "price") if canonical else "price"))
            return self.replacement(check, visible)
        if kind == "calculation" and row.get("value") is not None:
            definition = row.get("definition", "")
            refs = row.get("inputs", [])
            quoted_inputs = payload.get("inputs", {})
            reasons = []
            for ref in refs:
                operand = quoted_inputs.get(ref, {})
                canonical = saved.get(ref) if operand.get("kind") == "user_input" else find_fact(operand, saved)
                if not canonical or decimal(operand.get("val", "NaN")) != decimal(canonical["val"]):
                    reasons.append("Quoted operand has no exact saved fact/input: " + ref)
            if not definition:
                reasons.append("Ratio has no definition; alternative filing definitions cannot be distinguished.")
            canonical_expression = canonical_calculation(payload.get("id", ""), refs, saved)
            try:
                value, literals = evaluate(row["arithmetic"])
                remaining = [decimal(quoted_inputs[r]["val"]) for r in refs]
                for literal in literals:
                    if remaining and literal == remaining[0]:
                        remaining.pop(0)
                    elif literal not in (Decimal(1), Decimal(2)):
                        reasons.append("Arithmetic operand does not equal a quoted input.")
                if remaining:
                    reasons.append("Not all quoted inputs occur in arithmetic.")
                # Floating-point result display may differ only in its final binary digits.
                equal = abs(value - decimal(row["value"])) <= max(abs(value), Decimal(1)) * Decimal("1e-14")
                visible_match = re.search(r":\s*(.+?) = ([-\d.,eE+]+) (\S+)\. Definition: (.*)", visible)
                equal = (equal and visible_match is not None and decimal(visible_match[2]) == decimal(row["value"])
                         and normalized(visible_match[1]) == normalized(row["arithmetic"])
                         and normalized(visible_match[4]) == normalized(definition))
                if canonical_expression:
                    canonical_value, _ = evaluate(canonical_expression)
                    equal = equal and abs(canonical_value - value) <= max(abs(canonical_value), Decimal(1)) * Decimal("1e-14")
            except (ValueError, KeyError, SyntaxError, ArithmeticError):
                value, equal = None, False
                reasons.append("Arithmetic cannot be recomputed from quoted, sourced inputs.")
            # Recover a wrong displayed ratio only when every quoted source is proven.
            source = "; ".join(source_label(saved[r]) if saved.get(r, {}).get("tag") else saved[r].get("source", "price input")
                               for r in refs if r in saved)
            if value is not None:
                source += "; arithmetic: " + row["arithmetic"] + " = " + str(value)
                source += "; quoted inputs: " + ", ".join(f"{ref}={quoted_inputs[ref]['val']}" for ref in refs if ref in quoted_inputs)
            check = self.add(row["value"], "unsupported" if reasons else "correct" if equal else "wrong",
                             "; ".join(reasons) or "Recomputed ratio from quoted inputs; definition: " + definition,
                             value if not reasons else "", source)
            if canonical_expression and definition:
                try:
                    correct_value, _ = evaluate(canonical_expression)
                    check["correction"] = str(correct_value)
                    check["source"] = source + "; arithmetic: " + canonical_expression + "; definition: " + definition
                except ArithmeticError:
                    pass
            return self.replacement(check, visible)
        return visible, []

    @staticmethod
    def replacement(check, visible):
        if check["mark"] == "correct":
            return visible, [check]
        value = check["correction"] or "N/A (not established by the saved filings)"
        return f"Corrected number: {value}. Source: {check['source'] or 'No supporting filing line or XBRL fact found.'}\n", [check]

    def run(self, sources, output, *, instructions=None):
        print("Verifier: code checks", flush=True)
        output = Path(output)
        self.checks = []
        if instructions is None:
            instructions = (Path(__file__).resolve().parent / 'roles/verifier.txt').read_text(encoding='utf-8')
        # Historical replay uses its saved persona and exact legacy requests.
        self.precise_targets = TARGET_CONTRACT in instructions
        self.meaning_metadata = 'Semantic target meaning v3' in instructions
        from qualitative_review import QualitativeReviewError, REVIEW_UNRESOLVED_MARKER
        original = sources['compiled_report']
        if (REVIEW_UNRESOLVED_MARKER in original or 'Submitted recommendation (NOT APPROVED):' in original
                or re.search(r'^Qualitative review: (?:UNAPPROVED|INCOMPLETE)$', original, re.M)):
            raise QualitativeReviewError('Unapproved or incomplete qualitative draft cannot be published by the Verifier.')
        write_json(output / "verifier_input.json", sources)
        report = THESIS.sub("[Investment Advisor thesis skipped by Verifier]", original)
        # Old Lab 03 reports have an explicit 'Thesis:' paragraph rather than markers.
        if not THESIS.search(original):
            report = LEGACY_THESIS.sub("[Investment Advisor thesis skipped by Verifier]\n\n", report, count=1)
        replacements, covered, semantic_blocks, quoted_blocks, sourced_blocks = [], [], [], [], []
        for match in RECORD.finditer(report):
            payload={}
            try:
                payload = json.loads(match[1])
                if payload['record']['kind']=='sourced_claim':
                    group=check_claim(self,payload,match[2],sources,normalized)
                    rendered,checks=match[2],group['checks']
                    sourced_blocks.append((match.start(),match.end(),group))
                else:
                    rendered, checks = self.check_record(payload, match[2], sources)
            except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
                check = self.add("malformed numeric citation", "unsupported", f"Invalid report citation: {type(exc).__name__}")
                rendered, checks = self.replacement(check, match[2])
            replacements.append((match.start(), match.end(), rendered))
            covered.append((match.start(), match.end()))
            if any(c.get("semantic") for c in checks) and payload.get('record',{}).get('kind')!='sourced_claim':
                semantic_blocks.append((match.start(), match.end(), match[2], checks))
        # Legacy report citations are supported without reading any role work.
        # Source-record and legacy citations can coexist; neither format suppresses
        # verification of the other format elsewhere in the same report.
        self.legacy_checks(report, sources, replacements, covered, semantic_blocks)
        # Ordinary Markdown paragraphs can wrap across lines, including inside
        # desk-prose markers. Recognize quoted calculations before the unsupported
        # literal fallback, while retaining all other source/number checks.
        for paragraph in re.finditer(r"(?m)^(?!<!--|#)[^\n]+(?:\n(?![ \t]*$|<!--|#)[^\n]+)*", report):
            a, b = paragraph.span()
            if any(lo < b and a < hi for lo, hi in covered):
                continue
            if paragraph.group().startswith(("Filings read:", "Run time:", "[Investment Advisor thesis")):
                continue
            quoted = self.check_quoted_calculation(paragraph.group(), sources)
            if quoted is not None:
                calculation, result_checks, input_checks = quoted
                extras = self.unclaimed_calculation_numbers(paragraph.group(), calculation)
                quoted_blocks.append((a, b, paragraph.group(), calculation, result_checks, input_checks, extras))
                covered.append((a, b))
            else:
                insight = parse_insight(paragraph.group())
                if insight:
                    filename, number = insight['file'], int(insight['line'])
                    source_lines = sources['saved_filing_texts'].get(filename, '').splitlines()
                    actual = source_lines[number - 1] if 0 < number <= len(source_lines) else ''
                    extractive = bool(actual) and normalized(insight['claim']) in normalized(actual)
                    if extractive and not self.precise_targets:
                        # Preserve existing checks/request bytes for historical
                        # verbatim Insights and their saved-answer replay.
                        payload = {'record': {'kind': 'text', 'text': insight['claim']},
                                   'source': {'file': filename}}
                        _, checks = self.check_record(payload, '> ' + insight['claim'] + '\n', sources)
                        for check in checks:
                            check['insight'] = True
                            check['quoted_input'] = paragraph.group()
                            check['definition'] = 'Measure stated in this Insight claim: ' + insight['claim']
                            check['source'] = f"{filename}, line {number}: {actual}"
                    else:
                        checks = self.check_insight_paraphrase(insight, paragraph.group(), actual, sources)
                    covered.append((a, b))
                    semantic_blocks.append((a, b, paragraph.group(), checks))
        # Any remaining model-authored financial numeric literal has no source.
        # Dates, metadata and source URLs are removed only in known metadata lines.
        prose_contexts = prose_evidence_contexts(report, sources)
        for line_match in re.finditer(r"(?m)^.+$", report):
            a, b = line_match.span()
            if any(lo <= a < hi for lo, hi in covered):
                continue
            line = line_match.group()
            if line.startswith(("Filings read:", "Run time:", "<!--", "[Investment Advisor thesis")):
                continue
            if re.fullmatch(r'#{1,6}\s+[^\d$%]+\d+\s*:\s*[^\d$%]+',line):
                continue  # A heading index is document structure, not a financial claim.
            context = next((records for lo, hi, records in prose_contexts if lo <= a < hi), None)
            metadata = r"https?://\S+|\b(?:10-[KQ]|8-K)\b|\b\d{10}-\d{2}-\d{6}\b"
            # Old report bytes have no per-claim binding. Retain their exact
            # historical fallback/replacement behavior for saved-file replay.
            clean = re.sub(metadata, '' if context is None else lambda m: ' ' * len(m.group()), line)
            if context is not None:
                clean = mask_source_context_numbers(clean, context)
            matches = list(NUMBER.finditer(clean))
            if matches:
                for m in matches:
                    self.add(m.group(), "unsupported", "Number has no explicit filing/XBRL/calculator source.")
                revised = NUMBER.sub('N/A [unsupported: no cited filing source]', clean)
                if context is not None:
                    revised = line
                    for m in reversed(matches):
                        revised = revised[:m.start()] + 'N/A [unsupported: no cited filing source]' + revised[m.end():]
                replacements.append((a, b, revised))
            residue = NUMBER.sub('', clean)
            if context is not None and re.search(r'\d', residue):
                self.add('Unbound numeric identifier', 'unsupported',
                         'Numeric identifier is not documented by this prose claim\'s cited saved source lines.')
                replacements = [(lo, hi, value) for lo, hi, value in replacements if (lo, hi) != (a, b)]
                replacements.append((a, b, 'N/A [unsupported: unbound numeric identifier]'))
        write_json(output / "verifier_code_checks.json", self.checks)
        # Only the three allowed inputs enter the semantic model call. Include code
        # results in task (derived from those same inputs), never other role work.
        semantic = [c for c in self.checks if c.get("semantic")]
        # The same cited line may appear in several report parts. One semantic
        # finding can apply to identical occurrences without extra model calls.
        aliases, unique = {}, {}
        for check in semantic:
            binding_identity = copy.deepcopy(check.get('source_binding'))
            if (binding_identity or {}).get('target'):
                binding_identity['target'].pop('key', None)
            identity = tuple(check.get(k) for k in ("file", "quote", "original", "period", "definition")) + (
                json.dumps(binding_identity,sort_keys=True),
                json.dumps(check.get('calculation_context'),sort_keys=True))
            unique.setdefault(identity, check)
            aliases[check["id"]] = unique[identity]["id"]
        model_checks = [{k: c[k] for k in ("id", "original", "mark", "reason", "file", "quote", "candidate_quote", "period", "definition", "semantic", "quoted_input", "source_binding", "calculation_context")
                         if k in c} for c in unique.values()]
        expected_ids = [c["id"] for c in model_checks]
        targets = semantic_targets(model_checks)
        returned = {}
        batch_index = None
        try:
            if instructions is None:
                instructions = (Path(__file__).resolve().parent / "roles/verifier.txt").read_text(encoding="utf-8")
            batches = plan_batches(model_checks, sources, semantic_request_report(original),
                                   instructions, lambda ids: semantic_response_schema(ids, targets), normalized, SemanticResponseError)
            write_json(output / "verifier_semantic_batches.json", {
                "expected_ids": expected_ids, "aliases": aliases,
                "batches": [{"batch": index, "expected_ids": batch["ids"], "input_characters": batch["input_characters"]}
                            for index, batch in enumerate(batches, 1)]})
            prepare = getattr(self.client, "prepare_verifier_batches", None)
            if callable(prepare):
                prepare([batch["ids"] for batch in batches])
            for batch_index, batch in enumerate(batches, 1):
                print(f"Verifier: semantic batch {batch_index}/{len(batches)} ({len(batch['ids'])} checks)", flush=True)
                stem = output / f"verifier_semantic_batch_{batch_index:03d}"
                write_json(Path(str(stem) + "_input.json"), {
                    "task": batch["task"], "context": batch["context"], "expected_output": batch["schema"]})
                answer = self.client.call("Verifier", batch["task"], batch["context"], batch["schema"])
                validated = validate_semantic_response(answer, batch["ids"],
                    {key: targets[key] for key in batch['ids'] if key in targets})
                if returned.keys() & validated.keys():
                    raise SemanticResponseError("Duplicate semantic result across batches.")
                returned.update(validated)
                write_json(Path(str(stem) + "_output.json"), answer)
            validate_semantic_response({"checks": returned}, expected_ids, targets)
            if any(key not in returned for key in aliases.values()):
                raise SemanticResponseError("Required number occurrence has no semantic result.")
            write_json(output / "verifier_semantic_results.json", {"checks": returned, "aliases": aliases, "complete": True})
        except SemanticResponseError as exc:
            write_json(output / "verifier_semantic_error.json", {"error": str(exc), "batch": batch_index,
                       "expected_ids": expected_ids, "completed_ids": list(returned)})
            raise
        for check in semantic:
            result = returned[aliases[check["id"]]]
            check["semantic_reason"] = result["reason"]
            if not result["supported"]:
                if check.get('sourced_claim_result'):
                    check['mark']='unsupported'
                    check['reason']+=' Semantic period/definition binding did not pass.'
                    continue
                code_passed = check["mark"] == "correct"
                if code_passed:
                    check["mark"] = "unsupported"
                check["correction"] = ""
                proposed = result["correction"]
                if proposed and proposed["period"] and proposed["definition"]:
                    text = sources["saved_filing_texts"].get(proposed["file"], "")
                    try:
                        number_occurs = any(decimal(m.group()) == decimal(proposed["value"]) for m in NUMBER.finditer(proposed["line"]))
                    except (ValueError, ArithmeticError):
                        number_occurs = False
                    if proposed["line"] and normalized(proposed["line"]) in normalized(text) and number_occurs:
                        check["correction"] = proposed["value"]
                        check["source"] = f"{proposed['file']}: {proposed['line']} (period: {proposed['period']}; definition: {proposed['definition']})"
                        if code_passed:
                            check["mark"] = "wrong"
            # A semantic pass can never override a failed deterministic source check.
        for a, b, visible, checks in semantic_blocks:
            failed = [c for c in checks if c["mark"] != "correct"]
            if failed:
                corrected = ["Verified correction to cited statement:"]
                for c in checks:
                    if c["mark"] == "correct":
                        continue
                    corrected.append(f"{c['original']} -> {c['correction'] or 'N/A (not established by the saved filings)'}. Source: {c['source']}")
                replacements = [(lo, hi, val) for lo, hi, val in replacements if (lo, hi) != (a, b)]
                replacements.append((a, b, "\n".join(corrected) + "\n"))
        for a, b, line, calculation, result_checks, input_checks, extras in quoted_blocks:
            if any(check["mark"] != "correct" for check in input_checks):
                for check in result_checks:
                    check["mark"] = "unsupported"
                    check["reason"] += " Input period/definition/source review did not pass."
                    check["source"] += "; calculation is conditional on unsupported quoted inputs"
            revised = line
            edits = [(lo, hi, "N/A [unsupported: no cited filing source]") for lo, hi, _ in extras]
            for result, check in zip(calculation.results, result_checks):
                if check["mark"] != "correct":
                    value = correction_text(calculation, exact="/" in result.text)
                    suffix = "%" if result.percent else " multiple"
                    replacement = value[:-len(suffix)] if value.endswith(suffix) else value
                    edits.append((result.start, result.end, replacement))
            for lo, hi, replacement in sorted(edits, reverse=True):
                revised = revised[:lo] + replacement + revised[hi:]
            failed = [check for check in result_checks if check["mark"] != "correct"]
            if failed:
                revised += "\n\nVerification arithmetic: " + failed[0]["source"]
                if any(check["mark"] != "correct" for check in input_checks):
                    revised = "**Unsupported quoted-input calculation (conditional arithmetic only):** " + revised
                replacements.append((a, b, revised))
            elif extras:
                replacements.append((a, b, revised))
        for a,b,group in sourced_blocks:
            rendered=finish_claim(group)
            replacements=[(lo,hi,value) for lo,hi,value in replacements if (lo,hi)!=(a,b)]
            replacements.append((a,b,rendered))
        verified = report
        for a, b, replacement in sorted(replacements, reverse=True):
            verified = verified[:a] + replacement + verified[b:]
        # Restore the thesis verbatim: it was never checked or sent to the model.
        thesis = THESIS.search(original)
        old_thesis = LEGACY_THESIS.search(original) if not thesis else None
        skipped = thesis.group() if thesis else old_thesis.group() if old_thesis else "[No Advisor thesis supplied]"
        verified = verified.replace("[Investment Advisor thesis skipped by Verifier]", skipped, 1)
        verified = verified.replace('\nNumerical/source verification: pending independent Verifier.\n',
                                    '\nNumerical/source verification: complete; consult per-finding marks below.\n', 1)
        first, _, rest = verified.partition("\n")
        def cell(value):
            return str(value).replace("|", "\\|").replace("\n", " ")
        table = ["| Number | Mark | Correction | Filing line / XBRL tag |", "|---|---|---|---|"]
        for c in self.checks:
            table.append("| " + " | ".join(cell(x) for x in (c["original"], c["mark"],
                         c["correction"] if c["mark"] != "correct" else "", c["source"] or "No supporting source")) + " |")
        if not self.checks:
            table.append("| No sourced numbers found | unsupported | N/A | No supported numeric report claims |")
        path = output / "verified_report.md"
        path.write_text(first + "\n" + "\n".join(table) + "\n\n" + rest, encoding="utf-8")
        write_json(output / "verification_marks.json", self.checks)
        write_json(output / "verifier_output.json", {"verified_report": path.name, "marks": self.checks})
        return path

    def legacy_checks(self, report, sources, replacements, covered, semantic_blocks):
        """Read the original Lab 03 Markdown citation format, without role artifacts."""
        for match in re.finditer(r"(?m)^.+$", report):
            if any(lo<=match.start()<hi for lo,hi in covered):
                continue
            x = XBRL.match(match.group())
            if x:
                form_accn = x[4].split()
                label = x[1].split(" ", 1)
                row = {"kind": "xbrl_fact", "ticker": label[0], "label": label[-1], "val": x[2], "unit": x[3],
                       "form": form_accn[0], "accn": form_accn[-1], "tag": x[5].strip(), "end": x[7], "filing_url": x[8]}
                if x[6] != "instant": row["start"] = x[6]
                rendered, _ = self.check_record({"record": row}, match.group(), sources)
                replacements.append((*match.span(), rendered))
                covered.append(match.span())
        pattern = r"(?m)^> (.+)\n\s*\n\[([^,\n]+), line (\d+); [^;]+; filing report date ([^\]]+)\]\([^\n]+\)"
        for match in re.finditer(pattern, report):
            if any(lo<match.end() and match.start()<hi for lo,hi in covered):
                continue
            payload = {"record": {"kind": "text", "text": match[1]}, "source": {"file": match[2], "period": match[4]}}
            visible, checks = self.check_record(payload, match.group(), sources)
            covered.append(match.span())
            semantic_blocks.append((*match.span(), visible, checks))
        # Legacy calculator statements still need full source operands, not metrics.json.
        saved = fact_records(sources["saved_facts"])
        inputs = {
            "revenue_growth": ["revenue.current", "revenue.prior"],
            "operating_margin": ["operating_income.current", "revenue.current"],
            "return_on_average_equity": ["net_income.current", "equity.current", "equity.prior"],
            "debt_to_equity": ["long_term_debt.current", "current_debt.current", "equity.current"],
            "free_cash_flow": ["cash_from_operations.current", "capex.current"],
            "pe": ["price", "diluted_eps.current"],
        }
        pattern = r"(?m)^((?:subject|peer\.[\w-]+)\.([a-z_]+)):\s+(.+?) = ([-\d.,eE+]+) (\S+)\. Definition: (.*)$"
        for match in re.finditer(pattern, report):
            if any(lo<=match.start()<hi for lo,hi in covered):
                continue
            prefix = match[1].rsplit(".", 1)[0]
            refs = [r if r == "price" else prefix + "." + r for r in inputs.get(match[2], [])]
            row = {"kind": "calculation", "value": match[4], "arithmetic": match[3], "definition": match[6], "inputs": refs}
            quoted = {r: {**saved[r], "kind": "user_input" if r == "price" else "xbrl_fact"} for r in refs if r in saved}
            value, checks = self.check_record({"id": match[1], "record": row, "inputs": quoted}, match.group(), sources)
            if not refs:
                for check in checks:
                    check.update(mark="unsupported", reason="Unknown ratio formula; source operands not established.")
                value, _ = self.replacement(checks[0], match.group())
            replacements.append((*match.span(), value))
            covered.append(match.span())
