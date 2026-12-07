'use strict';
// Production frontend and exact saved VEEV/NVDA contracts. No network calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const cp = require('node:child_process');
const net = require('node:net');
net.connect = net.createConnection = () => { throw Error('Networking blocked'); };
const nodes = new Map();
function element(tag = 'div') {
  return {tag,hidden:true,disabled:false,children:[],listeners:{},attrs:{},_text:'',
    get textContent() { return this._text + this.children.map(n => n.textContent).join(''); },
    set textContent(value) { this._text=String(value); this.children=[]; },
    append(value) { this.children.push(value); }, replaceChildren() { this.children=[]; this._text=''; },
    setAttribute(key,value) { this.attrs[key]=String(value); },
    addEventListener(key,value) { this.listeners[key]=value; }, focus() {}};
}
const node = id => { if (!nodes.has(id)) nodes.set(id,element()); return nodes.get(id); };
global.document = {getElementById:node,createElement:element};
let fixture, paused, fail = false;
const requests=[];
global.fetch = async url => {
  requests.push(url);
  if (url === '/api/session') return {ok:true,json:async()=>({token:'fictional'})};
  if (url === '/api/saved-reports') return {ok:true,json:async()=>({reports:[]})};
  if (url.endsWith('/report') && paused) await paused;
  return {ok:!fail,json:async()=> fail ? {error:'Saved evidence validation failed.'} :
    url.endsWith('/presentation_data.json') ? fixture.data :
    url.endsWith('/presentation') ? fixture.presentation : fixture.report,
    text:async()=>fixture.appendix};
};
vm.runInThisContext(fs.readFileSync('ui/app.js','utf8'));
function readFixture(run, edition) {
  const read = name => fs.readFileSync(name,'utf8');
  const data=JSON.parse(read(edition+'/presentation_data.json'));
  const dashboard=JSON.parse(cp.execFileSync('python',['-B','-c',
    "import json,sys; from dashboard_views import dashboard_data; print(json.dumps(dashboard_data(json.loads(sys.stdin.read())['saved'])))"],
    {input:JSON.stringify(data),encoding:'utf8'}));
  return {data,appendix:read(edition+'/technical_appendix.md'),
    report:{verified_report:read(run+'/verified_report.md'),desk_report:read(run+'/desk_report.md')},
    presentation:{status:'COMPLETED',dashboard,executive_report:read(edition+'/executive_report.md'),
      verification_report:read(edition+'/verification_report.md'),downloads:Object.keys(JSON.parse(read(edition+'/presentation_manifest.json')).files)}};
}
(async()=>{
  for (const [run,edition,key] of [
    ['VEEV_completion_candidate_20261204T202624Z','VEEV_completion_candidate_20261204T202624Z_7bab52376356','09cf426a35fadd8174c02570b8f39b42'],
    ['NVDA_2026-12-03_12-40-51_629123','NVDA_2026-12-03_12-40-51_629123_75cc84be388e','054c69501de066d9539459e17ce4c222']]) {
    fixture=readFixture('runs/desk/'+run,'presentations/'+edition);
    let resume; paused=new Promise(resolve=>{resume=resolve;});
    node('saved-report').value=key;
    const pending=node('open-saved').listeners.click();
    assert.equal(node('open-saved').disabled,true,'Saved selection must show busy state during real validation latency');
    assert.match(node('open-saved').textContent,/Loading/);
    assert.match(node('current-stage').textContent,/Validating saved/);
    const count=requests.length;
    await node('open-saved').listeners.click();
    assert.equal(requests.length,count,'A duplicate click must not supersede the pending saved selection');
    resume();paused=null;await pending;
    assert.equal(node('open-saved').disabled,false);
    assert.equal(node('reports').hidden,false);
    assert.equal(node('dashboard').hidden,false);
    assert.equal(node('executive-document').textContent.includes('Executive'),true);
    assert.equal(node('verification-document').textContent.includes('Verification'),true);
    for (const tab of ['executive','verification','appendix','original']) {
      await selectReport(tab);
      assert.equal(node('panel-'+tab).hidden,false);
    }
    assert.match(node('appendix-status').textContent,/Full precision/);
    assert.match(node('original-audit-status').textContent,/Structured saved JSON view/);
    assert.equal(node('verified-report').textContent,fixture.report.verified_report);
    assert.equal(node('desk-report').textContent,fixture.report.desk_report);
    for (const name of ['executive_report.pdf','verification_report.pdf']) {
      assert.ok(node('report-downloads').children.some(link=>link.href.endsWith('/downloads/'+name)));
    }
  }
  fail=true;await loadReports('a'.repeat(32),'saved-reports');
  assert.equal(node('open-saved').disabled,false,'Validation errors must release the button');
  assert.match(node('error').textContent,/Saved evidence validation failed/);
  assert.equal(node('reports').hidden,true);
  assert.ok(requests.every(url=>url.startsWith('/api/')));
  console.log('Saved VEEV/NVDA selection, loading, dashboard, four tabs, raw text, PDF links and error release passed offline.');
})().catch(error=>{console.error(error);process.exitCode=1;});
