"""Fixed CrewAI Flow over the Lab 03 SEC desk. Run `python agent_team.py --help`."""

import argparse
import copy
import json
import math
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("CREWAI_STORAGE_DIR", str(Path(__file__).resolve().parent / ".crewai"))

import requests
from crewai.flow import Flow, listen, start
from dotenv import dotenv_values
from pydantic import BaseModel

import equity_desk as desk
import research_roles as roles
from closes_reader import select_filing_close, NOT_AVAILABLE
from market_price_provenance import seal
from desk_verifier import (Verifier, load_verifier_sources, load_semantic_response,
                           validate_semantic_response, SemanticResponseError)
from model_budget import MODEL_INPUT_CHAR_LIMIT, request_characters
from research_context import research_evidence_ids
from insight_contract import (opening_paragraph, insight_locations, role_insight_audit,
                              insight_block, role_sections, INSIGHT_OUTPUT_CONTRACT)
from live_run import DIRECTIONS, freeze_view, reference, atomic_bytes

ROOT = Path(__file__).resolve().parent
VERIFIER = "Verifier"


def revision_guidance(role):
    """One bounded correction, using evidence rather than wording templates."""
    if role == roles.RESEARCH:
        return ('Research revision: support each business, growth and segment claim with the selected filing evidence. '
                'Reasonable paraphrases are allowed; preserve source meaning, period and uncertainty. '
                'Do not invent classifications or financial numbers.')
    if role == roles.ADVISOR:
        return ('Advisor revision: reconcile the thesis and recommendation with the revised analysts. '
                'Preserve already valid claims and evidence IDs; correct only rejected claims unless upstream changes require reconciliation. '
                'During either correction or reconciliation, do not introduce model-authored financial numbers into thesis, reason or section prose; '
                'select eligible deterministic evidence IDs for financial calculations instead. '
                'Cite the evidence actually supporting each reason; distinguish unavailable inputs from poor results. '
                'Do not derive Buy/Sell or a forecast from an input gap. Explain the deciding evidence coherently.')
    return ''


def generation_guide(role, parts, supplied, sources, opening):
    """Presentation of existing evidence/contract only; never selects a claim."""
    metrics = {}
    for key, row in sorted(supplied.items()):
        if row.get('kind') == 'calculation':
            metrics[key] = {field: copy.deepcopy(row.get(field)) for field in
                            ('value', 'unit', 'definition', 'reason', 'inputs')}
            metrics[key]['input_periods'] = {
                ref: {field: supplied[ref].get(field) for field in ('start', 'end', 'unit')}
                for ref in row.get('inputs', []) if ref in supplied}
    citations = []
    for key, row in sorted(supplied.items()):
        if row.get('kind') != 'text':
            continue
        source = sources.get(row['source_id'], {})
        if source.get('file') and row.get('line'):
            citations.append({'evidence_id': key, 'file': source['file'], 'line': row['line'],
                              'citation_suffix': f"[{source['file']}, line {row['line']}]"})
    designated = insight_locations(roles.PARTS, roles.OWNERS)[role]
    return {
        'ordinary_prose': 'In sections[].text, thesis and reason, interpret evidence without copying financial amounts, percentages or ratios, even when supported. Select exact evidence IDs; Python renders the values. Source-supported fiscal years and product IDs remain permitted.',
        'deterministic_metrics': metrics,
        'metric_use': 'Values below are existing evidence, not prose to copy. Cite the applicable calculation ID, including an N/A calculation when explaining that calculation; keep its missing-input IDs and definition. No metric is automatically a recommendation.',
        'capex_and_fcf_scope': 'A filing can describe CapEx plans even when an aligned historical PP&E input is unavailable for FCF. Supported CapEx narrative does not supply the missing historical amount, make FCF computable, or establish healthy cash generation. FCF N/A does not mean the issuer disclosed no CapEx information.',
        'opening_release_paragraph': copy.deepcopy(opening),
        'opening_scope': 'Reference for Insight comparison only. Compare with this actual release paragraph, not the report Overview. It grants no new claim/evidence scope.',
        'insight_part': designated if designated in parts else None,
        'insight_location': 'Prefer the structured insight object, with no duplicate Insight in sections, thesis or reason. The existing insight=null plus final standalone sections block is also valid. If the designated part is excluded, do not return a new Insight.',
        'citation_rule': 'Use the saved integer line number: line 780, never line L780. The L belongs only to the evidence ID. Do not copy a placeholder or invent a source. One supported claim; preserve uncertainty and source meaning.',
        'citation_examples_not_approved_claims': citations[:6],
        'citation_lookup': 'All other supplied text IDs remain eligible. The suffix .LN means integer line N; sources/insight_source_files provide the filename. Examples do not approve a claim or override evidence scope.',
        'pre_submit': [
            'Every substantive claim selects its actual supporting supplied evidence IDs; do not strengthen risk or causal claims.',
            'Keep financial values out of ordinary prose, including Advisor thesis/reason; cite rather than restate them.',
            'One sourced Insight in the designated final part only, beyond a release-opening figure; no invented sources or figures.',
            'Advisor: cite thesis/reason separately; use an available deciding calculation only when it actually decides the view. Missing inputs alone do not justify Buy/Sell.',
        ],
    }


