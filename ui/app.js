'use strict';
const $ = id => document.getElementById(id);
let token = '';
let activePoll = false;
let verifiedText = '';
let diagnosticText = '';
let reportRequest = 0;
let reportBase = '';
let appendixLoaded = false;
let auditBundle = null;
let correctionUnits = [];
let correctionRun = '';
const reportTabs = ['executive', 'verification', 'appendix', 'original'];
const attr = (node, key, value) => node.setAttribute ? node.setAttribute(key, String(value)) : node[key] = String(value);
function element(tag, text = '', parent, className = '') {
  const node = document.createElement(tag); node.textContent = text; node.className = className;
  if (parent) parent.append(node); return node;
}
function resetReports() {
  reportRequest++; reportBase = ''; appendixLoaded = false; verifiedText = ''; diagnosticText = '';
  $('open-saved').disabled = false;
  $('open-saved').textContent = 'Open saved report';
  auditBundle = null;
  correctionUnits = []; correctionRun = '';
  for (const tab of reportTabs) $(`tab-${tab}`).hidden = false;
  $('tab-executive').textContent = 'Full Analysis Report';
  $('tab-verification').textContent = 'Verification';
  $('tab-appendix').textContent = 'Technical Appendix';
  $('tab-original').textContent = 'Original artifacts';
  $('download-verified').hidden = false;
  $('diagnostic-heading').textContent = 'Analysis completed — Review required';
  for (const id of ['reports', 'dashboard', 'diagnostic-reports']) $(id).hidden = true;
  if ($('human-correction-panel')) $('human-correction-panel').hidden = true;
  for (const id of ['report-downloads', 'executive-document', 'verification-document', 'appendix-document', 'verified-report', 'desk-report', 'diagnostic-report']) $(id).replaceChildren();
  for (const id of ['verified-document', 'desk-document', 'appendix-raw']) $(id).replaceChildren();
}
function statusView(status, approvalBlocked = false) {
  const value = String(status || 'incomplete').toLowerCase();
  if (value === 'completed') return {label:'COMPLETED', execution:'Completed', approval:'Independently verified', css:'completed'};
  if (value === 'review_required') return {
    label:'Analysis completed — Review required', execution:'Completed', approval:'Not approved for publication; qualitative review remains unresolved', css:'review_required'};
  if (value === 'failed' && approvalBlocked) return {
    label:'FAILED', execution:'Stopped at a mandatory review gate', approval:'Not approved for publication', css:'failed'};
  if (value === 'failed') return {label:'FAILED', execution:'Technical execution failure', approval:'Not established', css:'failed'};
  if (value === 'running') return {label:'Running', execution:'In progress', approval:'Pending', css:'running'};
  return {label:'Analysis incomplete', execution:'Incomplete', approval:'Not established', css:'review_required'};
}

// Display projection only: never turns a finding or an unapproved draft into approval.
function sectionBadge(parent, item) {
  const approved = item && ['APPROVED', 'APPROVED_WITH_NOTES'].includes(item.disposition) && item.passed !== false;
  const rejected = item && (item.passed === false || ['UNAPPROVED', 'INCOMPLETE'].includes(item.disposition));
  const label = approved ? 'Approved' : rejected ? 'Review required' : 'Not evaluated';
  element('span', label, parent, `section-status ${approved ? 'approved' : rejected ? 'unapproved' : 'unevaluated'}`);
}
function findingDetails(parent, findings, title) {
  if (!findings.length) return;
  const details = element('details', '', parent, 'review-details');
  element('summary', `${title} (${findings.reduce((n,f) => n + (f.raw_findings?.length || 1), 0)})`, details);
  for (const finding of findings) {
    const row = element('div', '', details, 'review-finding');
    const original = finding.explanation || finding.text || 'See saved audit records.';
    const friendly = /reporting period|period.*context/i.test(original) ? 'Reporting period needs verification.' : /numeric|source value|unit|definition|qualifier/i.test(original) ? 'Financial evidence needs review.' : 'This finding needs review.';
    element('p', friendly, row);
    if (finding.section) element('p', `Affected section: ${finding.section}`, row, 'note');
    element('p', finding.blocking === false ? 'Review status: nonblocking' : 'Review status: requires attention', row, 'note');
    const detail = element('details', '', row); element('summary', 'Original technical finding', detail); element('p', original, detail);
    if (finding.field) element('p', `Affected field: ${finding.field}`, row, 'note');
    if (finding.responsible_role) element('p', `Responsible role: ${finding.responsible_role}`, row, 'note');
    if (finding.raw_findings?.length) {
      const raw = element('details', '', row);
      element('summary', `Original audit findings (${finding.raw_findings.length})`, raw);
      for (const original of finding.raw_findings) element('p', original.explanation, raw);
    }
  }
  return details;
}
function renderReviewVerification(target, data) {
  target.replaceChildren();
  element('h2', 'Analysis completed — Review required', target);
  const approved = (data.qualitative_sections || []).filter(item =>
    ['APPROVED', 'APPROVED_WITH_NOTES'].includes(item.disposition) && item.passed !== false).length;
  const total = (data.qualitative_sections || []).length;
  element('p', `${approved} of ${total} qualitative sections approved. This diagnostic report is not approved for publication; independent verification and remaining completion gates are not established.`, target);
  for (const item of data.qualitative_sections || []) {
    const heading = element('h3', item.section, target); sectionBadge(heading, item);
  }
  const all = data.analysis_notices || [];
  findingDetails(target, all.filter(n => n.blocking), 'All blocking approval findings');
  findingDetails(target, all.filter(n => !n.blocking), 'Optional missing inputs - nonblocking');
  findingDetails(target, data.review_notes || [], 'Saved review notes - nonblocking');
  for (const item of data.verification_details || []) element('p', `${item.label}: ${item.value}. ${item.detail || ''}`, target);
}

function statusDetails(parent, status, view) {
  element('p', `Execution: ${view.execution} · Approval: ${view.approval}`, parent, 'note');
  const audit = element('details', '', parent, 'status-audit');
  element('summary', 'Underlying status and approval details', audit);
  element('p', `Underlying saved/execution status: ${status || 'unknown'}. Approval: ${view.approval}.`, audit, 'note');
}
function savedStatus(status) {
  const view = statusView(status);
  $('status').textContent = view.label; $('status').className = `status ${view.css}`;
  $('status').title = `Underlying status: ${status}; ${view.approval}`;
  $('execution-audit').replaceChildren(); statusDetails($('execution-audit'), status, view);
  $('current-stage').textContent = 'Showing saved research. No new analysis was started.';
  $('stages').replaceChildren(); $('elapsed').textContent = 'Not timed'; $('stage-elapsed').textContent = '';
  $('elapsed-unit').hidden = true;
}
function renderCorrectionWorkspace(data, runId) {
  correctionRun = runId; correctionUnits = data.units || [];
  const panel = $('human-correction-panel'), fields = $('correction-fields');
  $('correction-reviewer').value = ''; $('correction-reason').value = '';
  $('correction-authorization').checked = false; $('correction-result').textContent = '';
  fields.replaceChildren();
  if (!correctionUnits.length) { panel.hidden = true; return; }
  panel.hidden = false;
  correctionUnits.forEach((unit,index) => {
    const card = element('details','',fields,'correction-unit');
    element('summary',`${unit.role}: ${unit.label}`,card);
    const editLabel = element('label','Edit this field and its evidence selection',card,'correction-unit-edit');
    const editToggle = element('input','',editLabel); editToggle.type='checkbox'; editToggle.checked=false;
    attr(editToggle,'aria-label',`Edit ${unit.label}`);
    if (Array.isArray(unit.findings) && unit.findings.length) {
      const fbox = element('div','',card,'review-finding');
      for (const issue of unit.findings) element('p',issue,fbox,'note');
    }
    const value = unit.value || {};
    const text = element('textarea','',card); text.rows = 4; text.value = value.text || '';
    attr(text,'aria-label',`${unit.label} corrected text`);
    const label = element('label','Select scoped supporting evidence IDs',card);
    const select = element('select','',card); select.multiple = true; attr(select,'aria-label',`${unit.label} evidence IDs`);
    for (const row of unit.evidence || []) {
      const option = document.createElement('option'); option.value = row.id;
      option.textContent = `${row.id} · ${row.excerpt}`;
      option.selected = (value.evidence_ids || []).includes(row.id); select.append(option);
    }
    correctionUnits[index]._textInput = text; correctionUnits[index]._evidenceSelect = select;
    correctionUnits[index]._edit = editToggle;
  });
  $('prepare-correction').disabled = false;
}
const knownStages = ['Seeker', 'Selection', 'Agent team', 'Worksheet', 'Numeric hook', 'Final report'];

