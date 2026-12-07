// Inert DOM exercises production UI code. All transport is local fixtures.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const net = require('node:net');
net.connect = net.createConnection = () => { throw Error('Networking blocked'); };
const nodes = new Map();
function element(tag = 'div') {
  return {tag, hidden:true, children:[], listeners:{}, attrs:{}, _text:'',
    get textContent() { return this._text + this.children.map(x => x.textContent).join(''); },
    get selectedOptions() { return this.children.filter(x => x.selected); },
    set textContent(v) { this._text = String(v); this.children = []; },
    addEventListener(k,v) { this.listeners[k] = v; },
    replaceChildren() { this._text = ''; this.children = []; }, append(v) { this.children.push(v); },
    setAttribute(k,v) { this.attrs[k] = String(v); }, focus() {}, click() { return this.listeners.click?.(); }
  };
}
global.document = {getElementById(id) { if (!nodes.has(id)) nodes.set(id,element()); return nodes.get(id); },createElement:element};
const children = node => [node,...node.children.flatMap(children)];
const source = {company:'Fictional <img src=x onerror=alert(1)>',ticker:'FICT',status:'COMPLETED',
  recommendation:'Hold',thesis:'Saved judgment <script>unsafe</script>',
  filing:{accession:'fictional-accession'},filing_display:'01 Feb 2026 · 17:00 EST',
  indicators:[{label:'Annual revenue',value:'USD 120.00m',period:'2025 annual',unit:'USD'},
    ...['Revenue growth','Operating margin','Annual-EPS P/E','Historical LSEG close'].map(label=>({label,value:'N/A'}))],
  financial_health:['Current ratio','Quick ratio','Operating margin','Debt / equity','Interest coverage'].map(label=>({label,value:'N/A',previous:'N/A',definition:'Fictional definition'})),
  charts:{annual:[{title:'Annual revenue',unit:'USD billions',divisor:1e9,series:[
    {value:100e6,label:'2024-12-31',period:{start:'2024-01-01',end:'2024-12-31'},source:'facts.json: prior'},
    {value:120e6,label:'2025-12-31',period:{start:'2025-01-01',end:'2025-12-31'},source:'facts.json: current'}]}],health:[]},
  price:{currency:'USD',price:'13',instrument:'FICT.O',observed_at:'2026-02-01T16:00:00-05:00',field:'TR.ClosePrice(Adjusted=0)',adjustment:'unadjusted'},
  verification_details:[{label:'Qualitative sections',value:'5/5 passed',detail:'Separate from independent verification'},
    {label:'Independent verification marks',value:'9/9 correct'},{label:'Semantic decisions',value:'2/2 supported'},
    {label:'Worksheet',value:'Completed'},{label:'Numeric Hook',value:'Completed'}],
  qualitative_sections:[{section:'Overview',disposition:'APPROVED'}]};
