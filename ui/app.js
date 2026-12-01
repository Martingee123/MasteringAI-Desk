'use strict';
const $ = id => document.getElementById(id);
let token = '';
let activePoll = false;
let verifiedText = '';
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
  $('run-button').disabled = !token || job.status === 'running';
  $('status').textContent = job.status[0].toUpperCase() + job.status.slice(1);
  $('status').className = `status ${job.status}`;
  $('elapsed').textContent = Number(job.elapsed_seconds || 0).toFixed(1);
  $('stage-elapsed').textContent = job.stage
    ? `· ${job.stage}: ${Number(job.stage_elapsed_seconds || 0).toFixed(1)}s` : '';
  $('current-stage').textContent = job.stage
    ? `Running: ${job.stage}`
    : job.status === 'completed' ? 'All One Desk stages completed and reports passed saved-evidence validation.'
    : job.status === 'failed' ? 'The run stopped before a validated final report was available.'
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

  if (job.status === 'failed') {
    $('reports').hidden = true;
    showError(job.error || 'One Desk did not complete.');
  } else if (job.status === 'completed' && job.report_available) {
    $('error').hidden = true;
    loadReports(job.id);
  }
}

async function loadReports(id) {
  try {
    const reports = await api(`/api/runs/${id}/report`);
    verifiedText = reports.verified_report;
    $('verified-report').textContent = reports.verified_report;
    $('desk-report').textContent = reports.desk_report;
    $('reports').hidden = false;
  } catch (exc) {
    $('reports').hidden = true;
    showError(exc.message);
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
  $('reports').hidden = true;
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

(async () => {
  try {
    const session = await api('/api/session');
    token = session.token;
    $('run-button').disabled = false;
    if (session.run) {
      render(session.run);
      if (session.run.status === 'running') poll(session.run.id);
    }
  } catch (_exc) {
    showError('Cannot connect to the local One Desk server. Start it from the repository root and reload.');
  }
})();