async function api(path, options = {}) {
  const response = await fetch(path, {cache: 'no-store', ...options});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'The local server could not complete the request.');
  return data;
}

function showError(message) {
  $('error').textContent = message;
  $('error').hidden = false;
}

function render(job) {
  if (job.status === 'running' || (job.status === 'failed' && !job.approval_blocked)) resetReports();
  $('run-button').disabled = !token || job.status === 'running';
  const state = statusView(job.status, job.approval_blocked === true);
  $('status').textContent = state.label;
  $('status').className = `status ${state.css}`;
  $('status').title = `Underlying execution status: ${job.status}; ${state.approval}`;
  $('execution-audit').replaceChildren(); statusDetails($('execution-audit'), job.status, state);
  if (job.error) element('p', job.error, $('execution-audit'), 'note');
  findingDetails($('execution-audit'), job.verification_findings || [], 'Independent verification findings');
  $('elapsed').textContent = Number(job.elapsed_seconds || 0).toFixed(1);
  $('elapsed-unit').hidden = false;
  $('stage-elapsed').textContent = job.stage
    ? `· ${job.stage}: ${Number(job.stage_elapsed_seconds || 0).toFixed(1)}s` : '';
  $('current-stage').textContent = job.stage
    ? `${job.status === 'running' ? 'Running' : 'Stopped at'}: ${job.stage} · Approval: ${state.approval}`
    : job.status === 'completed' ? 'All One Desk stages completed and reports passed saved-evidence validation.'
    : job.status === 'review_required' ? 'Qualitative review needs correction. An unapproved diagnostic draft is available below.'
    : job.status === 'failed' ? `Execution: ${state.execution}. Approval: ${state.approval}. No verified final report is available.`
    : `Starting ${job.ticker} (${job.mode === 'live' ? 'live earnings' : 'standard analysis'}).`;

  const byName = new Map((job.stages || []).map(stage => [stage.name, stage]));
  $('stages').replaceChildren();
  for (const name of knownStages) {
    const stage = byName.get(name);
    const item = document.createElement('li');
    item.className = stage ? stage.status : 'pending';
    const time = stage && stage.elapsed_seconds !== null
      ? ` · ${Number(stage.elapsed_seconds).toFixed(2)}s` : '';
    item.textContent = `${name}${stage ? ` — ${stage.status}${time}` : ' — pending'}`;
    $('stages').append(item);
  }

  if (job.status === 'failed' && !job.approval_blocked) {
    $('dashboard').hidden = true;
    $('reports').hidden = true;
    $('diagnostic-reports').hidden = true;
    showError(job.error || 'One Desk did not complete.');
  } else if (['completed', 'review_required'].includes(job.status) && job.report_available) {
    $('error').hidden = true;
    loadReports(job.id);
  }
}

async function loadReports(id, collection = 'runs') {
  resetReports();
  const request = reportRequest;
  $('reports').hidden = true;
  $('diagnostic-reports').hidden = true;
  $('dashboard').hidden = true;
  $('report-downloads').replaceChildren();
  $('executive-document').replaceChildren();
  $('verification-document').replaceChildren();
  $('presentation-error').hidden = true;
  if (collection === 'saved-reports') {
    $('open-saved').disabled = true;
    $('open-saved').textContent = 'Loading saved report…';
    $('current-stage').textContent = 'Validating saved evidence and report integrity. No new analysis is running; this can take a minute.';
  }
  try {
    const base = `/api/${collection}/${id}`;
    const reports = await api(`${base}/report`);
    if (request !== reportRequest) return;
    $('overview-empty').hidden = true;
    const reportStatus = reports.status || (typeof reports.verified_report === 'string' && typeof reports.desk_report === 'string' ? 'COMPLETED' : 'INCOMPLETE');
    if (collection === 'saved-reports') savedStatus(reportStatus);
    $('library-status').textContent = statusView(reportStatus).label;
    $('library-status').className = `status ${statusView(reportStatus).css}`;
    if (reports.archived === true) {
      verifiedText = ''; diagnosticText = '';
      $('dashboard').hidden = true; $('reports').hidden = true;
      $('diagnostic-reports').hidden = false;
      $('diagnostic-report').replaceChildren();
      element('h2', 'Archived run diagnostics', $('diagnostic-report'));
      element('p', 'This saved run is available for audit only. No verified or review-required report manifest is available; the original run status and evidence have not been changed.', $('diagnostic-report'));
      for (const [label,value] of Object.entries(reports.diagnostics || {}))
        element('p', `${label}: ${String(value)}`, $('diagnostic-report'));
      return;
    }
    if (reports.status === 'REVIEW_REQUIRED') {
      verifiedText = '';
      diagnosticText = reports.diagnostic_report;
      if (reports.revised_draft === true) {
        $('reports').hidden = false;
        $('diagnostic-reports').hidden = true;
        $('library-status').textContent = 'AI-assisted Revised Report · Analysis completed — Review required';
        $('library-status').className = 'status review_required';
        renderDiagnostic($('executive-document'), diagnosticText);
        $('diagnostic-heading').textContent = 'AI-assisted Revised Report';
        $('human-correction-panel').hidden = true;
        for (const tab of reportTabs) $(`tab-${tab}`).hidden = false;
        $('tab-executive').textContent = 'Revised Report';
        $('tab-verification').textContent = 'Verification status';
        $('tab-appendix').textContent = 'Evidence & sources';
        $('tab-original').textContent = 'Original report & audit';
        renderDiagnostic($('appendix-document'), reports.technical_appendix || '# Evidence appendix\n\nSaved source details unavailable.');
        $('appendix-raw').textContent = reports.technical_appendix || '';
        $('appendix-status').textContent = 'Saved evidence IDs and filing provenance from corrected role outputs.';
        $('original-audit-status').textContent = 'Historical report and review findings are audit records for the earlier candidate; they are not approvals of this revision.';
        renderDiagnostic($('verified-document'), reports.original_report || 'Original review-required report is unavailable.');
        $('verified-report').textContent = reports.original_report || '';
        $('desk-document').replaceChildren();
        $('desk-report').textContent = '';
        $('download-verified').hidden = true;
        element('h2','Analysis completed — Review required',$('verification-document'));
        element('p','Independent verification of the revised text is pending. The earlier Manager and verifier decisions apply to the earlier candidate only.',$('verification-document'));
        element('p','Historical review findings remain audit evidence for the original candidate; they are not new decisions on this revised text.',$('verification-document'));
        if (Array.isArray(reports.historical_review_findings) && reports.historical_review_findings.length) {
          const details = element('details','',$('verification-document'));
          element('summary',`Historical audit findings (${reports.historical_review_findings.length})`,details);
          for (const item of reports.historical_review_findings) {
            const finding = element('details','',details);
            element('summary',`${item.agent || 'Saved reviewer'} · ${item.section || item.category || 'Finding'}`,finding);
            element('p',item.explanation || item.action || JSON.stringify(item),finding);
            if (item.selected_evidence_ids?.length) element('p',`Original evidence IDs: ${item.selected_evidence_ids.join(', ')}`,finding,'note');
          }
        }
        const link = document.createElement('a');
        link.href = `${base}/downloads/veev_revised_report.md`; link.download = 'veev_revised_report.md';
        link.textContent = 'Revised report · Markdown'; $('report-downloads').append(link);
        try {
          const data = await api(`${base}/dashboard`);
          if (request === reportRequest && data.status === 'REVIEW_REQUIRED' && Array.isArray(data.indicators)) {
            renderDashboard(data);
            selectReport('executive');
          }
        } catch (_exc) { element('p','Financial dashboard unavailable; revised report remains available below.',$('dashboard'),'note'); }
        return;
      }
      $('reports').hidden = true;
      renderDiagnostic($('diagnostic-report'), diagnosticText);
      $('diagnostic-reports').hidden = false;
      if (collection === 'saved-reports') {
        try {
          const workspace = await api(`${base}/correction`);
          if (request === reportRequest) renderCorrectionWorkspace(workspace,id);
        } catch (_exc) { /* Existing read-only diagnostic remains available. */ }
      }
      try {
        const data = await api(`${base}/dashboard`);
        if (request === reportRequest && data.status === 'REVIEW_REQUIRED' && Array.isArray(data.indicators)) {
          renderDashboard(data);
          renderDiagnostic($('diagnostic-report'), diagnosticText, data.qualitative_sections || []);
          renderReviewVerification($('verification-document'), data);
          for (const tab of reportTabs) $(`tab-${tab}`).hidden = tab !== 'verification';
          $('reports').hidden = false;
          selectReport('verification');
        }
      } catch (_exc) {
        if (request === reportRequest) element('p', 'Financial dashboard unavailable. Consult the validated diagnostic report below.', $('dashboard'), 'note');
      }
      return;
    }
    if (reportStatus !== 'COMPLETED') throw Error('Mandatory report approval or verification is incomplete. No verified report is available.');
    diagnosticText = '';
    $('diagnostic-reports').hidden = true;
    verifiedText = reports.verified_report;
    $('verified-report').textContent = reports.verified_report;
    $('desk-report').textContent = reports.desk_report;
    renderAuditMarkdown($('verified-document'), reports.verified_report);
    renderAuditMarkdown($('desk-document'), reports.desk_report);
    $('reports').hidden = false;
    try {
      if (collection === 'saved-reports') $('current-stage').textContent = 'Saved report validated. Loading the dashboard, presentation and download links…';
      const presentation = await api(`${base}/presentation`);
      if (request !== reportRequest) return;
      if (presentation.status !== 'COMPLETED' || !presentation.dashboard) throw Error('Verified presentation unavailable. Original reports are available below.');
      reportBase = base;
      selectReport('executive');
      renderDashboard(presentation.dashboard);
      renderDiagnostic($('executive-document'), presentation.executive_report);
      renderDiagnostic($('verification-document'), presentation.verification_report);
      const labels = {
        'executive_report.pdf': 'Executive Report · PDF', 'verification_report.pdf': 'Verification Report · PDF',
        'executive_report.md': 'Executive · Markdown', 'verification_report.md': 'Verification · Markdown',
        'technical_appendix.md': 'Technical appendix', 'presentation_data.json': 'Financial data · JSON',
        'presentation_manifest.json': 'Source and artifact hashes'
      };
      for (const name of Object.keys(labels)) {
        if (!presentation.downloads.includes(name)) continue;
        const link = document.createElement('a');
        link.href = `${base}/downloads/${name}`;
        link.download = name;
        if (name.endsWith('.pdf')) link.className = 'primary-download';
        link.textContent = labels[name];
        $('report-downloads').append(link);
      }
    } catch (exc) {
      if (request !== reportRequest) return;
      $('presentation-error').textContent = exc.message;
      $('presentation-error').hidden = false;
      selectReport('original');
    }
  } catch (exc) {
    if (request !== reportRequest) return;
    $('reports').hidden = true;
    $('diagnostic-reports').hidden = true;
    showError(exc.message);
  } finally {
    if (request === reportRequest && collection === 'saved-reports') {
      $('open-saved').disabled = false;
      $('open-saved').textContent = 'Open saved report';
      if (!$('reports').hidden || !$('diagnostic-reports').hidden) {
        $('current-stage').textContent = 'Showing saved research. No new analysis was started.';
      } else {
        $('current-stage').textContent = 'Saved report could not be loaded. See the error above.';
      }
    }
  }
}