class NodeClient:
    """Exactly one HTTP model request per invocation; no implicit agent loop/retry."""

    def __init__(self, key, output):
        self.key, self.output = key, Path(output)
        self.counts = {}
        self.verifier_plan = None

    def prepare_verifier_batches(self, batches):
        if self.verifier_plan is not None or self.counts.get(VERIFIER, 0):
            raise roles.RoleError("Verifier batch plan can only be registered once, before its model calls.")
        plan = tuple(tuple(ids) for ids in batches)
        flat = [key for ids in plan for key in ids]
        if not plan or len(flat) != len(set(flat)):
            raise roles.RoleError("Verifier batch plan must cover each required ID exactly once.")
        self.verifier_plan = plan

    def call(self, role, task, context, schema):
        count = self.counts.get(role, 0) + 1
        if role == VERIFIER and self.verifier_plan is not None:
            if count > len(self.verifier_plan) or tuple(schema["properties"]["checks"]["required"]) != self.verifier_plan[count - 1]:
                raise roles.RoleError("Verifier attempted an unscheduled or out-of-order semantic batch.")
        elif count > 2:
            raise roles.RoleError(f"{role}: maximum of two calls per run reached.")
        self.counts[role] = count
        print(role, flush=True)
        if role == roles.MANAGER and "supplied_evidence" in context:
            context = roles.compact_strategy_context(context)
        envelope = {"task": task, "context": context, "expected_output": schema}
        stem = f"{role.lower().replace(' ', '_')}_{count}"
        roles.write_json(self.output / f"{stem}_input.json", envelope)
        instructions = ((ROOT / "roles/verifier.txt").read_text(encoding="utf-8")
                        if role == VERIFIER else roles.load_instructions(role))
        if role != VERIFIER and 'insight' in schema.get('properties', {}):
            instructions += '\n\n' + INSIGHT_OUTPUT_CONTRACT
        roles.write_json(self.output / f'{stem}_instructions.json', {'instructions': instructions})
        body = {"model": roles.MODEL, "stream": False, "max_tokens": 16384 if role == VERIFIER else 8192,
                "messages": [{"role": "system", "content": instructions},
                             {"role": "user", "content": json.dumps(envelope, ensure_ascii=False)}],
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "node_response", "schema": schema}}}
        if request_characters(instructions, task, context, schema) > MODEL_INPUT_CHAR_LIMIT:
            raise roles.RoleError(f"{role}: source context exceeds the model budget; input saved in {stem}_input.json.")
        try:
            response = requests.post(roles.ENDPOINT, headers={"Authorization": f"Bearer {self.key}"},
                                     json=body, timeout=(15, 300))
            if not response.ok:
                raise roles.RoleError(f"{role}: Purdue API returned HTTP {response.status_code}; no automatic retry.")
            raw = response.json()
            choice = raw["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise roles.RoleError(f"{role}: incomplete response ({choice.get('finish_reason')}).")
            result = (load_semantic_response(choice["message"]["content"]) if role == VERIFIER
                      else json.loads(choice["message"]["content"]))
            if role == VERIFIER:
                validate_semantic_response(result, schema["properties"]["checks"]["required"])
            roles.validate_shape(result, schema)
        except requests.RequestException as exc:
            roles.write_json(self.output / f"{stem}_output.json", {"error": type(exc).__name__})
            raise roles.RoleError(f"{role}: API connection failed ({type(exc).__name__}); no automatic retry.") from None
        except roles.RoleError as exc:
            roles.write_json(self.output / f"{stem}_output.json", {"error": str(exc)})
            raise
        except SemanticResponseError as exc:
            roles.write_json(self.output / f"{stem}_output.json", {"error": str(exc)})
            raise
        except (ValueError, KeyError, IndexError, TypeError):
            roles.write_json(self.output / f"{stem}_output.json", {"error": "Malformed model response"})
            raise roles.RoleError(f"{role}: malformed model response; saved input retained.") from None
        roles.write_json(self.output / f"{stem}_output.json", result)
        return result


class TeamManager(roles.StrategyManager):
    """Reuse Lab 03 evidence boundaries and review contracts, with bounded revisions."""

    def specialist_schema(self, role, supplied, parts):
        schema = roles.analyst_schema(role, supplied)
        if role == roles.ADVISOR and roles.PARTS[4] in parts:
            schema['properties']['direction'] = {'type': 'string', 'enum': list(DIRECTIONS)}
            schema['required'].append('direction')
        schema['properties']['sections'] = roles.object_schema({
            part: schema['properties']['sections']['properties'][part] for part in parts})
        designated = insight_locations(roles.PARTS, roles.OWNERS)[role]
        if designated in parts:
            text_ids = sorted(key for key, row in supplied.items() if row.get('kind') == 'text')
            # A source-bound field is required whenever its part is requested.
            # Without any supplied text, null explicitly records the impossible
            # prerequisite; the unchanged Manager missing-Insight rule fails it.
            schema['properties']['insight'] = (roles.object_schema({
                'part': {'type': 'string', 'enum': [designated]},
                'text': {'type': 'string', 'description': 'Complete role-written final line: Insight: one supported claim [filing.txt, line N].'},
                'evidence_ids': {'type': 'array', 'items': {'type': 'string', 'enum': text_ids},
                                 'minItems': 1, 'maxItems': 1}}) if text_ids else {'enum': [None]})
            if text_ids:
                schema['properties']['insight']['type'] = ['object', 'null']
            schema['required'].append('insight')
        return schema

    def review_schema(self):
        schema = copy.deepcopy(roles.REVIEW_SCHEMA)
        for part in insight_locations(roles.PARTS, roles.OWNERS).values():
            check = schema['properties']['checks']['properties'][part]
            for field in ('insight_present', 'insight_not_headline_restatement'):
                check['properties'][field] = {'type': 'boolean'}
                check['required'].append(field)
        return schema

    def review_context(self):
        release = self.output / 'earnings_release.txt'
        opening = opening_paragraph(release.read_text(encoding='utf-8') if release.exists() else '')
        audits = {}
        locations = insight_locations(roles.PARTS, roles.OWNERS)
        for owner, part in locations.items():
            result = self.results[owner]
            issues, audit = role_insight_audit(role_sections(result), self.supplied[owner], opening, part,
                                               extra_text=[result.get(field, '') for field in ('thesis', 'reason')])
            for affected, findings in issues.items():
                self.errors[affected].extend(f for f in findings if f not in self.errors[affected])
            audits[part] = audit
        return {'insight_requirements': {'opening_paragraph': opening, 'parts': audits, 'locations': locations,
                'rule': 'Each role must have exactly one standalone final sourced Insight, in its designated last owned part. '
                        'A dedicated outputs[role].insight object is appended as the final block of insight.part by Python; '
                        'it does not also belong in sections. Review that logical final placement, not raw JSON field order. '
                        'The other parts must remain, without Insights. Fail the relevant parts for missing, duplicate, '
                        'misplaced, embedded/non-final, unsupported Insights, or a claim that only '
                        'restates an opening-paragraph figure, including paraphrases and equivalent unit displays. '
                        'Check measure, period and claim meaning; a coincident number for a different measure is not a restatement. '
                        'Explicitly return insight_present and insight_not_headline_restatement for each designated part only. '
                        'Also fail multiple claims or a claim not supported by its specified filing line.'}}

    def review(self):
        review = super().review()
        for part in insight_locations(roles.PARTS, roles.OWNERS).values():
            check = review['checks'][part]
            for field, issue in (('insight_present', 'Report part is missing its required Insight: line.'),
                                 ('insight_not_headline_restatement', 'Insight only repeats an opening earnings-release figure.')):
                if not check[field]:
                    check['passed'] = False
                    check['issues'].append(issue)
        from qualitative_review import record_dispositions
        return record_dispositions(review)

    def advisor_context(self):
        """Return cited analyst outputs plus the full deterministic evidence set."""
        context = copy.deepcopy(self.analyst_context())
        supplied = {key: copy.deepcopy(row) for result in context.values()
                    if isinstance(result, dict) and isinstance(result.get('cited_evidence'), dict)
                    for key, row in result['cited_evidence'].items()}
        deterministic_ids = {key for key, row in self.catalog.records.items()
                             if row.get('kind') in {'calculation', 'peer_comparison'} or
                             (row.get('kind') in {'limitation', 'missing_input'} and
                              roles.ADVISOR in row.get('required_for', []))}
        deterministic = self.catalog.select(deterministic_ids)
        for key, row in deterministic.items():
            if row.get('kind') == 'calculation' and roles.numeric_record_errors(key, deterministic):
                raise roles.RoleError('Deterministic Advisor calculation evidence failed validation.')
        supplied.update(copy.deepcopy(deterministic))
        context['_deterministic_evidence'] = roles.compact_evidence_records(deterministic)
        context['_deterministic_sources'] = self.catalog.source_records(deterministic)
        context['_evidence_scaffold'] = roles.evidence_scaffold(supplied, roles.ADVISOR, self.catalog.records)
        return context, supplied

    def specialist(self, role, feedback=None):
        if role == roles.ADVISOR:
            context, supplied = self.advisor_context()
        else:
            keys = (research_evidence_ids(self.catalog, self.research, self.sources, roles.RoleError)
                    if role == roles.RESEARCH else roles.financial_evidence_ids(self.catalog))
            supplied = self.catalog.select(keys)
            context = {"company": self.run["company"], "evidence": supplied,
                       "sources": self.catalog.source_records(supplied)}
            if role == roles.RESEARCH:
                context['step6_quarter'] = {
                    key: [ref for ref in self.catalog.records[key]['references'] if ref in supplied]
                    for key in self.catalog.quarter_ids}
                context['step7_peers'] = copy.deepcopy(self.financial['step7_peers'])
                for peer in context['step7_peers'].values():
                    for field in ('fact_ids', 'metric_ids'):
                        if field in peer:
                            peer[field] = [key for key in peer[field] if key in supplied]
            if role == roles.FINANCIAL:
                context.update({key: copy.deepcopy(self.financial[key]) for key in
                                ("step4_facts", "step5_metrics", "step7_peers")})
                context["step6_quarter"] = list(self.catalog.quarter_ids)
            context = (roles.compact_research_context(context) if role == roles.RESEARCH
                       else roles.compact_financial_context(context))
            context['evidence_scaffold'] = roles.evidence_scaffold(supplied, role, self.catalog.records)
            context['insight_source_files'] = {
                key.rsplit('.L', 1)[0]: self.catalog.sources[row['source_id']]['file']
                for key, row in supplied.items() if row.get('kind') == 'text'}
        self.supplied[role] = copy.deepcopy(supplied)
        parts = [p for p in roles.PARTS if roles.OWNERS[p] == role and (feedback is None or p in feedback)]
        schema = self.specialist_schema(role, supplied, parts)
        release = self.output / 'earnings_release.txt'
        opening = opening_paragraph(release.read_text(encoding='utf-8') if release.is_file() else '')
        context['generation_guide'] = generation_guide(role, parts, supplied, self.catalog.sources, opening)
        # A retry contains only failed parts. Preserve all other part text and fields.
        if feedback is not None and role == roles.ADVISOR and roles.PARTS[4] not in parts:
            for field in ("thesis", "thesis_evidence_ids", "recommendation", "reason", "reason_evidence_ids", "deciding_evidence_id"):
                del schema["properties"][field]
                schema["required"].remove(field)
        task = "Write only these assigned report parts: " + "; ".join(parts) + ". Use only the assigned context."
        if role == roles.ADVISOR and roles.PARTS[4] in parts:
            task += (' State direction explicitly as up, down, flat, or not computed: your expectation for '
                     'the sign of first post-filing official close / last pre-filing official close - one. '
                     'Use not computed when no supported directional view is established. '
                     'Do not infer a reaction forecast mechanically from Buy/Hold/Sell. Do not compute its return.')
        insight_part = insight_locations(roles.PARTS, roles.OWNERS)[role]
        task += (f' The sole Insight belongs in {insight_part}, only when that part is assigned. '
                 'Use generation_guide for the numeric-prose boundary, actual release opening and citation metadata. '
                 'Follow the structured Insight contract in your instructions; paraphrases are allowed, approval is not automatic.')
        if feedback:
            context["revision"] = {p: {"previous": self.results[role]["sections"][p], "issues": feedback[p]} for p in parts}
            if insight_part in parts:
                context['revision'][insight_part]['previous_insight'] = copy.deepcopy(self.results[role].get('insight'))
            if role == roles.ADVISOR and roles.PARTS[4] in parts:
                context['revision'][roles.PARTS[4]]['previous_decision'] = {
                    key: copy.deepcopy(self.results[role][key])
                    for key in ('thesis', 'thesis_evidence_ids', 'recommendation', 'reason',
                                'reason_evidence_ids', 'deciding_evidence_id', 'direction')
                    if key in self.results[role]}
            context['revision_edit_rules'] = {
                'assigned_parts': parts,
                'preserve': 'Keep unaffected claims, evidence IDs and field values within assigned parts unchanged unless a supplied finding or dependent Advisor reconciliation requires correction. Return complete assigned parts, not a patch.',
                'numeric_prose': 'For numeric-prose findings, remove the authored amount/rate from the affected prose, keep a supported interpretation and cite its actual fact/calculation ID. Do not replace it with another numeric paraphrase.',
                'insight': 'For citation/placement findings, preserve the supported claim and evidence ID; correct only the cited filename/integer line or location. Reconsider meaning only if the feedback rejects meaning/support or headline repetition.',
                'unknown': 'Do not guess an unavailable source or correction. Preserve the limitation and explicitly report unresolved support.',
            }
            task += " Revise only these failed parts once. Do not return or change any other part. Follow revision_edit_rules and preserve unaffected content within assigned parts."
            extra_guidance = revision_guidance(role)
            if extra_guidance:
                task += " " + extra_guidance
        result = self.client.call(role, task, context, schema)
        if role == roles.FINANCIAL:
            # Calculator work is Python, never a hidden second model call.
            for request in result["calculator_requests"]:
                key = "extra." + request["id"]
                if not re.fullmatch(r"[a-z][a-z_]{0,63}", request["id"]) or key in self.catalog.records:
                    raise roles.RoleError("Financial Analyst requested an invalid or duplicate calculation ID.")
                calculation = roles.calculate_request(request, self.facts)
                self.metrics[key] = calculation
                self.catalog.add_calculation(key, calculation)
                for block in result["sections"][roles.PARTS[2]]:
                    if not block['text'].startswith('Insight:'):
                        block["evidence_ids"].append(key)
            supplied = self.catalog.select(roles.financial_evidence_ids(self.catalog))
            self.supplied[role] = supplied
            roles.write_json(self.output / "additional_calculations.json", self.metrics)
        if feedback is not None:
            merged = copy.deepcopy(self.results[role])
            merged["sections"].update(result.pop("sections"))
            merged.update(result)
            result = merged
        self.results[role] = self.enrich(role, result)
        self.errors.update(roles.validate_content(role, result, supplied))

    def finish(self):
        if (self.output/'view.json').exists():
            raise FileExistsError('Historical view already finalized; use verify-only without rewriting it.')
        # The model checks content, but Python chooses owners and bounds retries.
        initial = self.review()
        roles.write_json(self.output / "review_initial.json", initial)
        from qualitative_review import review_status, require_review, QualitativeReviewError, REVIEW_UNRESOLVED_MARKER
        initial_status = review_status(initial)
        # Incomplete review output cannot safely direct a revision. Preserve
        # it for diagnosis and let the final gate reject it below.
        failures = {}
        if all(value not in ("incomplete", "missing") for value in initial_status.values()):
            checks = initial.get("checks", {})
            failures = {part: (checks[part]["issues"] or ["Mandatory review check did not pass."])
                        for part, value in initial_status.items() if value != "passed"}
        for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
            feedback = {p: failures[p] for p in roles.PARTS if p in failures and roles.OWNERS[p] == role}
            if role == roles.ADVISOR and any(
                    roles.OWNERS[p] in (roles.RESEARCH, roles.FINANCIAL) for p in failures):
                # Both Advisor parts depend on the supported analyst outputs.
                # Reconcile them in the same single revision, after upstream
                # corrections, rather than retaining a stale passing thesis.
                feedback = copy.deepcopy(feedback)
                for part in roles.PARTS:
                    if roles.OWNERS[part] == roles.ADVISOR:
                        feedback.setdefault(part, []).append(
                            'Reconcile this part with the revised supported analyst outputs and supplied deterministic evidence.')
            if feedback:
                self.specialist(role, feedback)
        final = self.review() if failures else initial
        freeze_view(self.output, self.results[roles.ADVISOR])
        roles.write_json(self.output / "review_final.json", final)
        roles.write_json(self.output / "role_outputs.json", self.results)
        roles.write_json(self.output / "evidence_catalog.json", self.catalog.snapshot())
        roles.write_json(self.output / "role_evidence_scopes.json", {r: sorted(s) for r, s in self.supplied.items()})
        report = self.compile_report(final)
        try:
            require_review(final)
        except QualitativeReviewError as exc:
            from qualitative_review import ReviewRequired
            raise ReviewRequired(str(exc)) from exc
        return report

    def compile_report(self, review):
        """Compile in code after checks/revisions; records travel inside the report."""
        from qualitative_review import review_approved, review_status, review_disposition, section_disposition, REVIEW_UNRESOLVED_MARKER
        approved = review_approved(review)
        review_checks = review.get("checks", {}) if isinstance(review, dict) else {}
        review_states = review_status(review)
        manifest = sorted(f"{s['file']} ({s['form']} {s['accession']})" for s in self.sources.values())
        lines = ["Filings read: " + "; ".join(manifest), "", f"# {self.run['company']['ticker']} Equity Research", ""]
        lines.extend(['Qualitative review: ' + review_disposition(review),
                      'Numerical/source verification: pending independent Verifier.', ''])

        def prose(text, refs=()):
            # Escape model-authored control markers; models cannot hide numbers from verification.
            if refs:
                lines.append('<!-- desk-prose-evidence ' + json.dumps(list(refs), ensure_ascii=True) + ' -->')
            lines.extend(["<!-- desk-prose -->", text.replace("<!--", "&lt;!--"), "<!-- /desk-prose -->", ""])

        def evidence(key, role, seen):
            if key not in self.supplied[role]:
                prose(f"Unsupported evidence reference: {key}")
                return
            for ref, row in self.catalog.select([key]).items():
                if ref in seen:
                    continue
                seen.add(ref)
                record = {"id": ref, "record": row, "source": self.catalog.sources[row["source_id"]],
                          "inputs": {r: self.catalog.records[r] for r in row.get("references", [])}}
                # Render one record here; its dependencies get their own auditable block.
                shallow = copy.deepcopy(row)
                shallow["references"] = []
                original = self.catalog.records[ref]
                self.catalog.records[ref] = shallow
                try:
                    rendered = self.catalog.render(ref)
                finally:
                    self.catalog.records[ref] = original
                lines.extend(["<!-- desk-record " + json.dumps(record, ensure_ascii=True) + " -->",
                              *rendered, "<!-- /desk-record -->", ""])

        for part in roles.PARTS:
            role, seen = roles.OWNERS[part], set()
            result = self.results[role]
            lines.extend(["## " + part, ""])
            check = review_checks.get(part) if isinstance(review_checks, dict) else None
            lines.extend(['Section review: ' + section_disposition(check), ''])
            if isinstance(check, dict):
                for note in check.get('notes', []):
                    prose('Presentation note: ' + note)
            if review_states[part] != "passed":
                lines.extend([REVIEW_UNRESOLVED_MARKER, ""])
                issues = check.get("issues", []) if isinstance(check, dict) else []
                for issue in issues if isinstance(issues, list) else []:
                    text = issue.get("text") if isinstance(issue, dict) else issue
                    if isinstance(text, str):
                        prose("Review finding: " + text)
                if review_states[part] == "incomplete":
                    prose("Review finding: Final qualitative review result is missing or incomplete.")
            if part == roles.PARTS[4]:
                recommendation_label = ("Recommendation: " if approved else
                                        "Submitted recommendation (NOT APPROVED): ")
                prose(recommendation_label + result["recommendation"])
                lines.extend(["<!-- advisor-thesis -->", "Thesis: " + result["thesis"].replace("<!--", "&lt;!--"),
                              "<!-- /advisor-thesis -->", ""])
                prose(result["reason"], result['reason_evidence_ids'])
                for key in result["reason_evidence_ids"] + ([result["deciding_evidence_id"]] if result["deciding_evidence_id"] else []):
                    evidence(key, role, seen)
            # Put limitations before the submitted blocks so a valid final
            # Insight stays final, without moving any submitted Insight.
            for key in result["limitations"]:
                evidence(key, role, seen)
            for block in result["sections"][part]:
                if block['text'].startswith('Insight:'):
                    for key in block['evidence_ids']:
                        evidence(key, role, seen)
                    prose(block['text'])
                else:
                    prose(block["text"], block['evidence_ids'])
                    for key in block["evidence_ids"]:
                        evidence(key, role, seen)
            # This is ordinary rendering of the role's explicit final-block
            # field. Never construct its prefix, claim, source, or citation.
            insight = result.get('insight')
            if isinstance(insight, dict) and insight['part'] == part:
                for key in insight['evidence_ids']:
                    evidence(key, role, seen)
                prose(insight['text'])
        health_path = self.output / 'financial_health.json'
        if health_path.is_file():
            import financial_health
            scorecard = json.loads(health_path.read_text(encoding='utf-8'))
            lines.extend(financial_health.render_report_record(scorecard).splitlines())
            lines.append('')
        path = self.output / "compiled_report.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        (self.output / "report.md").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        return path


class DeskState(BaseModel):
    ticker: str = ""
    peers: list[str] = []
    price: float | None = None
    filed: str | None = None
    run_folder: str = ""
    compiled_report: str = ""
    verified_report: str = ""
    output_root: str | None = None


class DeskFlow(Flow[DeskState]):
    """Only these edges exist. No model output can choose a successor."""

    def __init__(self, settings, *, run_folder=None, sec_client=None, **kwargs):
        super().__init__(**kwargs)
        self.settings = settings
        self.manager = None
        self.run_folder, self.sec_client = run_folder, sec_client

    @start()
    def seven_steps(self):
        print("The seven steps", flush=True)
        events = []
        def record(step, phase, payload):
            events.append((step, phase, payload))
            if phase == "output":
                folder = Path(payload["run_folder"])
                # Company Facts (including the issuer currency) is first saved
                # by deterministic step 4. Resolve the frozen market price at
                # that boundary, before step 5 calculates valuation metrics.
                if step == 4:
                    valuation = filing_valuation(folder, self.state.ticker, self.state.filed)
                    args.price = valuation["price"]
                    self.state.price = args.price
                for n, event_phase, event_payload in events:
                    roles.write_json(folder / f"step_{n}_{event_phase}.json", event_payload)
                events.clear()
        args = SimpleNamespace(ticker=self.state.ticker, peers=self.state.peers, price=None, step=None,
                               output_root=self.state.output_root)
        if self.run_folder is not None:
            args.run_folder, args.sec_client = self.run_folder, self.sec_client
        output = desk.run_seven_steps(args, self.settings, on_step=record)
        self.state.run_folder = str(output)
        roles.write_json(output / "seven_steps_input.json", {"ticker": args.ticker, "peers": args.peers, "price": args.price})
        roles.write_json(output / "seven_steps_output.json", {"run_folder": str(output), "steps": list(range(1, 8))})
        self.manager = TeamManager(output, NodeClient(self.settings["API_KEY"], output))

    @listen(seven_steps)
    def research_analyst(self):
        self.manager.specialist(roles.RESEARCH)

    @listen(research_analyst)
    def financial_analyst(self):
        self.manager.specialist(roles.FINANCIAL)

    @listen(financial_analyst)
    def investment_advisor(self):
        self.manager.specialist(roles.ADVISOR)

    @listen(investment_advisor)
    def strategy_manager(self):
        path = self.manager.finish()
        self.state.compiled_report = str(path)

    @listen(strategy_manager)
    def verifier(self):
        output = Path(self.state.run_folder)
        from qualitative_review import require_saved_review
        require_saved_review(output)
        source = load_verifier_sources(output)
        result = Verifier(self.manager.client).run(source, output)
        from desk_verifier import require_verified_completion
        require_verified_completion(output)
        reference(output, 'verified_report', result)
        self.state.verified_report = str(result)
        return str(result)


def filing_valuation(output, ticker, override=None):
    """Save filing provenance and only the single selected market input."""
    output = Path(output)
    if (output/'view.json').exists():
        raise FileExistsError('Refusing to change filing-time history after the view was finalized.')
    filings_path = output / "filings.json"
    filings = json.loads(filings_path.read_text(encoding="utf-8")) if filings_path.exists() else {}
    filing = filings.get("8-K", {})
    accepted = filing.get("accepted")
    filed = override or accepted
    run_path = output / "run.json"
    run = json.loads(run_path.read_text(encoding="utf-8"))
    subject = json.loads((output / "facts.json").read_text(encoding="utf-8"))
    selected = select_filing_close(ticker, filed, expected_currency=subject.get("currency"))
    selected['accepted_time'] = accepted
    selected['filing_time'] = filed
    selected['accession'] = filing.get('accessionNumber')
    price = float(selected['price']) if selected.get('status') == 'available' else None
    if price is not None and (not math.isfinite(price) or price <= 0):
        raise ValueError('Selected market price is not a finite positive value.')
    selected = seal(selected)
    roles.write_json(output / "market_price.json", selected)
    provenance = {"accepted": accepted, "accepted_source": filing.get("accepted_source"),
                  "accession": filing.get("accessionNumber"), "filed_override": override,
                  "effective_filing_time": filed, "timezone": "America/New_York"}
    value = {"ticker": ticker, "price": price, "status": "available" if price is not None else NOT_AVAILABLE,
             "source": selected.get("source", NOT_AVAILABLE),
             "currency": selected.get("currency", NOT_AVAILABLE),
             "instrument": selected.get("instrument", NOT_AVAILABLE),
             "date": selected.get("date"), "observed_at": selected.get("observed_at"),
             "field": selected.get("field", NOT_AVAILABLE),
             "adjustment": selected.get("adjustment", NOT_AVAILABLE),
             "market_price_sha256": selected['record_sha256'],
             "run_time": run["run_time"], **provenance}
    roles.write_json(output / "filing_time.json", provenance)
    roles.write_json(output / "input_facts.json", value)
    run.update(price=price, price_source=value["source"], price_currency=value['currency'],
               price_observed_at=value['observed_at'], price_instrument=value['instrument'],
               price_date=value['date'], price_field=value['field'], price_adjustment=value['adjustment'],
               market_price_sha256=selected['record_sha256'], filing_time=provenance)
    roles.write_json(run_path, run)
    if price is None:
        print("Filing-time close: not available; valuation continues without a market price.", flush=True)
    return value


def fresh_folder(company, parent=None):
    name = re.sub(r"[^\w.-]+", "_", company).strip("_.")[:100] or "verification"
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H-%M-%S_%f")
    path = (parent or ROOT / "research_data") / f"{name}_{stamp}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def verify_only(saved, key, output_root=None):
    # This path never constructs DeskFlow, TeamManager, or the seven-step tools.
    from qualitative_review import require_saved_review
    require_saved_review(saved)
    source = load_verifier_sources(saved)
    facts = source["saved_facts"].get("facts.json", {})
    company = facts.get("company", {}).get("name") or facts.get("company", {}).get("ticker") or Path(saved).name
    output = fresh_folder(company, Path(output_root) if output_root is not None else None)
    for name, text in source["saved_filing_texts"].items():
        (output / name).write_text(text, encoding="utf-8")
    for name, data in source["saved_facts"].items():
        roles.write_json(output / name, data)
    (output / "compiled_report.md").write_text(source["compiled_report"], encoding="utf-8")
    roles.write_json(output / "verification_origin.json", {"saved_run": str(Path(saved).resolve())})
    result = Verifier(NodeClient(key, output)).run(source, output)
    # Publish the first successful verification artifact for a frozen run so
    # existing completion readers recognize it. Never replace historical files.
    original_report = Path(saved)/'verified_report.md'
    if (Path(saved)/'view.json').is_file() and not original_report.exists():
        atomic_bytes(original_report, result.read_bytes())
    reference(saved, 'verified_report', result)
    return result


class ResumeClient(NodeClient):
    """Replay validated saved responses locally; call only unfinished nodes.

    Replay rebuilds evidence scopes, calculations and bounded review decisions
    through the same code as a fresh run. It never requests SEC data.
    """

    def call(self, role, task, context, schema):
        count = self.counts.get(role, 0) + 1
        stem = f"{role.lower().replace(' ', '_')}_{count}"
        saved = self.output / f'{stem}_output.json'
        if not saved.exists():
            return super().call(role, task, context, schema)
        result = json.loads(saved.read_text(encoding='utf-8'))
        if 'error' in result:
            raise roles.RoleError(f'{stem}: saved failed API attempt; refusing to overwrite or silently retry it.')
        previous = self.output / f'{stem}_input.json'
        if not previous.is_file():
            raise roles.RoleError(f'{stem}: saved response has no request provenance.')
        request = json.loads(previous.read_text(encoding='utf-8'))
        compared_context = (roles.compact_strategy_context(context)
                            if role == roles.MANAGER and 'supplied_evidence' in context else context)
        if request != {'task': task, 'context': compared_context, 'expected_output': schema}:
            raise roles.RoleError(f'{stem}: saved request no longer matches; refusing to reuse changed evidence.')
        roles.validate_shape(result, schema)
        self.counts[role] = count
        print(f'Reusing saved {role} response {count} (no API call)', flush=True)
        return result


def resume_saved(saved, key):
    """Resume agents only, in the existing folder, after all seven saved steps."""
    saved = Path(saved)
    completed = json.loads((saved / 'seven_steps_output.json').read_text(encoding='utf-8'))
    if completed.get('steps') != list(range(1, 8)):
        raise roles.RoleError('Resume requires all seven deterministic steps to be completed and saved.')
    if (saved / 'verified_report.md').is_file():
        from qualitative_review import require_saved_review
        require_saved_review(saved)
        return saved / 'verified_report.md'
    if (saved / 'compiled_report.md').is_file():
        from qualitative_review import require_saved_review
        require_saved_review(saved)
        return verify_only(saved, key)
    if (saved / 'view.json').exists():
        raise roles.RoleError('Frozen historical view lacks compiled report; refusing to overwrite it.')
    client = ResumeClient(key, saved)
    manager = TeamManager(saved, client)
    for role in (roles.RESEARCH, roles.FINANCIAL, roles.ADVISOR):
        manager.specialist(role)
    manager.finish()
    result = Verifier(client).run(load_verifier_sources(saved), saved)
    reference(saved, 'verified_report', result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker", nargs="?")
    parser.add_argument("--peers", nargs="*", default=[])
    parser.add_argument("--price", type=float,
                        help="Deprecated and ignored; valuation uses a verified pre-filing close, preferring LSEG Workspace.")
    parser.add_argument("--filed", help="Override 8-K Accepted time: YYYY-MM-DDTHH:MM:SS Eastern")
    parser.add_argument("--verify-only", type=Path, metavar="SAVED_RUN")
    parser.add_argument("--resume", type=Path, metavar="SAVED_RUN",
                        help="Reuse completed saved data and agent responses; never rerun collection")
    parser.add_argument("--output-root", type=Path, help="Parent folder for a new saved run; default: research_data")
    args = parser.parse_args(argv)
    if args.resume and (args.ticker or args.verify_only or args.peers or args.price is not None or args.filed or args.output_root):
        parser.error('--resume takes only an existing saved run; no new collection arguments.')
    if args.verify_only and (args.ticker or args.peers or args.price is not None or args.filed):
        parser.error("--verify-only accepts a saved run path and optional --output-root; it does not run the desk.")
    if not args.verify_only and not args.resume and not args.ticker:
        parser.error("a ticker is required for a normal run")
    if args.price is not None and (not math.isfinite(args.price) or args.price <= 0):
        parser.error("--price must be a finite positive number")
    if args.filed:
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", args.filed):
                raise ValueError
            datetime.fromisoformat(args.filed)
        except ValueError:
            parser.error("--filed must be a valid YYYY-MM-DDTHH:MM:SS Eastern timestamp")
    if args.price is not None:
        print("--price is ignored; valuation uses a verified pre-filing close when available.", flush=True)
    settings = dotenv_values(ROOT / ".env")
    if not (settings.get("API_KEY") or "").strip():
        raise desk.DeskError("Required Lab 03 input missing: API_KEY in the root .env (Purdue GenAI Studio key).")
    if args.resume:
        result = resume_saved(args.resume, settings['API_KEY'].strip())
    elif args.verify_only:
        result = verify_only(args.verify_only, settings["API_KEY"].strip(), args.output_root)
    else:
        if not (settings.get("SEC_USER_AGENT") or "").strip():
            raise desk.DeskError("Required Lab 03 input missing: SEC_USER_AGENT in the root .env.")
        peers = list(dict.fromkeys(p.strip().upper() for entry in args.peers for p in entry.split(",") if p.strip()))
        for optional, supplied in (("--peers: peer comparison will be unavailable", bool(peers)),):
            if not supplied:
                print("Missing optional input " + optional, flush=True)
        flow = DeskFlow(settings)
        result = flow.kickoff(inputs={"ticker": args.ticker.upper(), "peers": peers, "filed": args.filed,
                                      "output_root": str(args.output_root) if args.output_root is not None else None})
    print(f"Verified report: {result}", flush=True)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (desk.DeskError, roles.RoleError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
