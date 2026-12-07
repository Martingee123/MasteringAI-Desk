'use strict';
// Production two-tab renderer, inert DOM and read-only saved NVDA fixtures.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const vm = require('node:vm');
const net = require('node:net');
net.connect = net.createConnection = () => { throw Error('Networking blocked'); };
const nodes = new Map();
function element(tag = 'div') {
  return {tag, children:[], attrs:{}, listeners:{}, hidden:true, _text:'',
    get textContent() { return this._text + this.children.map(x=>x.textContent).join(''); },
    set textContent(v) { this._text = String(v); this.children = []; },
    append(v) { this.children.push(v); }, replaceChildren() { this.children=[]; this._text=''; },
    setAttribute(k,v) { this.attrs[k]=String(v); }, addEventListener(k,v) { this.listeners[k]=v; },
    click() { return this.listeners.click?.(); }, focus() {}
  };
}
const $node = id => { if (!nodes.has(id)) nodes.set(id,element()); return nodes.get(id); };
const walk = n => [n,...n.children.flatMap(walk)];
global.document={getElementById:$node, createElement:element};
const folder='runs/desk/NVDA_2026-12-03_12-40-51_629123';
const edition='presentations/NVDA_2026-12-03_12-40-51_629123_75cc84be388e';
function inventory(folder) {
  return Object.fromEntries(fs.readdirSync(folder,{recursive:true}).filter(name=>fs.statSync(path.join(folder,name)).isFile())
    .map(name=>[name,crypto.createHash('sha256').update(fs.readFileSync(path.join(folder,name))).digest('hex')]));
}
const hasSaved = fs.existsSync(folder) && fs.existsSync(edition);
const original = hasSaved ? [inventory(folder),inventory(edition)] : null;
const read = name => fs.readFileSync(name,'utf8');
const verified = hasSaved ? read(folder+'/verified_report.md') : '# Fictional report\n\n| Number | Mark |\n|---|---|\n| 42 | correct |';
const final = hasSaved ? read(folder+'/desk_report.md') : '# Fictional final\n\nsubject.revenue.current 120000000';
const appendix = hasSaved ? read(edition+'/technical_appendix.md') : '# Technical Appendix\n\n| Evidence ID | Value |\n|---|---|\n| subject.revenue.current | 120000000 |';
const executive = hasSaved ? read(edition+'/executive_report.md') : '# Executive\n\nUSD 120.00m';
const verification = hasSaved ? read(edition+'/verification_report.md') : '# Verification\n\n5/5 passed';
const savedData = hasSaved ? JSON.parse(read(edition+'/presentation_data.json')).saved : null;
const downloads=['executive_report.pdf','verification_report.pdf','executive_report.md','verification_report.md','technical_appendix.md','presentation_data.json','presentation_manifest.json'];
const requests=[];
global.fetch=async url=>{
  requests.push(url);
  return {ok:true,text:async()=>appendix,json:async()=> {
    if(url==='/api/session')return {token:'fictional'};
    if(url==='/api/saved-reports')return {reports:[]};
    if(url.endsWith('/presentation_data.json') && savedData)return {saved:savedData};
    if(url.endsWith('/presentation'))return {status:'COMPLETED',dashboard:{company:'Fictional UI context',indicators:[],financial_health:[]},executive_report:executive,verification_report:verification,downloads};
    return {verified_report:verified,desk_report:final};
  }};
};
vm.runInThisContext(read('ui/app.js'));
(async()=>{
  const test=element();
  const hostile='# Heading\n\nA paragraph.\nContinued sentence.\n\n| ID | Value | Source |\n|---|---:|---|\n| `subject.pe` | 31.73 | [SEC](https://www.sec.gov/Archives/fictional.htm) |\n\n<script>alert(1)</script>\n<img src=x onerror=alert(1)>\n\n[bad](javascript:alert(1)) [bad](data:text/html,evil) [bad](file:///secret) [bad](//evil.example) [bad](vbscript:evil) [bad](https://user:pass@example.com)\n\nSafe https://www.sec.gov/Archives/fictional.htm.\n\n```json\n{"id":"subject.pe","value":31.73,"html":"<script>"}\n```';
  renderAuditMarkdown(test,hostile);
  assert.equal(walk(test).filter(n=>n.tag==='h2').length,1);
  assert.equal(walk(test).filter(n=>n.tag==='table').length,1);
  assert.ok(walk(test).some(n=>n.tag==='p' && n.textContent==='A paragraph.\nContinued sentence.'));
  assert.ok(walk(test).some(n=>n.tag==='code' && n.textContent==='subject.pe'));
  assert.ok(walk(test).some(n=>n.tag==='details' && !n.open));
  assert.ok(walk(test).some(n=>n.className==='audit-table-scroll' && n.attrs.tabindex==='0'));
  assert.ok(!walk(test).some(n=>['img','script','iframe','object','style'].includes(n.tag)));
  assert.ok(test.textContent.includes('<script>alert(1)</script>'));
  assert.ok(test.textContent.includes('31.73'));
  const links=walk(test).filter(n=>n.tag==='a'); assert.equal(links.length,2);
  for(const link of links){assert.equal(link.href,'https://www.sec.gov/Archives/fictional.htm'); assert.equal(link.rel,'noopener noreferrer');assert.equal(link.target,'_blank');}
  for(const bad of ['javascript:alert(1)','data:text/html,x','file:///x','//evil.example','https://user:pass@example.com','https://example.com/\nscript','java\tscript:evil','&#106;avascript:evil'])assert.equal(auditSourceURL(bad),null);
  assert.equal(auditSourceURL('http://www.sec.gov/Archives/test.htm'),'http://www.sec.gov/Archives/test.htm');
  assert.equal(auditSourceURL('https://www.sec.gov/Archives/test.htm'),'https://www.sec.gov/Archives/test.htm');
  renderAuditMarkdown(test,'|A|B|\n|---|---|\n|x\\|y| 155.46 |');
  assert.equal(walk(test).find(n=>n.tag==='td').textContent,'x|y');
  renderAuditMarkdown(test,'# Unclosed\n\n```html\n<script>never execute</script>');
  assert.equal(walk(test).filter(n=>n.tag==='script').length,0);
  assert.ok(test.textContent.includes('<script>never execute</script>'));
  renderAuditMarkdown(test,'# Report\n\n<!-- desk-prose hidden -->\nVisible claim.\n<!-- desk-prose-evidence\nsubject.pe\n-->');
  assert.ok(!test.textContent.includes('desk-prose'));assert.ok(test.textContent.includes('Visible claim.'));
  assert.equal(auditNumber(null,'USD'),'N/A'); assert.equal(auditNumber(0,'USD'),'USD 0.00');
  assert.equal(auditNumber('not known','USD'),'N/A (not known)');
  assert.equal(auditNumber(215938000000,'USD'),'USD 215.94bn');
  assert.equal(auditNumber(0.12,'fraction'),'12.00%');
  assert.equal(auditProse('P/E (subject.pe). <!-- desk-prose-evidence -->',{evidence:{'subject.pe':{}}}),'P/E . ');
  assert.equal(auditProse('The high price-to-earnings multiple (subject.pe) reflects price.',{evidence:{price:{},'subject.pe':{}}}),'The high price-to-earnings multiple  reflects price.','Ordinary financial words must never be removed just because a catalog record uses that word as its ID');
  assert.equal(auditLabel('subject.pe'),'Annual-EPS P/E');
  // Small fictional structured fixture also runs when historical runs are not
  // installed in a checkout. Zero and unavailable inputs stay distinct.
  const fictional={roles:{'Research Analyst':{sections:{Overview:[{text:'Fictional supported claim. <!-- desk-prose -->',evidence_ids:['text.fiction.L1']}]},limitations:['missing.peers']}},
    catalog:{evidence:{'text.fiction.L1':{kind:'text',source_id:'filing',line:1,text:'Fictional source quotation.'},
      'missing.peers':{kind:'limitation',statement:'No fictional peers supplied.'}},sources:{filing:{file:'10-K.txt',url:'javascript:evil()'}}},
    review:{checks:{Overview:{disposition:'APPROVED'}}},marks:[],metrics:{free_cash_flow:{value:null,unit:'USD'}},
    worksheet:{facts:{price:{value:0,unit:'USD',date:'2025-12-31',filing:'Fictional fixture',classification:'historical'},
      capital_spending:{value:'not known',unit:'USD'}},values:{owner_cash_flow:null,low_rate:0.12,mid_rate:0.1,conviction:'LOW'},not_known:['capital_spending']}};
  renderSavedAnalyst(test,fictional);
  assert.ok(test.textContent.includes('Fictional supported claim.'));
  assert.ok(test.textContent.includes('Fictional source quotation.'));
  assert.equal(walk(test).filter(n=>n.tag==='p' && n.textContent==='No fictional peers supplied.').length,1);
  assert.ok(!walk(test).some(n=>n.tag==='a'));
  renderSavedWorksheet(test,fictional);
  assert.ok(test.textContent.includes('USD 0.00'));assert.ok(test.textContent.includes('N/A (not known)'));

  await loadReports('a'.repeat(32),'saved-reports');
  const unchangedIDs=['executive-document','verification-document','dashboard','report-downloads'];
  const snapshot=()=>JSON.stringify(unchangedIDs.map(id=>$node(id)));
  const before=snapshot();
  await selectReport('appendix'); await selectReport('original');
  assert.equal(snapshot(),before,'Other report views, dashboard and download links must remain identical');
  assert.equal($node('verified-report').textContent,verified);
  assert.equal($node('desk-report').textContent,final);
  assert.equal($node('appendix-raw').textContent,appendix);
  for(const [id,source] of [['appendix-document',appendix],['verified-document',verified],['desk-document',final]]) {
    const root=$node(id), all=walk(root), rawID={'appendix-document':'appendix-raw','verified-document':'verified-report','desk-document':'desk-report'}[id];
    const text=root.textContent+' '+all.map(n=>n.href||'').join(' ')+' '+$node(rawID).textContent;
    assert.ok(all.some(n=>/^h[2-6]$/.test(n.tag)),id+' headings');
    assert.ok(all.some(n=>n.tag==='table'),id+' tables');
    for(const evidence of new Set(source.match(/\b(?:subject|text|missing)\.[\w.]+/g)||[]))assert.ok(text.includes(evidence),id+' lost evidence '+evidence);
    for(const value of new Set(source.match(/\b\d+(?:[.,]\d+)*\b/g)||[]))assert.ok(text.includes(value),id+' lost value '+value);
    for(const link of all.filter(n=>n.tag==='a'))assert.match(link.href,/^https?:\/\//i);
  }
  assert.equal($node('report-downloads').children.length,downloads.length);
  assert.ok($node('report-downloads').children.every(n=>n.href.startsWith('/api/saved-reports/'+'a'.repeat(32)+'/downloads/') && downloads.includes(n.download)));
  assert.equal(requests.filter(x=>x.endsWith('technical_appendix.md')).length,1);
  if(savedData) {
    const human = node => ['pre','details'].includes(node.tag) ? '' : node._text + node.children.map(human).join('');
    const analyst=$node('verified-document'), worksheet=$node('desk-document'), appendixRoot=$node('appendix-document');
    for(const root of [analyst,worksheet,appendixRoot])assert.ok(!human(root).includes('desk-prose'));
    assert.ok(!human(analyst).includes('subject.pe'),'Evidence annotations must be separated from analyst paragraphs');
    assert.ok(human(analyst).includes(savedData.roles['Investment Advisor'].recommendation));
    assert.ok(walk(analyst).some(n=>n.className==='audit-recommendation' && n.textContent==='Hold'));
    for(const phrase of ['USD 215.94bn','31.73x','N/A'])assert.ok(analyst.textContent.includes(phrase),phrase);
    const parseRecords=root=>walk(root).filter(n=>n.tag==='pre').flatMap(n=>{try{return [JSON.parse(n.textContent)];}catch{return [];}});
    const agentSnapshot=parseRecords(analyst).find(x=>x.roles && x.catalog);
    assert.deepEqual(agentSnapshot.roles,savedData.roles,'Every original claim and evidence ID survives in exact structured records');
    assert.deepEqual(agentSnapshot.catalog,savedData.catalog);
    const limitationGroups=auditLimitations(savedData);
    for(const group of limitationGroups)assert.equal(walk(analyst).filter(n=>n.tag==='p' && n.textContent===group.text).length,1,'Each selected limitation appears once as a summary paragraph');
    const checks=walk(analyst).filter(n=>n.tag==='tr' && n.children[0]?.textContent?.startsWith('number_'));
    assert.equal(checks.length,savedData.marks.length);
    for(const mark of savedData.marks)assert.ok(parseRecords(analyst).some(x=>x.id===mark.id && JSON.stringify(x)===JSON.stringify(mark)));
    assert.ok(analyst.textContent.includes('not every mark is a numerical test'));
    const worksheetSnapshot=parseRecords(worksheet).find(x=>x.rules_sha256);
    assert.deepEqual(worksheetSnapshot,savedData.worksheet);
    for(const heading of ['1. Facts','2. Why It May Be Cheap','3. Value Range','8. View and Conviction','9. Not Known'])assert.ok(walk(worksheet).some(n=>n.tag==='h3' && n.textContent===heading));
    assert.ok(walk(worksheet).filter(n=>n.tag==='table').length>=6);
    for(const phrase of ['40.26 USD/shares','48.31 USD/shares','12.00%','10.00%','LOW','N/A (not known)','not forward price targets'])assert.ok(worksheet.textContent.includes(phrase),phrase);
    assert.equal(requests.filter(x=>x.endsWith('/presentation_data.json')).length,1,'Both tabs reuse the same saved JSON request');
    // Hostile model text/source metadata stays inert in the structured view too.
    const hostileSaved=JSON.parse(JSON.stringify(savedData));
    const role=hostileSaved.roles['Research Analyst'];
    role.sections.Overview[0].text='<script>bad()</script> <!-- desk-prose --> evidence (subject.pe)';
    for(const source of Object.values(hostileSaved.catalog.sources))source.url='javascript:alert(1)';
    renderSavedAnalyst(test,hostileSaved);
    assert.ok(human(test).includes('<script>bad()</script>'));assert.ok(!human(test).includes('desk-prose'));
    assert.ok(!walk(test).some(n=>['script','img','iframe'].includes(n.tag)));
    assert.ok(walk(test).filter(n=>n.tag==='a').every(n=>/^https?:\/\//i.test(n.href)));
  }
  if(hasSaved)assert.deepEqual([inventory(folder),inventory(edition)],original);
  console.log('Audit tab tests passed: safe Markdown/links, tables, raw text, unchanged other tabs/downloads; '+(hasSaved?'saved NVDA content and hashes checked.':'fictional fixtures (saved NVDA unavailable).'));
})().catch(error=>{console.error(error);process.exitCode=1;});