$('prepare-correction')?.addEventListener('click', async () => {
  if (!correctionRun) return;
  const reviewer = $('correction-reviewer').value.trim(), reason = $('correction-reason').value.trim();
  if (!reviewer || !reason) { $('correction-result').textContent = 'Enter the reviewer name and correction reason.'; return; }
  if (!$('correction-authorization').checked) { $('correction-result').textContent = 'Confirm that you authorize the selected edits and evidence IDs.'; return; }
  const edits = correctionUnits.filter(unit=>unit._edit.checked).map(unit => {
    const ids = [...unit._evidenceSelect.selectedOptions].map(option => option.value);
    const value = {text:unit._textInput.value,evidence_ids:ids};
    if (unit.kind === 'insight') value.part = unit.value.part;
    return {unit_id:unit.unit_id,value};
  });
  if (!edits.length) { $('correction-result').textContent='Select at least one rejected field to edit.'; return; }
  const id=correctionRun;
  try {
    $('prepare-correction').disabled = true;
    const result=await api(`/api/saved-reports/${id}/correction-candidate`,{method:'POST',
      headers:{'Content-Type':'application/json','X-Run-Token':token},body:JSON.stringify({reviewer,reason,edits,authorization_acknowledged:true})});
    const budget = result.revalidation_budget || {};
    $('correction-result').textContent = `Candidate saved: ${result.candidate}. Status: ${result.status}; approval: ${result.approval}. Estimated later model requests: ${budget.total_estimated_calls ?? 'not available'} (Manager ${budget.qualitative_review_calls ?? '—'}, Semantic Verifier ${budget.semantic_verifier_calls ?? '—'}, Worksheet ${budget.worksheet_calls ?? '—'}); no model call was made. ${result.next_step || 'Fresh review and continuation require a separate explicit action.'}`;
  } catch (error) {
    $('correction-result').textContent = error.message || 'Candidate was not saved.';
    $('prepare-correction').disabled = false;
  }
});

function renderCharts(specs, target, className = '') {
  const grid = element('div', '', target, `chart-grid ${className}`);
  for (const spec of specs || []) {
    const figure = element('figure', '', grid, 'chart-panel');
    element('figcaption', spec.title, figure);
    element('p', spec.unit, figure, 'chart-unit');
    const divisor = Number(spec.divisor) || 1;
    const series = (spec.series || []).filter(x => typeof x.value === 'number' && Number.isFinite(x.value));
    if (series.length !== 2) { element('p', spec.unavailable || 'Comparable evidence unavailable', figure, 'note'); continue; }
    const max = Math.max(...series.map(x => x.value / divisor), 0);
    for (const [index, observation] of series.entries()) {
      const value = observation.value / divisor;
      const label = `${observation.label} · ${index ? 'current' : 'prior'}`;
      const row = element('div', '', figure, 'chart-label');
      element('span', label, row); element('strong', value.toLocaleString('en-US', {maximumFractionDigits:2}), row);
      const description = `${spec.title}: ${label}; ${value.toLocaleString('en-US', {maximumFractionDigits:2})} ${spec.unit}; ${observation.period?.start || 'As of'} to ${observation.period?.end || observation.label}; ${observation.source}`;
      if (value >= 0 && max > 0) {
        const meter = element('meter', description, figure, `chart-meter ${index ? 'current' : 'prior'}`);
        for (const [key, v] of Object.entries({min:0, max, value, title:description, 'aria-label':description, tabindex:0})) attr(meter, key, v);
      }
    }
    element('p', 'Saved observations · zero baseline · independent scale per chart', figure, 'note');
    const notes = element('details', '', figure); element('summary', 'Periods & sources', notes);
    for (const item of series) element('p', `${item.label}: ${item.period?.start || 'As of'} to ${item.period?.end || item.label}. ${item.source}`, notes, 'note');
  }
}

