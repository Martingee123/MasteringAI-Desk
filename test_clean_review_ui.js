// Real saved review contracts in an inert DOM. No sockets or workflow execution.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
require('node:net').connect = require('node:net').createConnection = () => {throw Error('Networking blocked');};
const nodes = new Map();
function node(tag = 'div') {
  return {tag, children:[], attrs:{}, listeners:{}, hidden:false, _text:'',
    get textContent() {return this._text + this.children.map(x=>x.textContent).join('');},
    set textContent(value) {this._text=String(value); this.children=[];},
    append(child) {this.children.push(child);}, replaceChildren() {this.children=[];this._text='';},
    setAttribute(k,v) {this.attrs[k]=String(v);}, addEventListener(k,v) {this.listeners[k]=v;}, focus() {this.focused=true;}};
}
global.document = {createElement:node, getElementById(id) {if(!nodes.has(id)) nodes.set(id,node());return nodes.get(id);}};
global.fetch = async url => ({ok:true,json:async()=> url==='/api/session'?{token:'fictional'}:{reports:[]}});
vm.runInThisContext(fs.readFileSync('ui/app.js','utf8'));
const walk = n => [n,...n.children.flatMap(walk)];
const root = 'runs/desk/VEEV_2026-12-05_13-28-39_003917/';
const final = JSON.parse(fs.readFileSync(root+'review_final.json','utf8'));
const sections = Object.entries(final.checks).map(([section,c])=>({section,...c}));
const findings = sections.flatMap(c=>c.issues.map(explanation=>({section:c.section,explanation,blocking:true})));
const data = {status:'REVIEW_REQUIRED',qualitative_sections:sections,analysis_notices:[...findings,
  {section:'Valuation',field:'FCF',explanation:'Aligned CapEx unavailable; N/A is not zero.',blocking:false}]};
renderDashboard(data);
const dashboard = nodes.get('dashboard');
assert.equal(walk(dashboard).filter(n=>n.className==='section-status unapproved').length,4);
assert.equal(walk(dashboard).filter(n=>n.className==='section-status approved').length,1);
assert.ok(!dashboard.textContent.includes('Requires Analysis'));
for (const f of findings) assert.ok(dashboard.textContent.includes(f.explanation));
const details = walk(dashboard).filter(n=>n.className==='review-details');
assert.ok(details.every(n=>!n.open));
assert.ok(walk(dashboard).some(n=>n.className==='review-details limitations-summary'));
renderReviewVerification(document.getElementById('verification-document'),data);
for(const f of findings) assert.ok(nodes.get('verification-document').textContent.includes(f.explanation));
const report = fs.readFileSync(root+'review_required_report.md','utf8');
renderDiagnostic(document.getElementById('diagnostic-report'),report,sections);
assert.equal(walk(nodes.get('diagnostic-report')).filter(n=>n.className?.startsWith('section-status')).length,5);
assert.equal(walk(nodes.get('diagnostic-report')).filter(n=>/^Finding \d+$/.test(n.textContent)).length,8);
assert.ok(nodes.get('diagnostic-report').textContent.includes('more than 1,500 customers'));
assert.ok(walk(nodes.get('diagnostic-report')).filter(n=>n.tag==='details').every(n=>!n.open));
const safe = node(); sectionBadge(safe); sectionBadge(safe,{disposition:'UNAPPROVED',passed:false});
assert.equal(safe.textContent,'Not evaluatedReview required');
for (const [status,blocked,label,execution] of [
  ['completed',false,'COMPLETED','Completed'],['review_required',false,'Analysis completed — Review required','Completed'],
  ['failed',true,'Analysis completed — Review required','Completed'],['failed',false,'FAILED','Technical execution failure']]) {
  assert.equal(statusView(status,blocked).label,label);assert.equal(statusView(status,blocked).execution,execution);
}
const malicious = node(); findingDetails(malicious,[{explanation:'<script>evil()</script> javascript:evil()'}],'Findings');
assert.ok(malicious.textContent.includes('<script>evil()</script>'));
assert.ok(!walk(malicious).some(n=>['script','a','img'].includes(n.tag)));
// Native details provide Enter/Space disclosure; tab keyboard routing skips unavailable tabs.
for(const tab of reportTabs) nodes.get('tab-'+tab).hidden=tab!=='verification';
nodes.get('tab-verification').listeners.keydown({key:'ArrowRight',preventDefault(){}});
assert.equal(nodes.get('tab-verification').attrs['aria-selected'],'true');
assert.equal(nodes.get('tab-verification').focused,true);
assert.match(fs.readFileSync('ui/style.css','utf8'), /@media\(max-width:650px\).*section-review-heading[\s\S]*flex-wrap:wrap/);
assert.match(fs.readFileSync('ui/style.css','utf8'), /summary:focus-visible/);
console.log('Clean review viewer: saved 5 sections / 8 findings, exact statuses, raw preservation, terminal mapping, safe DOM, keyboard and responsive layout passed.');