let state = 'completed', rejectPresentation = false, pending = null, correctionPost = null;
const requests = [];
global.fetch = async (url,options={}) => {
  requests.push(url);
  if (url === '/api/session') return {ok:true,json:async()=>({token:'fictional'})};
  if (url === '/api/saved-reports' || url === '/api/saved-reports?include_archived=true') return {ok:true,json:async()=>({reports:[]})};
  if (url.endsWith('/correction-candidate')) {
    correctionPost=JSON.parse(options.body);
    return {ok:true,json:async()=>({candidate:'runs/desk/FICT_human_candidate',status:'REVIEW_REQUIRED',approval:'NOT_ESTABLISHED',revalidation_budget:{total_estimated_calls:4,qualitative_review_calls:1,semantic_verifier_calls:2,worksheet_calls:1},next_step:'No API was called.'})};
  }
  if (url.endsWith('/correction')) return {ok:true,json:async()=>({units:[{
    unit_id:'section:Research Analyst:Overview:0',role:'Research Analyst',label:'Overview — claim 1',kind:'claim',
    value:{text:'Original claim.',evidence_ids:['evidence.1']},evidence:[{id:'evidence.1',excerpt:'Fictional source line.'}],findings:['Unsupported wording.']
  }]})};
  if (url.endsWith('/technical_appendix.md')) return {ok:true,text:async()=> '# Technical appendix\n\n```json\n{"original":"<script>"}\n```\n[10-K.txt, line 42]'};
  if (url.endsWith('/presentation')) {
    if (pending) await pending;
    return {ok:!rejectPresentation,json:async()=> rejectPresentation ? {error:'Hash validation failed.'} : {
      status:'COMPLETED',dashboard:source,executive_report:'# Executive\n\nSaved <script>claim</script>',
      verification_report:'# Verification\n\nIndependent marks',downloads:['executive_report.pdf','verification_report.pdf','presentation_data.json','technical_appendix.md']}};
  }
  if (url.endsWith('/dashboard')) return {ok:true,json:async()=>({...source,status:'REVIEW_REQUIRED',recommendation:'Buy',thesis:'UNSUPPORTED FORECAST',verification_details:[]})};
  return {ok:true,json:async()=> state === 'review' ? {status:'REVIEW_REQUIRED',diagnostic_report:'# REVIEW_REQUIRED\n\nUNAPPROVED Buy'} : {verified_report:'Original verified text',desk_report:'Original final report'}};
};
vm.runInThisContext(fs.readFileSync('ui/app.js','utf8'));
(async()=>{
  await loadReports('a'.repeat(32),'saved-reports');
  const dashboard = nodes.get('dashboard');
  assert.equal(dashboard.hidden,false);
  assert.match(dashboard.textContent,/SAVED ADVISOR JUDGMENTHold/);
  assert.match(dashboard.textContent,/Not a live market quote/);
  assert.match(dashboard.textContent,/Annual-EPS P\/E/);
  assert.equal(children(dashboard).filter(x=>x.className==='metric-card').length,5);
  assert.equal(children(dashboard).filter(x=>x.className==='verification-card').length,5);
  assert.equal(children(dashboard).filter(x=>x.tag==='meter').length,2);
  const meters = children(dashboard).filter(x=>x.tag==='meter');
  assert.equal(meters[0].attrs.min,'0'); assert.equal(meters[0].attrs.max,'0.12');
  assert.match(meters[0].attrs['aria-label'],/2024-01-01.*facts.json: prior/);
  assert.equal(children(dashboard).some(x=>['img','script','iframe'].includes(x.tag)),false);
  assert.match(dashboard.textContent,/<img src=x onerror=alert\(1\)>/);
  assert.equal(nodes.get('status').textContent,'COMPLETED');
  const links = nodes.get('report-downloads').children;
  assert.equal(links.filter(x=>x.className==='primary-download').length,2);
  assert.ok(links.every(x=>x.href.startsWith('/api/saved-reports/'+'a'.repeat(32)+'/downloads/')));
  for (const tab of ['verification','appendix','original','executive']) {
    await nodes.get('tab-'+tab).click();
    assert.equal(nodes.get('panel-'+tab).hidden,false);
    assert.equal(nodes.get('tab-'+tab).attrs['aria-selected'],'true');
  }
  assert.match(nodes.get('appendix-document').textContent,/"original":"<script>"/);
  assert.match(nodes.get('appendix-document').textContent,/10-K.txt, line 42/);
  assert.equal(requests.filter(x=>x.endsWith('technical_appendix.md')).length,1);
  // A diagnostic response cannot display unapproved advice as verified, even
  // if a malformed dashboard payload attempts to supply it.
  state = 'review'; await loadReports('b'.repeat(32),'saved-reports');
  assert.equal(nodes.get('reports').hidden,false); assert.equal(dashboard.hidden,false);
  assert.equal(nodes.get('report-downloads').children.length,0);
  assert.equal(nodes.get('status').textContent,'Analysis completed — Review required');
  assert.match(nodes.get('status').title,/REVIEW_REQUIRED/);
  assert.equal(nodes.get('library-status').textContent,'Analysis completed — Review required');
  assert.equal(nodes.get('tab-executive').hidden,true);
  assert.equal(nodes.get('tab-verification').hidden,false);
  assert.match(nodes.get('verification-document').textContent,/Review required/);
  const fieldNodes=children(nodes.get('correction-fields'));
  const edit=fieldNodes.find(n=>n.attrs?.['aria-label']==='Edit Overview — claim 1');
  const textInput=fieldNodes.find(n=>n.attrs?.['aria-label']==='Overview — claim 1 corrected text');
  const evidenceSelect=fieldNodes.find(n=>n.attrs?.['aria-label']==='Overview — claim 1 evidence IDs');
  assert.ok(edit && textInput && evidenceSelect);
  edit.checked=true;textInput.value='Revised supported claim.';
  nodes.get('correction-reviewer').value='Fictional Reviewer';nodes.get('correction-reason').value='Correct unsupported wording.';
  await nodes.get('prepare-correction').click();
  assert.match(nodes.get('correction-result').textContent,/Confirm that you authorize/);
  assert.equal(correctionPost,null);
  nodes.get('correction-authorization').checked=true;
  await nodes.get('prepare-correction').click();
  assert.equal(correctionPost.authorization_acknowledged,true);
  assert.deepEqual(correctionPost.edits[0],{unit_id:'section:Research Analyst:Overview:0',value:{text:'Revised supported claim.',evidence_ids:['evidence.1']}});
  assert.match(nodes.get('correction-result').textContent,/Estimated later model requests: 4/);
  assert.match(nodes.get('correction-result').textContent,/no model call was made/i);
  assert.ok(!dashboard.textContent.includes('UNSUPPORTED FORECAST'));
  assert.ok(!dashboard.textContent.includes('SAVED ADVISOR JUDGMENT'));
  assert.match(nodes.get('diagnostic-report').textContent,/UNAPPROVED Buy/);
  // Genuine failure clears every previous financial panel and downloadable draft.
  render({status:'failed',error:'Sanitized technical failure',stages:[]});
  assert.equal(dashboard.hidden,true); assert.equal(nodes.get('diagnostic-reports').hidden,true);
  assert.match(nodes.get('error').textContent,/Sanitized technical failure/);
  // A slow previous completed response cannot resurrect after a technical failure.
  state = 'completed'; let release; pending = new Promise(resolve=>{release=resolve;});
  const loading = loadReports('c'.repeat(32),'saved-reports');
  await new Promise(resolve=>setImmediate(resolve));
  render({status:'failed',error:'Technical failure',stages:[]}); release(); await loading; pending=null;
  assert.equal(dashboard.hidden,true); assert.equal(nodes.get('reports').hidden,true);
  rejectPresentation=true; await loadReports('d'.repeat(32),'saved-reports');
  assert.equal(dashboard.hidden,true); assert.equal(nodes.get('reports').hidden,false);
  assert.equal(nodes.get('presentation-error').hidden,false);
  // Missing values and nonfinite chart observations are never invented as zero.
  renderDashboard({status:'COMPLETED',indicators:[{label:'Revenue',value:null}],financial_health:[],charts:{annual:[{title:'Bad data',series:[{value:NaN},{value:Infinity}]}]}});
  assert.match(dashboard.textContent,/N\/A/);
  assert.match(dashboard.textContent,/Comparable evidence unavailable/);
  assert.equal(children(dashboard).some(x=>x.tag==='meter'),false);
  render({status:'failed',approval_blocked:true,error:'Independent verification unresolved',stages:[]});
  assert.equal(nodes.get('status').textContent,'Analysis completed — Review required');
  assert.match(nodes.get('status').title,/failed/);
  render({status:'failed',error:'Technical API failure',stages:[]});
  assert.equal(nodes.get('status').textContent,'FAILED');
  renderDashboard({status:'REVIEW_REQUIRED',recommendation:'Buy',analysis_notices:[
    {section:'Valuation',blocking:false,explanation:'FCF N/A; aligned CapEx unavailable'},
    {section:'Overview',blocking:true,field:'sections[0].text',explanation:'Unsupported financial claim'}]});
  assert.match(dashboard.textContent,/Valuation: Missing input/);
  assert.match(dashboard.textContent,/Missing inputs and limitations/);
  assert.match(dashboard.textContent,/Unsupported financial claim/);
  assert.match(dashboard.textContent,/REVIEW_REQUIRED/);
  assert.ok(!dashboard.textContent.includes('SAVED ADVISOR JUDGMENT'));
  renderDashboard({status:'REVIEW_REQUIRED',analysis_notices:[{section:'Overview',blocking:true,
    explanation:'Two findings affect this field.',field:'sections["Overview"][0].text',
    raw_findings:[{explanation:'Original <script>alert(1)</script> finding'},
                  {explanation:'Original wrong-period finding'}]}]});
  assert.match(dashboard.textContent,/Original audit findings \(2\)/);
  assert.match(dashboard.textContent,/Original <script>alert\(1\)<\/script> finding/);
  assert.equal(children(dashboard).some(x=>x.tag==='script'),false);
  renderDashboard({recommendation:'Buy'});
  assert.ok(!dashboard.textContent.includes('SAVED ADVISOR JUDGMENT'));
  assert.match(dashboard.textContent,/Analysis incomplete/);
  console.log('Dashboard GUI contracts passed: completed, review, failure, charts, tabs, downloads, injection and stale responses (offline).');
})().catch(error=>{console.error(error);process.exitCode=1;});