function renderDashboard(data) {
  const target = $('dashboard'); target.replaceChildren();
  const completed = data.status === 'COMPLETED';
  const state = statusView(data.status, data.approval_blocked === true);
  const hero = element('div', '', target, 'company-hero');
  const company = element('div', '', hero);
  element('p', `${data.ticker || 'Saved issuer'} · HISTORICAL FILING ANALYSIS`, company, 'eyebrow');
  element('h2', data.company || 'Saved issuer', company);
  element('span', state.label, company, `status ${state.css}`);
  if (completed) {
    element('p', data.human_reviewed ? 'Origin: Human-reviewed completed report' : 'Origin: Autonomous completed report', company, 'note');
  }
  statusDetails(company, data.status, state);
  if (completed && data.human_provenance) {
    const audit = element('details', '', company, 'review-details');
    element('summary', 'Human correction audit trail', audit);
    const prov = data.human_provenance;
    if (prov.reviewer) element('p', `Reviewer: ${prov.reviewer}`, audit, 'note');
    if (prov.authorized_at) element('p', `Authorized at: ${prov.authorized_at}`, audit, 'note');
    if (prov.source_run) element('p', `Original run preserved: ${prov.source_run}`, audit, 'note');
    if (prov.reason) element('p', `Reason: ${prov.reason}`, audit, 'note');
    for (const edit of prov.edits || []) {
      element('p', `${edit.role || ''} · ${edit.unit_id || edit.field_path || edit.field || 'edited field'} (${edit.before_sha256 ? edit.before_sha256.slice(0, 12) + ' → ' + (edit.after_sha256 || '').slice(0, 12) : 'updated'})`, audit, 'note');
    }
  }
  const filing = data.filing || {};
  element('p', `Filing accepted: ${data.filing_display || filing.accepted || filing.effective_filing_time || 'Unavailable'} ${data.filing_display ? '' : filing.timezone || ''}`, company, 'note');
  element('p', `Accession: ${filing.accession || 'See saved filing metadata'}`, company, 'note');
  if ((completed || data.revised_draft === true) && ['Buy', 'Sell', 'Hold'].includes(data.recommendation)) {
    const advice = element('div', '', hero, 'advice-card');
    element('p', data.revised_draft ? 'INVESTMENT RECOMMENDATION · REVIEW PENDING' : 'INVESTMENT RECOMMENDATION', advice); element('strong', data.recommendation, advice);
    element('small', data.revised_draft ? 'Analytical judgment from the revised draft; not independently verified.' : 'Investment interpretation', advice);
  }
  const thesis = element('div', '', hero, 'thesis-card');
  element('p', 'INVESTMENT THESIS', thesis, 'eyebrow');
  element('p', ((completed || data.revised_draft === true) && data.thesis) || (completed ? 'No Advisor thesis was saved in the available overview.' : 'No approved Advisor thesis is available.'), thesis);
  const reportLink = element('a', 'Open full analysis report', thesis, 'overview-link'); reportLink.href = '#reports';
  const healthLink = element('a', 'Financial Health', thesis, 'overview-link'); healthLink.href = '#financial-health';
  element('p', data.evidence_scope || 'Saved financial evidence. Advisor interpretations remain distinct from deterministic facts.', target, 'scope-note');
  if (!completed && data.revised_draft === true) {
    element('p', 'The revised text and Advisor judgment await independent verification. No approval is represented.', target, 'review-notice');
    if (data.thesis) element('p', `Advisor thesis (draft): ${data.thesis}`, target, 'scope-note');
  } else if (!completed) element('p', 'Mandatory approval or verification is unresolved. No approved investment recommendation is displayed. Available deterministic data does not establish independently verified completion.', target, 'review-notice');
  else if (data.thesis) element('p', `Advisor thesis: ${data.thesis}`, target, 'scope-note');
  const analysisNotices = data.analysis_notices || [];
  const blockingNotices = analysisNotices.filter(notice => notice.blocking);
  const limitations = analysisNotices.filter(notice => !notice.blocking);
  const sections = element('section', '', target, 'section-review-list');
  element('h3', 'Report section review', sections);
  element('p', 'Qualitative decisions only. Independent verification remains a separate mandatory gate.', sections, 'note');
  for (const item of data.qualitative_sections || []) {
    const row = element('div', '', sections, 'section-review-heading');
    element('h4', item.section, row); sectionBadge(row, item);
    findingDetails(sections, blockingNotices.filter(n => n.section === item.section), `${item.section}: findings`);
  }
  findingDetails(sections, data.review_notes || [], 'Saved review notes - nonblocking');
  const located = new Set((data.qualitative_sections || []).map(s => s.section));
  findingDetails(sections, blockingNotices.filter(n => !located.has(n.section)), 'Other approval findings');
  if (limitations.length) {
    const details = element('details', '', target, 'review-details limitations-summary');
    element('summary', `Missing inputs and limitations (${limitations.length}; nonblocking)`, details);
    for (const notice of limitations) {
      element('h4', `${notice.section}: Missing input`, details);
      element('p', notice.explanation, details);
      if (notice.field) element('p', `Affected field: ${notice.field}`, details, 'note');
    }
  }
  element('h3', 'Financial overview', target, 'overview-heading');
  const grid = element('div', '', target, 'metric-grid');
  for (const item of data.indicators || []) {
    const card = element('div', '', grid, 'metric-card');
    element('p', item.label, card); element('strong', item.value ?? 'N/A', card);
    element('p', `${item.period || 'Period unavailable'}${item.unit ? ` · ${item.unit}` : ''}`, card, 'note');
  }
  const heading = (title, note) => { const row = element('div', '', target, 'section-title'); element('h3', title, row); element('p', note, row); };
  heading('Annual performance', 'Historical SEC observations · no forecasts');
  renderCharts(data.charts?.annual, target);
  heading('Financial Health', 'Definitions and periods preserved');
  const healthAnchor = element('div', '', target); healthAnchor.id = 'financial-health';
  const healthGrid = element('div', '', target, 'health-grid');
  const categories = {'current ratio':'Liquidity', 'quick ratio':'Liquidity', 'operating margin':'Profitability', 'total debt / equity':'Leverage', 'interest coverage':'Debt servicing'};
  for (const item of data.financial_health || []) {
    const card = element('article', '', healthGrid, 'health-card');
    element('p', categories[String(item.label || '').toLowerCase()] || 'Financial Health', card, 'eyebrow');
    element('h4', item.label, card); element('strong', item.value ?? 'N/A', card);
    element('p', `Current period: ${item.period || 'Unavailable'} · Previous: ${item.previous ?? 'N/A'} (${item.previous_period || 'period unavailable'})`, card, 'note');
    element('p', item.definition || 'Definition unavailable', card);
    element('p', `Source: financial_health.json · ${item.value == null || item.value === 'N/A' ? 'Value unavailable' : 'Saved observation'}`, card, 'note');
    if (item.reason || item.previous_reason) element('p', [item.reason, item.previous_reason].filter(Boolean).join(' ? '), card, 'note');
  }
  const wrap = element('div', '', target, 'health-table-wrap');
  attr(wrap, 'role', 'region'); attr(wrap, 'aria-label', 'Financial Health comparison; scroll horizontally on narrow screens'); attr(wrap, 'tabindex', 0);
  const table = element('table', '', wrap, 'health-table');
  element('caption', 'Saved Financial Health indicators and comparison periods', table);
  const head = element('tr', '', element('thead', '', table));
  for (const label of ['Indicator', 'Current', 'Prior', 'Definition / limitation']) attr(element('th', label, head), 'scope', 'col');
  const body = element('tbody', '', table);
  for (const item of data.financial_health || []) {
    const row = element('tr', '', body); attr(element('th', item.label, row), 'scope', 'row');
    for (const [value, date] of [[item.value, item.period], [item.previous, item.previous_period]]) {
      const cell = element('td', value ?? 'N/A', row); element('p', date || 'Period unavailable', cell, 'note');
    }
    const cell = element('td', item.definition || 'See source definition', row);
    if (item.reason || item.previous_reason) element('p', [item.reason, item.previous_reason].filter(Boolean).join(' · '), cell, 'note');
  }
  renderCharts(data.charts?.health, target, 'health-charts');
  const price = data.price;
  element('p', price ? `Historical LSEG reference close: ${price.currency} ${price.price} · ${price.instrument} · observed ${price.observed_at} · ${price.field} (${price.adjustment}). Not a live market quote.` : 'Historical LSEG reference close: N/A. No sealed observation is available.', target, 'price-strip');
  heading('Verification & provenance', 'Separate review layers');
  const verification = element('div', '', target, 'verification-grid');
  for (const item of data.verification_details || []) {
    const card = element('div', '', verification, 'verification-card');
    element('p', item.label, card); element('strong', item.value, card); element('p', item.detail, card, 'note');
  }
  if (data.qualitative_sections?.length) {
    const details = element('details', '', target); element('summary', 'Qualitative section dispositions', details);
    for (const item of data.qualitative_sections) element('p', `${item.section}: ${item.disposition}`, details, 'note');
  }
  element('p', data.verification || 'See saved verification artifacts.', target, 'verification-strip');
  element('p', 'Qualitative approval, independent verification and worksheet checks are separate. Investment judgments are not guarantees. P/E uses saved annual EPS; the historical close is not a current quote.', target, 'note');
  target.hidden = false;
}

