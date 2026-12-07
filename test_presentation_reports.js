// Inert DOM integration: no browser, sockets, or provider requests.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const net = require('node:net');
net.connect = net.createConnection = () => { throw Error('Networking blocked'); };
const nodes = new Map();
function element(tag = 'div') {
  return {tag, hidden:true, children:[], listeners:{}, _text:'',
    get textContent() { return this._text + this.children.map(x => x.textContent).join(''); },
    set textContent(v) { this._text = v; this.children = []; },
    addEventListener(k, v) { this.listeners[k] = v; },
    replaceChildren() { this._text = ''; this.children = []; },
    append(v) { this.children.push(v); }, click() {}};
}
global.document = {getElementById(id) { if (!nodes.has(id)) nodes.set(id, element()); return nodes.get(id); }, createElement:element};
const dashboard = {company:'Fictional <script>issuer</script>', ticker:'FICT', recommendation:'Hold',
  annual_period:'2025-01-01 to 2025-12-31', deciding_evidence_id:'subject.pe',
  filing:{accession:'0000000042-26-000001', accepted:'2026-02-01 17:00:00', timezone:'America/New_York'},
  indicators:[{label:'Annual revenue', value:'USD 120.00m'}],
  financial_health:[{label:'Quick Ratio', value:'N/A', previous:'N/A', period:'period unavailable'}],
  price:{currency:'USD', price:'13', instrument:'FICT.O', observed_at:'2026-02-01T16:00:00-05:00',
    field:'TR.ClosePrice(Adjusted=0)', adjustment:'unadjusted'}, verification:'5/5 qualitative · semantic and numeric passed'};
let diagnostic = false;
global.fetch = async url => ({ok:true, json:async () => {
  if (url === '/api/session') return {token:'fictional'};
  if (url === '/api/saved-reports') return {reports:[]};
  if (url.endsWith('/presentation')) return {status:'COMPLETED', dashboard,
    executive_report:'# Fictional report\n\n## Financial Health\n\nUSD 120.00m\n<!-- pagebreak -->\n<!-- charts:annual -->\nSource [10-K.txt, line 42].',
    verification_report:'# Verification\n\n5/5 sections',
    downloads:['executive_report.pdf', 'verification_report.pdf', 'technical_appendix.md', 'presentation_manifest.json']};
  return diagnostic ? {status:'REVIEW_REQUIRED', diagnostic_report:'# REVIEW_REQUIRED\n\nUNAPPROVED Buy'}
    : {verified_report:'Original unchanged verified text', desk_report:'Original desk report'};
}});
vm.runInThisContext(fs.readFileSync('ui/app.js', 'utf8'));
(async () => {
  await loadReports('a'.repeat(32), 'saved-reports');
  assert.equal(nodes.get('reports').hidden, false);
  assert.equal(nodes.get('dashboard').hidden, false);
  assert.ok(nodes.get('dashboard').textContent.includes(dashboard.company)); // text, never interpreted markup
  assert.ok(nodes.get('dashboard').textContent.includes('0000000042-26-000001'));
  assert.ok(nodes.get('executive-document').textContent.includes('[10-K.txt, line 42]'));
  assert.ok(!nodes.get('executive-document').textContent.includes('pagebreak'));
  assert.ok(!nodes.get('executive-document').textContent.includes('charts:annual'));
  assert.equal(nodes.get('verified-report').textContent, 'Original unchanged verified text');
  const links = nodes.get('report-downloads').children;
  assert.equal(links.length, 4);
  assert.ok(links.every(x => x.href.startsWith('/api/saved-reports/') && x.download));
  assert.equal(links[0].download, 'executive_report.pdf');
  diagnostic = true;
  await loadReports('b'.repeat(32), 'saved-reports');
  assert.equal(nodes.get('reports').hidden, true);
  assert.equal(nodes.get('dashboard').hidden, true);
  assert.equal(nodes.get('report-downloads').children.length, 0);
  assert.equal(nodes.get('diagnostic-reports').hidden, false);
  assert.ok(nodes.get('diagnostic-report').textContent.includes('UNAPPROVED Buy'));
  console.log('Presentation GUI contracts passed (offline).');
})().catch(error => { console.error(error); process.exitCode = 1; });
