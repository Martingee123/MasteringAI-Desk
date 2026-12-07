// Inert browser fixture: no server, sockets, or real workflow.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const net = require('node:net');
net.connect = net.createConnection = () => { throw Error('External networking blocked'); };
const nodes = new Map();
const downloads = [];
const text = '# FIC — REVIEW_REQUIRED\nUNAPPROVED draft: Buy';
function element(tag = 'div') {
  return {tag, hidden: true, _text: '', children: [], listeners: {},
    get textContent() { return this._text + this.children.map(x => x.textContent).join(''); },
    set textContent(value) { this._text = value; this.children = []; },
    addEventListener(event, callback) { this.listeners[event] = callback; },
    replaceChildren() { this._text = ''; this.children = []; },
    append(node) { this.children.push(node); }, click() { downloads.push(this.download); }};
}
global.document = {
  getElementById(id) { if (!nodes.has(id)) nodes.set(id, element()); return nodes.get(id); },
  createElement: element,
};
global.fetch = async url => ({ok: true, json: async () => url === '/api/session'
  ? {token: 'fictional'} : {status: 'REVIEW_REQUIRED', diagnostic_report: text}});
global.setTimeout = callback => { callback(); return 1; };
vm.runInThisContext(fs.readFileSync(path.join(__dirname, 'ui/app.js'), 'utf8'));
(async () => {
  render({id: 'fictional', status: 'review_required', report_available: true, stages: []});
  await loadReports('fictional');
  assert.equal(nodes.get('status').textContent, 'Analysis completed — Review required');
  assert.match(nodes.get('status').title, /review_required/);
  assert.equal(nodes.get('diagnostic-reports').hidden, false);
  assert.equal(nodes.get('reports').hidden, true);
  assert.ok(nodes.get('diagnostic-report').textContent.includes('UNAPPROVED draft: Buy'));
  nodes.get('download-diagnostic').listeners.click();
  assert.deepEqual(downloads, ['review_required_report.md']);
  const target = element();
  const claim = '<img src="https://example.invalid" onerror="steal()">';
  renderDiagnostic(target, '# Summary\n\n| Value | Period |\n|---|---|\n| 10.00% | Annual |\n\n```text\n' + claim + '\n```');
  assert.deepEqual(target.children.map(x => x.tag), ['h2', 'div', 'pre']);
  assert.equal(target.children[2].textContent, claim);
  assert.equal(target.children[1].children[0].tag, 'table');
  nodes.get('download-verified').listeners.click();
  assert.deepEqual(downloads, ['review_required_report.md']);
  render({status: 'failed', error: 'Sanitized failure', stages: []});
  assert.equal(nodes.get('diagnostic-reports').hidden, true);
})().catch(error => { console.error(error); process.exitCode = 1; });