async function selectReport(name) {
  for (const tab of reportTabs) {
    attr($(`tab-${tab}`), 'aria-selected', tab === name);
    attr($(`tab-${tab}`), 'tabindex', tab === name ? 0 : -1);
    $(`panel-${tab}`).hidden = tab !== name;
  }
  if (name === 'original' && reportBase) {
    const request = reportRequest;
    $('original-audit-status').textContent = 'Loading saved structured audit records…';
    try {
      const saved = await loadAuditBundle();
      if (request !== reportRequest) return;
      renderSavedAnalyst($('verified-document'), saved);
      renderSavedWorksheet($('desk-document'), saved);
      $('original-audit-status').textContent = 'Structured saved JSON view. Original raw Markdown and JSON downloads are unchanged.';
    } catch (_exc) {
      if (request === reportRequest) $('original-audit-status').textContent = 'Structured JSON unavailable. Original Markdown and exact raw-text views remain available.';
    }
  }
  if (name !== 'appendix' || appendixLoaded || !reportBase) return;
  const request = reportRequest, base = reportBase;
  appendixLoaded = true; $('appendix-status').textContent = 'Loading saved technical appendix...';
  try {
    const response = await fetch(`${base}/downloads/technical_appendix.md`, {cache:'no-store'});
    if (!response.ok) throw Error('Appendix unavailable. Use the saved audit downloads.');
    const text = await response.text();
    if (request !== reportRequest) return;
    renderAuditMarkdown($('appendix-document'), text);
    $('appendix-raw').textContent = text;
    $('appendix-status').textContent = 'Full precision, evidence mappings and unchanged source text.';
    try {
      const saved = await loadAuditBundle();
      if (request !== reportRequest) return;
      renderSavedAppendix($('appendix-document'), saved);
    } catch (_exc) {
      if (request === reportRequest) $('appendix-status').textContent = 'Structured JSON unavailable. Showing the saved Markdown; exact raw text and downloads remain available.';
    }
  } catch (_exc) {
    if (request !== reportRequest) return;
    appendixLoaded = false; $('appendix-status').textContent = 'Appendix unavailable. Use the saved audit downloads.';
  }
}

async function loadAuditBundle() {
  if (!auditBundle) {
    const request = reportRequest;
    const pending = api(`${reportBase}/downloads/presentation_data.json`).then(data => {
      if (request !== reportRequest || !data.saved?.roles || !data.saved?.catalog) throw Error('Saved audit records unavailable.');
      return data.saved;
    });
    auditBundle = pending;
    pending.catch(() => { if (auditBundle === pending) auditBundle = null; });
  }
  return auditBundle;
}

// The two audit views consume existing saved contracts, never make decisions.
const auditLabel = key => {
  const normalized=String(key).replace(/^subject\./, '');
  return ({pe:'Annual-EPS P/E',free_cash_flow:'Deterministic free cash flow',diluted_eps:'Diluted EPS'})[normalized] || normalized.replace(/_/g, ' ').replace(/\./g, ' ');
};
const auditPeriod = record => {
  const period = record?.period;
  if (typeof period === 'string') return period;
  const start = record?.start || period?.start, end = record?.end || period?.end || record?.date;
  return start && end ? `${start} to ${end}` : end || 'Not specified';
};
function auditNumber(value, unit) {
  if (value === null || value === undefined || value === '' || /^(not known|not computed|not computable|not applicable|not available)$/i.test(String(value))) return `N/A${value ? ` (${value})` : ''}`;
  if (!Number.isFinite(Number(value))) return String(value);
  const n = Number(value), fmt = v => v.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
  if (unit === 'fraction') return `${fmt(n * 100)}%`;
  if (unit === 'USD') return `USD ${fmt(n / (Math.abs(n) >= 1e9 ? 1e9 : Math.abs(n) >= 1e6 ? 1e6 : 1))}${Math.abs(n) >= 1e9 ? 'bn' : Math.abs(n) >= 1e6 ? 'm' : ''}`;
  return fmt(n) + (unit === 'multiple' ? 'x' : unit ? ` ${unit}` : '');
}
function auditJSON(parent, title, data) {
  const details = element('details', '', parent, 'audit-code');
  element('summary', title, details); element('pre', JSON.stringify(data, null, 2), details);
  return details;
}
function auditCard(parent, title, status) {
  const card = element('section', '', parent, 'audit-card');
  const heading = element('h3', title, card);
  if (status) sectionBadge(heading, {disposition:status});
  if (status) element('p', `Saved qualitative disposition: ${status}. Independent verification is a separate layer.`, card, 'note');
  return card;
}
function auditTable(parent, headers, rows) {
  const wrapper = element('div', '', parent, 'audit-table-scroll');
  attr(wrapper, 'role', 'region'); attr(wrapper, 'aria-label', 'Saved audit records; scroll for all columns'); attr(wrapper, 'tabindex', 0);
  const table = element('table', '', wrapper), head = element('tr', '', element('thead', '', table));
  headers.forEach(label => attr(element('th', label, head), 'scope', 'col'));
  const body = element('tbody', '', table);
  for (const row of rows) {
    const tr = element('tr', '', body);
    row.forEach(value => element('td', value ?? 'Not specified', tr));
  }
  return body;
}
function auditProse(text, catalog) {
  let value = String(text || '').replace(/<!--[\s\S]*?-->/g, '');
  // Only hide exact catalog identifiers/ID-only annotations from the reading
  // layer. Original author text and every selected ID remain in the details.
  for (const id of Object.keys(catalog?.evidence || {}).filter(id => /^(?:subject|text|missing)\./.test(id)).sort((a,b) => b.length-a.length)) {
    const escaped = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    value = value.replace(new RegExp(`\\(${escaped}\\)`, 'g'), '')
      .replace(new RegExp(`(?<![\\w.])${escaped}(?![\\w.])`, 'g'), '[evidence reference]');
  }
  return value;
}
function auditSource(parent, source, line) {
  const p = element('p', '', parent, 'audit-source-note');
  const label = `${source.file || source.form || 'Saved source'}${line != null ? `, line ${line}` : ''}`;
  const url = auditSourceURL(source.url || '');
  if (url) { const a = element('a', label, p); a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; }
  else element('span', label, p);
  return p;
}
function auditClaim(parent, text, ids, saved, label = 'Analyst interpretation') {
  const block = element('div', '', parent, 'audit-claim');
  element('p', label, block, 'audit-kind');
  element('p', auditProse(text, saved.catalog), block, 'audit-analyst-prose');
  const records = saved.catalog.evidence || {}, sources = saved.catalog.sources || {};
  const selected = (ids || []).map(id => ({id, record:records[id]}));
  const sourceNotes = new Set();
  for (const {record} of selected) if (record) {
    const source = sources[record.source_id] || {};
    const key = `${record.source_id}:${record.line || ''}`;
    if (!sourceNotes.has(key)) { auditSource(block, source, record.line); sourceNotes.add(key); }
  }
  const metrics = selected.filter(x => ['calculation','xbrl_fact'].includes(x.record?.kind));
  if (metrics.length) auditTable(block, ['Selected financial evidence','Saved value','Period'], metrics.map(({id,record:r}) => [r.label || auditLabel(id),auditNumber(r.value === undefined ? r.val : r.value,r.unit),auditPeriod(r)]));
  const quotes = selected.filter(x => x.record?.kind === 'text');
  if (quotes.length) {
    const details = element('details', '', block, 'audit-quotes');
    element('summary', 'Original source quotations (separate from analyst interpretation)', details);
    for (const {record:r} of quotes) {
      auditSource(details, sources[r.source_id] || {}, r.line);
      element('blockquote', r.text || '', details);
    }
  }
  auditJSON(block, 'Original text, exact evidence IDs & full-precision records', {text,evidence_ids:ids || [],selected_evidence:selected});
}
function auditLimitations(saved) {
  const groups = new Map(), records = saved.catalog.evidence || {};
  for (const [role, output] of Object.entries(saved.roles)) for (const id of output.limitations || []) {
    const record = records[id];
    const text = record?.statement || record?.reason || 'Selected limitation has no saved explanatory text.';
    if (!groups.has(text)) groups.set(text,{text,ids:new Set(),roles:new Set(),sections:new Set()});
    const group = groups.get(text); group.ids.add(id); group.roles.add(role);
    Object.keys(output.sections || {}).forEach(section => group.sections.add(section));
  }
  return [...groups.values()].map((group,index) => ({...group,label:`L${index+1}`}));
}
function renderAuditLimitations(parent, saved, groups) {
  const card = auditCard(parent, 'Material limitations — consolidated saved selections');
  element('p', 'Listed once here. Role-level selections identify the owning sections, not a more precise claim-level relevance judgment.', card, 'note');
  if (!groups.length) element('p', 'No role-level limitation selections saved.', card);
  for (const group of groups) {
    const item = element('div', '', card, 'audit-limitation');
    element('h4', group.label, item); element('p', group.text, item);
    element('p', `Selected by: ${[...group.roles].join('; ')}. Owning sections: ${[...group.sections].join('; ')}.`, item, 'note');
    auditJSON(item, 'Exact limitation IDs & records', [...group.ids].map(id => ({id,record:saved.catalog.evidence[id]})));
  }
}
function renderSavedMetrics(parent, saved) {
  const card = auditCard(parent, 'Saved deterministic financial records');
  element('p', 'Display rounding only. Exact values, definitions and calculation inputs remain expandable.', card, 'note');
  auditTable(card,['Financial fact','Current saved value','Current period','Prior saved value','Prior period'],['revenue','operating_income','net_income','diluted_eps','cash_from_operations'].map(key=>{
    const pair=saved.facts?.concepts?.[key] || {}, current=pair.current || {}, prior=pair.prior || {};
    return [pair.label || auditLabel(key),auditNumber(current.val,current.unit),auditPeriod(current),auditNumber(prior.val,prior.unit),auditPeriod(prior)];
  }));
  auditTable(card, ['Indicator','Saved value','Unit','Period'], Object.entries(saved.metrics || {}).map(([key,r]) => [auditLabel(key),auditNumber(r.value,r.unit),r.unit || 'Not specified',auditPeriod(r)]));
  const healthRows = [];
  for (const [key,pair] of Object.entries(saved.health?.metrics || {})) for (const which of ['current','previous']) {
    const r = pair[which]; if (r) healthRows.push([r.label || auditLabel(key),which,auditNumber(r.value,r.unit || (key==='operating_margin'?'fraction':'multiple')),auditPeriod(r),r.formula || 'Not specified']);
  }
  if (healthRows.length) auditTable(card,['Financial Health','Observation','Saved value','Period','Definition'],healthRows);
  auditJSON(card,'Full deterministic inputs, calculations, Financial Health & price provenance',{facts:saved.facts,metrics:saved.metrics,health:saved.health,price:saved.price});
}
function renderSavedAnalyst(target, saved) {
  target.replaceChildren(); element('h2', 'Saved analyst report', target);
  element('p', 'Original authored analysis, saved qualitative decisions and selected source support. These are saved outcomes, not a new review.', target, 'note');
  const groups = auditLimitations(saved), advisor = saved.roles['Investment Advisor'];
  if (advisor) {
    const judgment = auditCard(target,'Investment recommendation',saved.review?.checks?.['Investment Recommendation']?.disposition || 'Not recorded');
    element('strong', advisor.recommendation || 'Not recorded', judgment, 'audit-recommendation');
    element('p', 'Saved Advisor interpretation — not a deterministic financial fact or a forecast guarantee.', judgment,'note');
    for (const key of ['thesis','reason']) if (advisor[key]) auditClaim(judgment,advisor[key],advisor[`${key}_evidence_ids`] || [],saved,auditLabel(key));
    auditJSON(judgment,'Exact recommendation & deciding evidence', {recommendation:advisor.recommendation,deciding_evidence_id:advisor.deciding_evidence_id});
  }
  for (const [role, output] of Object.entries(saved.roles)) for (const [title, blocks] of Object.entries(output.sections || {})) {
    const card = auditCard(target,title,saved.review?.checks?.[title]?.disposition || 'Not recorded');
    element('p', role,card,'audit-kind');
    for (const block of blocks) auditClaim(card,block.text,block.evidence_ids,saved);
    if (output.insight?.part === title) auditClaim(card,output.insight.text,output.insight.evidence_ids,saved,'Mandatory Insight — original analyst text');
    const relevant = groups.filter(g => g.roles.has(role));
    if (relevant.length) element('p', `Role-selected limitations: ${relevant.map(g=>g.label).join(', ')}. See the consolidated summary; section-specific relevance was not recorded.`,card,'note');
  }
  renderAuditLimitations(target,saved,groups);
  renderSavedMetrics(target,saved);
  const checks = element('details','',target,'audit-code');element('summary','Independent verification records',checks);renderSavedChecks(checks,saved);
  auditJSON(target,'All original agent JSON, decisions & evidence catalog',{roles:saved.roles,review:saved.review,catalog:saved.catalog,view:saved.view});
}
function renderSavedChecks(target, saved) {
  element('h3','Independent verification details',target);
  element('p', 'Marks cover source binding, financial calculations and semantic support; not every mark is a numerical test. Displayed outcomes are the saved results.',target,'note');
  const rows = auditTable(target,['Check ID','Saved status / kind','Claim or value','Source / period','Explanation'],[]);
  for (const mark of saved.marks || []) {
    const tr = element('tr','',rows);
    element('td',mark.id || 'Not recorded',tr);
    element('td',`${mark.mark || 'Not recorded'} · ${mark.semantic ? 'Includes semantic review' : 'Source / deterministic check'}`,tr);
    const target = mark.source_binding?.target;
    const fullClaim = String(target?.kind === 'context_claim' ? target.text : mark.original ?? 'Not recorded');
    const numeric = /^-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(fullClaim) && Number.isFinite(Number(fullClaim));
    const displayClaim = numeric ? Number(fullClaim).toLocaleString('en-US',{maximumSignificantDigits:6}) : fullClaim.length > 180 ? fullClaim.slice(0,180)+'…' : fullClaim;
    const claim = element('td',displayClaim,tr);
    element('p',target?.kind === 'context_claim' ? 'Source-statement excerpt; complete target in details. Not additional analyst prose.' : numeric ? 'Display precision only; no unit inferred. Exact source value in details.' : 'Full target in details.',claim,'note');
    const source = element('td','',tr);
    element('p',mark.file || 'Saved source record',source);
    const sourceText = String(mark.source || '');
    const urls = [...new Set(sourceText.match(/https?:\/\/[^\s<>]+/g) || [])].map(url=>url.replace(/[;,]+$/,'')).filter(auditSourceURL);
    for (const [index,url] of urls.entries()) {
      const link=element('a',`Source link ${index+1}`,source);link.href=url;link.target='_blank';link.rel='noopener noreferrer';
    }
    const literalPeriods = [...new Set(sourceText.match(/\b\d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}\b/g) || [])];
    element('p',mark.period ? auditPeriod(mark) : literalPeriods.join('; ') || 'Period not separately recorded; see exact source.',source,'note');
    const cell = element('td','',tr), explanation = mark.semantic_reason || mark.reason || 'No explanation saved.';
    element('p',explanation.length > 160 ? explanation.slice(0,160)+'…' : explanation,cell);
    auditJSON(cell,'Full explanation, source values, calculations & target binding',mark);
  }
  auditJSON(target,'Exact semantic decisions & target associations',saved.semantic);
}
function renderSavedWorksheet(target, saved) {
  target.replaceChildren(); element('h2','Saved Spinoff Worksheet',target);
  const w = saved.worksheet;
  if (!w) { element('p','No saved worksheet records available. Original report text remains below.',target); return; }
  const facts=w.facts || {}, values=w.values || {}, displayed=new Set();
  element('p','Worksheet owner cash flow is a separate definition from deterministic free cash flow. Saved low/mid values use fixed capitalization assumptions; they are not forward price targets. The saved LSEG observation is historical.',target,'note');
  function factGroup(title, keys) {
    const card=auditCard(target,title);
    auditTable(card,['Input','Saved value','Unit','Period','Source','Availability'],keys.filter(key=>facts[key]).map(key=>{
      displayed.add(key);const f=facts[key];
      return [auditLabel(key),auditNumber(f.value,f.unit),f.unit || 'Not specified',auditPeriod(f),f.filing || 'Not specified',f.value==null || f.value==='' || /^not /i.test(String(f.value))?'N/A — '+(f.value || 'not available'):'Saved '+(f.classification || 'observation')];
    }));
    auditJSON(card,'Exact input values, definitions, quotes & provenance',Object.fromEntries(keys.filter(key=>facts[key]).map(key=>[key,facts[key]])));
    return card;
  }
  factGroup('1. Facts',['parent','distribution_ratio','record_date','distribution_date','first_official_close','price','market_value','index','window_end']);
  const cheap=auditCard(target,'2. Why It May Be Cheap');
  element('p',`Saved cheapness view: ${auditLabel(w.judgment?.cheapness_view || 'Not recorded')}`,cheap);
  for (const key of ['cheapness_reason','next_filing_change']) {
    const selection=w.judgment_contract?.allowed_claims?.[key]?.[w.judgment?.[key]];
    element('p',`${key === 'cheapness_reason' ? 'Saved rationale' : 'What could change the assessment'}: ${selection?.text || 'No saved selected explanation available.'}`,cheap);
  }
  auditJSON(cheap,'Exact saved judgment & permitted-claim contract',{judgment:w.judgment,contract:w.judgment_contract});
  const value=factGroup('3. Value Range',['after_tax_earnings','depreciation','capital_spending','shares_outstanding','diluted_eps','diluted_weighted_average_shares','cash_from_operations','cash_from_continuing_operations','depreciation_and_amortization','ppe_capital_spending','productive_asset_spending']);
  auditTable(value,['Saved result / assumption','Display value'],[['Owner cash flow',auditNumber(values.owner_cash_flow,values.currency)],['Low case capitalization assumption',auditNumber(values.low_rate,'fraction')],['Mid case capitalization assumption',auditNumber(values.mid_rate,'fraction')],['Low case per share',auditNumber(values.low_per_share,'USD/shares')],['Mid case per share',auditNumber(values.mid_per_share,'USD/shares')]]);
  element('p','Owner cash flow = after-tax earnings + depreciation − capital spending. Capital spending may include broader productive-asset purchases; it is not substituted into the desk’s PP&E-only free-cash-flow calculation.',value,'note');
  auditJSON(value,'Exact formulas, assumptions, full-precision results & saved comparison',values);
  factGroup('4. What the Parent Pushed Into It',['debt_raised','cash_destination','liabilities_left','parent_restrictions']);
  factGroup('5. The Parent After the Spin',['parent_after_spin']);
  factGroup('6. Insiders and Catalysts',['insider_purchases','buybacks','restrictions','catalysts']);
  const liquidity=auditCard(target,'7. Can You Buy It');element('p',w.liquidity || 'Not recorded',liquidity);
  const view=auditCard(target,'8. View and Conviction');element('strong',values.conviction || 'Not recorded',view,'audit-recommendation');
  element('p',`Saved worksheet view: ${values.view || 'Not recorded'}. The worksheet's “current price” wording refers to its saved historical observation.`,view);
  element('p',`Saved conviction rule: ${saved.worksheet_conviction_rule || 'Not recorded'}`,view,'note');
  auditJSON(view,'Exact view, conviction & deciding comparison',values);
  const unknown=auditCard(target,'9. Not Known');
  for (const entry of w.not_known || []) element('p',`${auditLabel(entry)}: N/A (not known)`,unknown);
  if (!(w.not_known || []).length) element('p','No entries in the saved Not Known list.',unknown);
  for (const entry of w.limitations || []) element('p',String(entry),unknown);
  const remaining=Object.keys(facts).filter(key=>!displayed.has(key));if (remaining.length) factGroup('Additional saved worksheet inputs',remaining);
  auditJSON(target,'Complete saved worksheet JSON — formulas, hashes, inputs & provenance',w);
}
function renderSavedAppendix(target, saved) {
  target.replaceChildren();element('h2','Technical audit appendix',target);
  element('p','Read structured saved records below. Exact Markdown, original comment markers and unchanged JSON downloads remain available separately.',target,'note');
  renderSavedMetrics(target,saved);
  const checks=element('details','',target,'audit-code');element('summary',`Verification records (${(saved.marks || []).length} saved marks)`,checks);renderSavedChecks(checks,saved);
  const analyst=element('details','',target,'audit-code');element('summary','Analyst sections, recommendation, sources & consolidated limitations',analyst);const analysis=element('div','',analyst);renderSavedAnalyst(analysis,saved);
  const worksheet=element('details','',target,'audit-code');element('summary','Spinoff Worksheet — facts, valuation, conviction & unknowns',worksheet);const content=element('div','',worksheet);renderSavedWorksheet(content,saved);
  const sources=auditCard(target,'Source documents');
  for (const source of Object.values(saved.catalog.sources || {})) auditSource(sources,source);
  auditJSON(target,'Complete saved evidence IDs, source hashes & records',saved.catalog);
}
for (const [index, name] of reportTabs.entries()) {
  $(`tab-${name}`).addEventListener('click', () => selectReport(name));
  $(`tab-${name}`).addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const visible = reportTabs.filter(tab => !$(`tab-${tab}`).hidden);
    const position = visible.indexOf(name);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? visible.length - 1 : (position + (event.key === 'ArrowRight' ? 1 : -1) + visible.length) % visible.length;
    selectReport(visible[next]); $(`tab-${visible[next]}`).focus();
  });
}

// Used only by Technical Appendix and Original Artifacts. Build DOM nodes from
// untrusted strings; never interpret HTML or turn arbitrary schemes into links.
function auditSourceURL(value) {
  if (!/^https?:\/\//i.test(value) || /[\u0000-\u0020\u007f]/.test(value)) return null;
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) && url.hostname && !url.username && !url.password ? value : null;
  } catch (_exc) { return null; }
}

function auditInline(parent, text) {
  const tokens = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\(([^\s]+?)\)|https?:\/\/[^\s<>"`]+/gi;
  let offset = 0;
  for (const match of text.matchAll(tokens)) {
    element('span', text.slice(offset, match.index), parent);
    if (match[1] !== undefined) element('code', match[1], parent);
    else if (match[2] !== undefined) element('strong', match[2], parent);
    else {
      let destination = match[4] || match[0], suffix = '';
      if (!match[4]) {
        while (/[.,;:!?]$/.test(destination) || (destination.endsWith(')') && (destination.match(/\)/g) || []).length > (destination.match(/\(/g) || []).length)) {
          suffix = destination.slice(-1) + suffix; destination = destination.slice(0, -1);
        }
      }
      const safe = auditSourceURL(destination);
      if (safe) {
        const link = element('a', match[3] || destination, parent);
        link.href = safe; link.target = '_blank'; link.rel = 'noopener noreferrer';
        element('span', suffix, parent);
      } else element('span', match[0], parent);
    }
    offset = match.index + match[0].length;
  }
  element('span', text.slice(offset), parent);
}

function renderAuditMarkdown(target, markdown) {
  target.replaceChildren();
  const lines = String(markdown || '').replace(/<!--[\s\S]*?-->/g, '').replace(/\r\n?/g, '\n').split('\n');
  const isTableRow = line => /^\s*\|.*\|\s*$/.test(line || '');
  const cells = line => line.trim().slice(1, -1).split(/(?<!\\)\|/).map(value => value.trim().replace(/\\\|/g, '|'));
  const tableStart = i => isTableRow(lines[i]) && /^\s*\|(?:\s*:?-+:?\s*\|)+\s*$/.test(lines[i + 1] || '');
  const inline = (tag, text, parent) => { const node = element(tag, '', parent); auditInline(node, text); return node; };
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const fence = line.match(/^\s*(`{3,}|~{3,})([^\s]*)\s*$/);
    if (fence) {
      const content = []; i++;
      while (i < lines.length && !new RegExp(`^\\s*${fence[1][0]}{${fence[1].length},}\\s*$`).test(lines[i])) content.push(lines[i++]);
      const details = element('details', '', target, 'audit-code');
      element('summary', `Saved ${fence[2] || 'technical'} details (${content.length} lines)`, details);
      element('pre', content.join('\n'), details);
      if (i < lines.length) i++;
      continue;
    }
    const heading = line.match(/^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$/);
    if (heading) { inline(`h${Math.min(heading[1].length + 1, 6)}`, heading[2], target); i++; continue; }
    if (tableStart(i)) {
      const headers = cells(line), rows = []; i += 2;
      while (i < lines.length && isTableRow(lines[i])) rows.push(cells(lines[i++]));
      let parent = target;
      if (rows.length > 12 && headers.some(value => /^mark$/i.test(value))) {
        parent = element('details', '', target, 'audit-checks');
        element('summary', `Detailed verification checks (${rows.length} rows)`, parent);
      }
      const wrapper = element('div', '', parent, 'audit-table-scroll');
      attr(wrapper, 'role', 'region'); attr(wrapper, 'aria-label', 'Saved evidence table; scroll horizontally for all columns'); attr(wrapper, 'tabindex', 0);
      const table = element('table', '', wrapper);
      const head = element('tr', '', element('thead', '', table));
      headers.forEach(value => attr(inline('th', value, head), 'scope', 'col'));
      const body = element('tbody', '', table);
      for (const row of rows) {
        const tr = element('tr', '', body); row.forEach(value => inline('td', value, tr));
      }
      continue;
    }
    if (/^\s*(?:[-*_]\s*){3,}$/.test(line)) { element('hr', '', target); i++; continue; }
    const list = line.match(/^\s*(?:([-+*])|(\d+)\.)\s+(.+)$/);
    if (list) {
      const ordered = list[2] !== undefined;
      const node = element(ordered ? 'ol' : 'ul', '', target);
      if (ordered) attr(node, 'start', list[2]);
      while (i < lines.length) {
        const item = lines[i].match(ordered ? /^\s*\d+\.\s+(.+)$/ : /^\s*[-+*]\s+(.+)$/);
        if (!item) break;
        inline('li', item[1], node); i++;
      }
      continue;
    }
    const paragraph = [line]; i++;
    while (i < lines.length && lines[i].trim() && !/^\s*(?:#{1,6}\s|`{3,}|~{3,}|[-+*]\s|\d+\.\s)/.test(lines[i]) && !tableStart(i)) paragraph.push(lines[i++]);
    inline('p', paragraph.join('\n'), target);
  }
}

// Narrow Markdown presentation for diagnostic artifacts. Every source/model
// string is textContent; HTML, scripts and remote media are never interpreted.
function renderDiagnostic(target, markdown, sections = []) {
  target.replaceChildren();
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n');
  const cells = line => line.split(/(?<!\\)\|/).slice(1, -1).map(x => x.trim().replace(/\\\|/g, '|'));
  let readingParent = target;
  const reportSections = {'Company Overview':'Company Overview', 'Market Positioning':'Market Positioning and Growth Outlook', 'Valuation':'Valuation Insights', 'Future Developments':'Future Developments', 'Investment Recommendation':'Investment Recommendation'};
  const sectionNav = target === $('executive-document') ? element('nav', '', target, 'section-navigation') : null;
  if (sectionNav) attr(sectionNav, 'aria-label', 'Full analysis report sections');
  const append = (tag, text, parent = readingParent) => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (['p', 'td', 'th'].includes(tag)) {
      const tokens = [...text.matchAll(/\*\*([^*]+)\*\*|`([^`]+)`/g)];
      if (tokens.length) {
        node.textContent = '';
        let offset = 0;
        for (const token of tokens) {
          const prefix = document.createElement('span');
          prefix.textContent = text.slice(offset, token.index);
          node.append(prefix);
          const emphasis = document.createElement(token[1] === undefined ? 'code' : 'strong');
          emphasis.textContent = token[1] === undefined ? token[2] : token[1];
          node.append(emphasis);
          offset = token.index + token[0].length;
        }
        const suffix = document.createElement('span');
        suffix.textContent = text.slice(offset);
        node.append(suffix);
      }
    }
    parent.append(node);
    return node;
  };
  for (let i = 0; i < lines.length; i++) {
    if (/^<!--.*-->$/.test(lines[i])) continue;
    const fence = lines[i].match(/^(`{3,})(?:[A-Za-z0-9_-]+)?$/);
    if (fence) {
      const content = [];
      while (++i < lines.length && lines[i] !== fence[1]) content.push(lines[i]);
      append('pre', content.join('\n'));
      continue;
    }
    const heading = lines[i].match(/^(#{1,6}) (.*)$/);
    if (heading) {
      if (heading[1].length <= 2) readingParent = target;
      if (target === $('diagnostic-report') && heading[1] === '##' && heading[2] === 'Errors & Limitations') {
        readingParent = element('details', '', target, 'review-details');
        element('summary', 'All original review findings and correction details', readingParent);
        continue;
      }
      const title = append(`h${Math.min(heading[1].length + 1, 6)}`, heading[2]);
      if (sectionNav && reportSections[heading[2]]) {
        title.id = `report-section-${heading[2].toLowerCase().replace(/[^a-z]+/g, '-')}`;
        const link = element('a', reportSections[heading[2]], sectionNav); link.href = `#${title.id}`;
      }
      if (target === $('diagnostic-report') && heading[2].startsWith('Draft text: ')) {
        const name = heading[2].slice('Draft text: '.length);
        sectionBadge(title, sections.find(item => item.section === name));
      }
      continue;
    }
    if (lines[i].startsWith('| ') && /^\|(?:\s*:?-+:?\s*\|)+$/.test(lines[i + 1] || '')) {
      const wrapper = append('div', '');
      wrapper.className = 'diagnostic-table';
      const table = append('table', '', wrapper);
      const head = append('tr', '', append('thead', '', table));
      cells(lines[i]).forEach(text => append('th', text, head));
      const body = append('tbody', '', table);
      i += 2;
      for (; i < lines.length && lines[i].startsWith('| '); i++) {
        const row = append('tr', '', body);
        cells(lines[i]).forEach(text => append('td', text, row));
      }
      i--;
      continue;
    }
    if (lines[i].trim()) append('p', lines[i]);
  }
}

async function poll(id) {
  if (activePoll) return;
  activePoll = true;
  try {
    while (true) {
      const job = await api(`/api/runs/${id}`);
      render(job);
      if (job.status !== 'running') break;
      await new Promise(resolve => setTimeout(resolve, 800));
    }
  } catch (_exc) {
    showError('The progress connection stopped. The local run may still be active; reload to reconnect.');
    $('run-button').disabled = true;
  } finally {
    activePoll = false;
  }
}

$('run-form').addEventListener('submit', async event => {
  event.preventDefault();
  $('error').hidden = true;
  resetReports();
  $('diagnostic-reports').hidden = true;
  diagnosticText = '';
  verifiedText = '';
  $('verified-report').textContent = '';
  $('desk-report').textContent = '';
  $('stages').replaceChildren();
  $('run-button').disabled = true;
  const payload = {ticker: $('ticker').value, mode: $('mode').value};
  try {
    const response = await api('/api/runs', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Run-Token': token},
      body: JSON.stringify(payload)
    });
    poll(response.id);
  } catch (exc) {
    showError(exc.message);
    $('run-button').disabled = false;
  }
});

$('download-verified').addEventListener('click', () => {
  if (!verifiedText) return;
  const url = URL.createObjectURL(new Blob([verifiedText], {type: 'text/markdown;charset=utf-8'}));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = 'verified_report.md';
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

$('download-diagnostic').addEventListener('click', () => {
  if (!diagnosticText) return;
  const url = URL.createObjectURL(new Blob([diagnosticText], {type: 'text/markdown;charset=utf-8'}));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = 'review_required_report.md';
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

// The run workspace is the default; the library is an explicit secondary view.
$('nav-new').addEventListener('click', () => {
  $('library-workspace').hidden = true;
  attr($('nav-new'), 'aria-current', 'page');
  attr($('nav-library'), 'aria-current', 'false');
});
$('nav-library').addEventListener('click', () => {
  $('library-workspace').hidden = false;
  attr($('nav-library'), 'aria-current', 'page');
  attr($('nav-new'), 'aria-current', 'false');
});

$('open-saved').addEventListener('click', async () => {
  const id = $('saved-report').value;
  if (!id || activePoll || $('open-saved').disabled) return;
  $('error').hidden = true;
  await loadReports(id, 'saved-reports');
});

(async () => {
  try {
    const session = await api('/api/session');
    token = session.token;
    $('run-button').disabled = false;
    if (session.run) {
      render(session.run);
      if (session.run.status === 'running') poll(session.run.id);
    }
    async function loadSavedLibrary(includeArchived) {
      const saved = await api(`/api/saved-reports${includeArchived ? '?include_archived=true' : ''}`);
      const select = $('saved-report');
      const previous = select.value;
      select.replaceChildren();
      const placeholder = document.createElement('option'); placeholder.value = '';
      placeholder.textContent = 'Select a saved report'; select.append(placeholder);
      const list = $('library-list'); list.replaceChildren();
      for (const report of saved.reports || []) {
      const option = document.createElement('option');
      option.value = report.id;
      const group = report.revised_draft
        ? 'AI-assisted Revised Report'
        : report.archived
        ? 'Archived run'
        : report.status === 'completed'
          ? (report.human_reviewed ? 'Human-reviewed completed report' : 'Autonomous completed report')
          : 'Review required';
      option.textContent = `${group}: ${report.name} · ${statusView(report.status).label}`;
      option.title = `Underlying saved status: ${report.status}`;
      select.append(option);
      const row = element('div', '', list, 'library-row');
      element('strong', report.ticker || report.name, row);
      element('span', `${report.name} · ${statusView(report.status).label}`, row, 'note');
      const open = element('button', 'Open report', row, 'library-open'); open.type = 'button';
      open.addEventListener('click', () => { if (!activePoll && !$('open-saved').disabled) { select.value = report.id; loadReports(report.id, 'saved-reports'); } });
      }
      if (Array.from(select.children).some(option => option.value === previous)) select.value = previous;
    }
    $('show-archived-runs')?.addEventListener('change', event => {
      loadSavedLibrary(event.target.checked).catch(() => showError('Saved report list is unavailable.'));
    });
    await loadSavedLibrary(false);
  } catch (_exc) {
    showError('Cannot connect to the local One Desk server. Start it from the repository root and reload.');
  }
})();
