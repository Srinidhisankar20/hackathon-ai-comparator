const state={docs:[],comparison:null,history:[],chart:null,executiveCharts:{}};
const $=id=>document.getElementById(id);
const money=v=>typeof v==='number'?new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:2}).format(v):'—';
const safe=v=>String(v??'Not identified').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(msg){const el=$('toast');el.textContent=msg;el.classList.add('show');setTimeout(()=>el.classList.remove('show'),3000)}
function showView(view){document.querySelectorAll('.page').forEach(p=>p.classList.remove('active-page'));$(view+'View').classList.add('active-page');document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('active',b.dataset.view===view));$('crumbTitle').textContent=({overview:'Overview',documents:'Documents',comparison:'Policy comparison',assistant:'AI assistant',extraction:'Extraction review',correction:'Manual correction'})[view];if(view==='extraction')renderExtraction();if(view==='correction')renderCorrection();if(view==='assistant')$('chatDocCount').textContent=`${state.docs.length} document${state.docs.length===1?'':'s'} selected`}
document.querySelectorAll('.nav-item').forEach(b=>b.addEventListener('click',()=>showView(b.dataset.view)));document.querySelectorAll('[data-go]').forEach(b=>b.addEventListener('click',()=>showView(b.dataset.go)));
async function api(path,opts={}){const r=await fetch(path,opts);let data;try{data=await r.json()}catch{data={detail:'Unexpected server response'}}if(!r.ok)throw new Error(data.detail||'Request failed');return data}
async function health(){try{const h=await api('/api/health');$('apiStatus').textContent='Connected';$('chatModelStatus').textContent=h.ai_configured?'Groq connected':'Groq key not configured';$('modelName').textContent=h.model||'Hosted model'}catch{$('apiStatus').textContent='Offline';$('chatModelStatus').textContent='Backend unavailable'}}
function openPicker(){$('fileInput').click()}['uploadTop','heroUpload','uploadButton','uploadDocs','compareUpload'].forEach(id=>$(id).addEventListener('click',openPicker));
$('fileInput').addEventListener('change',e=>uploadFiles([...e.target.files]));
const dz=document.querySelector('.dropzone');['dragenter','dragover'].forEach(n=>dz.addEventListener(n,e=>{e.preventDefault();dz.style.borderColor='#1597a5'}));['dragleave','drop'].forEach(n=>dz.addEventListener(n,e=>{e.preventDefault();dz.style.borderColor=''}));dz.addEventListener('drop',e=>uploadFiles([...e.dataTransfer.files]));
async function uploadFiles(files){if(!files.length)return;const invalid=files.filter(f=>!f.name.toLowerCase().endsWith('.pdf')||f.type&&!['application/pdf','application/octet-stream'].includes(f.type));if(invalid.length)return toast(`Only PDF files are supported. Rejected: ${invalid.map(f=>f.name).join(', ')}`);const pdfs=files.filter(f=>f.name.toLowerCase().endsWith('.pdf'));if(!pdfs.length)return toast('Choose one or more PDF files.');const fd=new FormData();pdfs.forEach(f=>fd.append('files',f));$('uploadButton').disabled=true;$('uploadButton').textContent='Uploading and extracting…';try{const res=await api('/api/upload',{method:'POST',body:fd});let added=0;let duplicates=0;for(const item of res.documents){if(item.error){toast(`${item.filename}: ${item.error}`);continue}if(state.docs.some(d=>d.id===item.id)){duplicates++;continue}state.docs.push(item);if(item.duplicate)duplicates++;else added++}renderDocs();renderExtraction();renderCorrection();toast(`${added} new document${added===1?'':'s'} added${duplicates?`; ${duplicates} duplicate${duplicates===1?'':'s'} skipped`:''}.`);if(state.docs.length)showView('extraction')}catch(e){toast(e.message)}finally{$('uploadButton').disabled=false;$('uploadButton').textContent='Choose PDF documents';$('fileInput').value=''}}
function renderDocs(){const n=state.docs.length;$('docCount').textContent=n;$('metricPolicies').textContent=n;$('metricValidated').textContent=n?state.docs.filter(d=>!d.policy.review_required).length:'—';$('chatDocCount').textContent=`${n} document${n===1?'':'s'} selected`;$('documentSubtitle').textContent=`${n} declaration${n===1?'':'s'} in this session`;
const rows=state.docs.map(d=>{const p=d.policy;return `<tr><td><b>▤ ${safe(d.filename)}</b></td><td>${safe(p.insurer_name)}</td><td>${safe(p.policy_number)}</td><td>${(p.coverages||[]).length}</td><td><span class="status ${p.review_required?'review':'valid'}">${p.review_required?'Review required':'Validated'}</span></td><td>${d.has_pdf===false?'<span class="muted">Manual entry</span>':`<a href="/api/documents/${d.id}/file" target="_blank" rel="noopener">View PDF ↗</a>`}</td><td class="document-actions"><button type="button" class="btn btn-remove" data-delete-document="${safe(d.id)}" aria-label="Remove ${safe(d.filename)}">Remove</button></td></tr>`}).join('');$('documentRows').innerHTML=rows||'<tr><td colspan="7" class="table-empty">Upload PDF declarations to get started.</td></tr>';
$('recentDocs').innerHTML=n?state.docs.slice(-3).reverse().map(d=>`<div class="recent-row"><span>▤</span><div><b>${safe(d.filename)}</b><small>${safe(d.policy.insurer_name)} · ${(d.policy.coverages||[]).length} coverages</small></div><span class="status ${d.policy.review_required?'review':'valid'}">${d.policy.review_required?'Review':'Ready'}</span></div>`).join(''):'<div class="empty-state"><div class="empty-icon">▤</div><b>No documents yet</b><span>Uploaded policy declarations will appear here.</span></div>';
}

document.addEventListener('click',async e=>{
 const button=e.target.closest('[data-delete-document]');
 if(!button)return;
 const id=button.dataset.deleteDocument;
 const doc=state.docs.find(item=>item.id===id);
 if(!doc)return;
 if(!window.confirm(`Delete "${doc.filename}" from this workspace? This also removes it from the current comparison.`))return;
 button.disabled=true;
 try{
  await api(`/api/documents/${id}`,{method:'DELETE'});
  state.docs=state.docs.filter(item=>item.id!==id);
  state.comparison=null;
  renderDocs();renderExtraction();renderCorrection();
  ['exportPdf','exportExcel','exportBtn'].forEach(key=>{if($(key))$(key).disabled=true});
  if($('executiveContent'))$('executiveContent').classList.add('hidden');
  if($('executiveEmpty'))$('executiveEmpty').classList.remove('hidden');
  if(state.docs.length>=2){
   try{await runComparison()}catch(err){console.warn('Comparison refresh after deletion failed',err)}
  }
  toast('Document deleted from the workspace.');
 }catch(err){button.disabled=false;toast(`Could not delete document: ${err.message}`)}
});

$('runCompare').addEventListener('click',runComparison);
async function runComparison(){const unique=[...new Map(state.docs.map(d=>[d.id,d])).values()];if(unique.length<2)return toast('Upload at least two different policy PDFs first.');$('runCompare').disabled=true;$('runCompare').textContent='Comparing…';try{state.comparison=await api('/api/compare',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({document_ids:unique.map(d=>d.id)})});renderComparison();toast('Comparison completed.')}catch(e){toast(`Comparison failed: ${e.message}`)}finally{$('runCompare').disabled=false;$('runCompare').textContent='⇄ Run comparison'}}

function destroyExecutiveCharts(){Object.values(state.executiveCharts).forEach(ch=>{try{ch.destroy()}catch{}});state.executiveCharts={}}
function makeChart(id,type,labels,datasets,extra={}){
 const canvas=$(id);if(!canvas)return;
 if(state.executiveCharts[id])state.executiveCharts[id].destroy();
 state.executiveCharts[id]=new Chart(canvas,{type,data:{labels,datasets},options:{responsive:true,maintainAspectRatio:false,interaction:{mode:'index',intersect:false},plugins:{legend:{position:'bottom',labels:{usePointStyle:true,boxWidth:7,padding:16,color:'#657b83',font:{size:10}}},tooltip:{backgroundColor:'#173943',padding:11,cornerRadius:8}},scales:type==='doughnut'?{}:{x:{grid:{display:false},ticks:{color:'#71858d',font:{size:10}}},y:{beginAtZero:true,grid:{color:'#edf2f3'},ticks:{color:'#82939a',font:{size:10},callback:v=>'$'+Number(v).toLocaleString()}}},...extra}});
}
function parseMoney(text){if(typeof text==='number')return text;if(!text)return null;const m=String(text).replace(/,/g,'').match(/\$?\s*(-?\d+(?:\.\d+)?)/);return m?Number(m[1]):null}
function renderExecutive(c){
 $('executiveEmpty').classList.add('hidden');$('executiveContent').classList.remove('hidden');
 const priced=c.premium_comparison.filter(r=>typeof r.declared_total==='number');
 const low=priced.length?priced.reduce((a,b)=>a.declared_total<b.declared_total?a:b):null;
 const high=priced.length?priced.reduce((a,b)=>a.declared_total>b.declared_total?a:b):null;
 const spread=low&&high?high.declared_total-low.declared_total:null;
 const coverageCount=c.coverage_rows.length;
 const aligned=c.coverage_rows.filter(row=>row.cells.length>1&&row.cells.every(cell=>cell.limit===row.cells[0].limit&&cell.deductible===row.cells[0].deductible)).length;
 const pct=coverageCount?Math.round(aligned/coverageCount*100):0;
 $('executiveInsights').innerHTML=[
  ['LOWEST SIX-MONTH PREMIUM',low?money(low.declared_total):'—',low?low.insurer_name:'No validated total'],
  ['POTENTIAL PRICE SPREAD',spread!==null?money(spread):'—',high&&low?`${high.insurer_name} vs ${low.insurer_name}`:'Insufficient premium data'],
  ['COVERAGE TERM ALIGNMENT',`${pct}%`,`${aligned} of ${coverageCount} mapped coverage types aligned`]
 ].map(([k,v,d])=>`<div class="insight-tile"><small>${safe(k)}</small><strong>${safe(v)}</strong><span>${safe(d)}</span></div>`).join('');
 $('coverageMatchScore').textContent=`${pct}%`;
 $('executiveTakeawayTitle').textContent=low?`${low.insurer_name} has the lowest declared premium`:'Premium comparison needs review';
 $('executiveTakeawayText').textContent=low?`${low.insurer_name} is ${money(spread)} below the highest declared premium in this set. ${aligned} of ${coverageCount} coverage rows have matching extracted limits and deductibles across insurers. Compare exclusions, terms and endorsements before treating the lowest premium as the best-value choice.`:'One or more declared totals are unavailable or require review. Validate the extracted premium fields before drawing a price conclusion.';
 const labels=priced.map(r=>r.insurer_name);
 makeChart('execPremiumChart','bar',labels,[{label:'Declared total',data:priced.map(r=>r.declared_total),backgroundColor:['#0b818b','#43a7a7','#a8c9c8'],borderRadius:7,maxBarThickness:48}]);
 const covLabels=c.coverage_rows.map(r=>r.coverage);
 const insurers=c.insurers||[];
 const palette=['#087f89','#62b5b0','#a8c9c8','#d9a85b','#6c8793'];
 const covSets=insurers.map((name,i)=>({label:name,data:c.coverage_rows.map(r=>{const cell=r.cells.find(x=>x.insurer===name)||r.cells[i];return cell&&typeof cell.premium==='number'?cell.premium:null}),backgroundColor:palette[i%palette.length],borderRadius:4}));
 makeChart('coveragePremiumChart','bar',covLabels,covSets,{scales:{x:{grid:{display:false},ticks:{color:'#71858d',font:{size:9},maxRotation:35,minRotation:15}},y:{beginAtZero:true,grid:{color:'#edf2f3'},ticks:{color:'#82939a',callback:v=>'$'+v}}}});
 const adj=c.adjustments||[];
 const adjSets=[
  {label:'Discounts',data:adj.map(a=>Number(a.discount)||0),backgroundColor:'#58a99b'},
  {label:'Surcharges',data:adj.map(a=>Number(a.surcharge)||0),backgroundColor:'#d9a85b'},
  {label:'Endorsements',data:adj.map(a=>Number(a.endorsement)||0),backgroundColor:'#62899a'},
  {label:'Fees',data:adj.map(a=>Number(a.fee)||0),backgroundColor:'#a9b8be'}
 ];
 makeChart('adjustmentChart','bar',adj.map(a=>a.insurer),adjSets,{scales:{x:{stacked:true,grid:{display:false},ticks:{font:{size:9}}},y:{stacked:true,beginAtZero:true,grid:{color:'#edf2f3'},ticks:{callback:v=>'$'+v}}}});
 const physical=c.coverage_rows.filter(r=>/comprehensive|collision/i.test(r.coverage));
 const dedSets=insurers.map((name,i)=>({label:name,data:physical.map(r=>{const cell=r.cells.find(x=>x.insurer===name)||r.cells[i];return parseMoney(cell&&cell.deductible)}),backgroundColor:palette[i%palette.length],borderRadius:4}));
 makeChart('deductibleChart','bar',physical.map(r=>r.coverage),dedSets,{scales:{x:{grid:{display:false},ticks:{font:{size:10}}},y:{beginAtZero:true,grid:{color:'#edf2f3'},ticks:{callback:v=>'$'+v}}}});
 ['exportPdf','exportExcel'].forEach(id=>$(id).disabled=false);
}
async function exportReport(format){
 if(!state.comparison)return toast('Run a comparison before exporting.');
 const button=$(format==='pdf'?'exportPdf':'exportExcel');const old=button.textContent;button.disabled=true;button.textContent='Preparing…';
 try{
  const response=await fetch(`/api/export/${format}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(state.comparison)});
  if(!response.ok){let message='Report export failed';try{message=(await response.json()).detail||message}catch{}throw new Error(message)}
  const blob=await response.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`policycompare-executive-report.${format==='pdf'?'pdf':'xlsx'}`;document.body.appendChild(a);a.click();a.remove();URL.revokeObjectURL(url);toast(`${format.toUpperCase()} report exported.`);
 }catch(e){toast(e.message)}finally{button.disabled=false;button.textContent=old}
}
$('exportPdf')?.addEventListener('click',()=>exportReport('pdf'));
$('exportExcel')?.addEventListener('click',()=>exportReport('excel'));

function renderComparison(){const c=state.comparison;if(!c)return;$('comparisonEmpty').classList.add('hidden');$('comparisonResults').classList.remove('hidden');$('compareLowest').textContent=money(c.lowest_premium);$('compareLowestName').textContent=c.lowest_premium_insurer||'No validated premium';$('compareCount').textContent=c.policy_count;$('compareReview').textContent=c.review_count;$('metricLowest').textContent=money(c.lowest_premium);$('metricLowestName').textContent=c.lowest_premium_insurer||'No validated premium';const vals=c.premium_comparison.filter(x=>typeof x.declared_total==='number').map(x=>x.declared_total);$('metricSpread').textContent=vals.length>1?money(Math.max(...vals)-Math.min(...vals)):'—';
$('premiumRows').innerHTML=c.premium_comparison.map(r=>`<tr><td><b>${safe(r.insurer_name)}</b></td><td>${money(r.base_premium)}</td><td><b>${money(r.declared_total)}</b></td><td>${money(r.calculated_total)}</td><td>${money(r.premium_variance)}</td><td>${money(r.unreconciled_amount)}</td><td>${money(r.difference_from_lowest)} ${r.percentage_above_lowest==null?'':`(${r.percentage_above_lowest}%)`}</td><td><span class="status ${r.review_required?'review':'valid'}">${r.review_required?'Review required':'Validated'}</span></td></tr>`).join('');
$('coverageMatrix').innerHTML=`<table><thead><tr><th>COVERAGE</th>${c.insurers.map(i=>`<th>${safe(i)}</th>`).join('')}</tr></thead><tbody>${c.coverage_rows.map(row=>`<tr><td><b>${safe(row.coverage)}</b></td>${row.cells.map(cell=>`<td><b>Limit:</b> ${safe(cell.limit)}<br><b>Deductible:</b> ${safe(cell.deductible)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
$('adjustmentCards').innerHTML=c.adjustments.map(a=>`<div class="adjustment-card"><b>${safe(a.insurer)}</b><p>Discounts: ${money(a.discount)}<br>Surcharges: ${money(a.surcharge)}<br>Endorsements: ${money(a.endorsement)}<br>Fees: ${money(a.fee)}<br><b>Net adjustment: ${money(a.net_adjustment)}</b>${a.details.some(x=>x.is_duplicate)?`<br><span class="duplicate-flag">${a.details.filter(x=>x.is_duplicate).length} duplicate endorsement(s) flagged · excluded unless confirmed</span>`:''}</p></div>`).join('');$('compareDisclaimer').textContent=c.disclaimer;
renderExecutive(c);
if(state.chart)state.chart.destroy();const ctx=$('premiumChart');const chartRows=c.premium_comparison.filter(r=>typeof r.declared_total==='number');if(chartRows.length){state.chart=new Chart(ctx,{type:'bar',data:{labels:chartRows.map(r=>r.insurer_name),datasets:[{label:'Declared total',data:chartRows.map(r=>r.declared_total),backgroundColor:'#42aab0',borderRadius:6,maxBarThickness:45}]},options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{color:'#71818a',font:{size:10}}},y:{beginAtZero:true,grid:{color:'#edf1f2'},ticks:{color:'#89979d',callback:v=>'$'+Number(v).toLocaleString()}}}}});}else{const parent=ctx.parentElement;parent.innerHTML='<div class="empty-state"><b>No validated premium values found</b><span>Review the extracted premium fields before comparing.</span></div>'}$('exportBtn').disabled=false;showView('comparison')}
$('exportBtn').addEventListener('click',()=>exportReport('pdf'));
$('chatForm').addEventListener('submit',async e=>{e.preventDefault();const q=$('chatInput').value.trim();if(!q)return;if(!state.docs.length)return toast('Upload at least one policy first.');addMessage('user',q);$('chatInput').value='';const pending=addMessage('assistant','Reviewing the extracted declarations…');try{const res=await api('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({document_ids:state.docs.map(d=>d.id),question:q,history:state.history})});renderAssistantAnswer(pending,res.answer);state.history.push({role:'user',content:q},{role:'assistant',content:res.answer})}catch(err){pending.textContent=err.message}});
function addMessage(role,text){
 const welcome=document.querySelector('.assistant-welcome');if(welcome)welcome.remove();
 const el=document.createElement('div');el.className='message '+role;
 if(role==='assistant')renderAssistantAnswer(el,text);else el.textContent=text;
 $('chatMessages').appendChild(el);$('chatMessages').scrollTop=$('chatMessages').scrollHeight;return el
}
function markdownInline(value){
 return safe(value)
  .replace(/`([^`]+)`/g,'<code>$1</code>')
  .replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>')
  .replace(/__(.+?)__/g,'<strong>$1</strong>')
  .replace(/(?<!\*)\*([^*]+)\*(?!\*)/g,'<em>$1</em>')
  .replace(/(?<!_)_([^_]+)_(?!_)/g,'<em>$1</em>');
}
function renderAssistantAnswer(element,raw){
 const lines=String(raw??'').replace(/\r/g,'').split('\n');
 const blocks=[];let i=0;
 while(i<lines.length){
  const line=lines[i].trim();
  if(!line){i++;continue;}
  if(/^[-*_]{3,}$/.test(line)){blocks.push('<hr>');i++;continue;}
  // Markdown table: render as a clean HTML table with horizontal rules only.
  if(line.includes('|')&&i+1<lines.length&&/^\s*\|?\s*:?-{3,}/.test(lines[i+1])){
   const cells=s=>s.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(x=>x.trim());
   const headers=cells(line);i+=2;const rows=[];
   while(i<lines.length&&lines[i].includes('|')&&lines[i].trim()){rows.push(cells(lines[i]));i++}
   blocks.push(`<div class="answer-table-wrap"><table class="answer-table"><thead><tr>${headers.map(h=>`<th>${markdownInline(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${headers.map((_,n)=>`<td>${markdownInline(row[n]??'')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
   continue;
  }
  if(/^#{1,4}\s/.test(line)){const m=line.match(/^(#{1,4})\s+(.*)$/);const level=Math.min(m[1].length+2,6);blocks.push(`<h${level}>${markdownInline(m[2])}</h${level}>`);i++;continue}
  if(/^[-*]\s+/.test(line)){
   const items=[];while(i<lines.length&&/^[-*]\s+/.test(lines[i].trim())){items.push(`<li>${markdownInline(lines[i].trim().replace(/^[-*]\s+/,''))}</li>`);i++}
   blocks.push(`<ul>${items.join('')}</ul>`);continue;
  }
  if(/^\d+[.)]\s+/.test(line)){
   const items=[];while(i<lines.length&&/^\d+[.)]\s+/.test(lines[i].trim())){items.push(`<li>${markdownInline(lines[i].trim().replace(/^\d+[.)]\s+/,''))}</li>`);i++}
   blocks.push(`<ol>${items.join('')}</ol>`);continue;
  }
  const para=[line];i++;
  while(i<lines.length&&lines[i].trim()&&!/^#{1,4}\s/.test(lines[i].trim())&&!/^[-*]\s+/.test(lines[i].trim())&&!/^\d+[.)]\s+/.test(lines[i].trim())){para.push(lines[i].trim());i++}
  blocks.push(`<p>${para.map(markdownInline).join('<br>')}</p>`);
 }
 element.innerHTML=blocks.join('');
}
document.querySelectorAll('[data-prompt]').forEach(b=>b.addEventListener('click',()=>{$('chatInput').value=b.dataset.prompt;$('chatInput').focus()}));
async function loadExistingDocuments(){try{const res=await api('/api/documents');state.docs=res.documents||[];renderDocs();renderExtraction();renderCorrection()}catch(err){console.warn('Could not restore uploaded documents:',err.message);renderDocs()}}
health();loadExistingDocuments();

// Extraction review: display the actual structured fields returned by the Python extractor.
function extractionValue(v){if(v===null||v===undefined||v==='')return 'Not identified';if(typeof v==='object')return Object.entries(v).map(([k,val])=>`${k.replaceAll('_',' ')}: ${val??'Not identified'}`).join(' · ');return String(v)}
function renderExtraction(){
 const select=$('extractionSelect'); if(!select)return;
 const previous=select.value;
 select.innerHTML=state.docs.length?state.docs.map(d=>`<option value="${d.id}">${safe(d.filename)}</option>`).join(''):'<option value="">No documents uploaded</option>';
 if(state.docs.some(d=>d.id===previous))select.value=previous;
 const doc=state.docs.find(d=>d.id===select.value)||state.docs[0];
 const host=$('extractionDetails'); if(!doc){host.innerHTML='<div class="empty-state"><div class="empty-icon">⌕</div><b>No extraction to review</b><span>Upload a PDF declaration first.</span></div>';return;}
 const p=doc.policy||{}, vehicle=p.vehicle||{};
 const fields=[['Insurer',p.insurer_name],['Policy number',p.policy_number],['Named insured',p.named_insured],['Policy term',p.policy_term],['Term length',p.term_length],['State / jurisdiction',p.state],['Vehicle year',vehicle.year],['Vehicle make',vehicle.make],['Vehicle model',vehicle.model],['Base premium',money(p.base_premium)],['Declared total',money(p.declared_total)],['Calculated total',money(p.calculated_total)]];
 host.innerHTML=`<div class="extraction-status ${p.review_required?'review':'valid'}">${p.review_required?'Review required':'Extraction completed'} · ${safe(p.extraction_status||'')}</div>
 <h3 class="extraction-section-title">Policy information</h3><div class="extraction-field-grid">${fields.map(([k,v])=>`<div class="extraction-field"><small>${safe(k)}</small><b>${safe(v)}</b></div>`).join('')}</div>
 <h3 class="extraction-section-title">Coverage details (${(p.coverages||[]).length})</h3><div class="table-wrap"><table><thead><tr><th>Coverage</th><th>Normalized name</th><th>Limit</th><th>Deductible</th><th>Base premium</th><th>Page</th></tr></thead><tbody>${(p.coverages||[]).map(c=>`<tr><td>${safe(c.coverage_name)}</td><td>${safe(c.normalized_name)}</td><td>${safe(c.limit)}</td><td>${safe(c.deductible)}</td><td>${money(c.base_premium)}</td><td>${safe(c.source_page)}</td></tr>`).join('')||'<tr><td colspan="6">No coverage rows were detected.</td></tr>'}</tbody></table></div>
 <h3 class="extraction-section-title">Premium adjustments (${(p.premium_adjustments||[]).length})</h3><div class="table-wrap"><table><thead><tr><th>Adjustment</th><th>Type</th><th>Amount</th><th>Page</th></tr></thead><tbody>${(p.premium_adjustments||[]).map(a=>`<tr><td>${safe(a.adjustment_name)}</td><td>${safe(a.adjustment_type)}</td><td>${money(a.amount)}</td><td>${safe(a.source_page)}</td></tr>`).join('')||'<tr><td colspan="4">No adjustments were detected.</td></tr>'}</tbody></table></div>
 <h3 class="extraction-section-title">Validation notes</h3>${(p.review_reasons||[]).length?`<ul class="review-list">${p.review_reasons.map(r=>`<li>${safe(r)}</li>`).join('')}</ul>`:'<p class="no-issues">No extraction validation issues were reported.</p>'}
 <p class="source-link"><a href="/api/documents/${doc.id}/file" target="_blank" rel="noopener">Open original PDF ↗</a></p>`;
}
$('extractionSelect')?.addEventListener('change',renderExtraction);


// Manual correction workspace. Original extracted values remain available for reset/audit comparison.
let correctionOriginal=null;
let correctionWorking=null;
function numOrNull(value){if(value===null||value===undefined||String(value).trim()==='')return null;const n=Number(value);return Number.isFinite(n)?n:null}
function correctionInput(label,key,value,type='text'){return `<label class="correction-field"><span>${safe(label)}</span><input data-policy-field="${safe(key)}" type="${type}" value="${safe(value??'')}" ${type==='number'?'step="0.01"':''}></label>`}
function renderCorrection(){
 const select=$('correctionSelect');if(!select)return;const previous=select.value;
 select.innerHTML=state.docs.length?state.docs.map(d=>`<option value="${d.id}">${safe(d.filename)}</option>`).join(''):'<option value="">No documents uploaded</option>';
 if(state.docs.some(d=>d.id===previous))select.value=previous;
 const doc=state.docs.find(d=>d.id===select.value)||state.docs[0];
 if(!doc){$('correctionEditor').classList.add('hidden');$('correctionEmpty').classList.remove('hidden');$('correctionStatus').textContent='Upload a policy PDF to begin.';return;}
 $('correctionEmpty').classList.add('hidden');$('correctionEditor').classList.remove('hidden');
 correctionWorking=JSON.parse(JSON.stringify(doc.policy||{}));correctionOriginal=JSON.parse(JSON.stringify(doc.original_policy||doc.policy||{}));
 const requiredCoverageNames=['Bodily Injury Liability','Property Damage Liability','Personal Injury Protection (PIP)','Uninsured/Underinsured Motorist BI','Comprehensive','Collision'];
 const present=new Set((correctionWorking.coverages||[]).map(c=>c.normalized_name||c.coverage_name));
 correctionWorking.coverages=correctionWorking.coverages||[];
 requiredCoverageNames.forEach(name=>{if(!present.has(name))correctionWorking.coverages.push({coverage_name:name,normalized_name:name,limit:'',deductible:'',base_premium:null,manually_added:true})});
 $('correctionStatus').innerHTML=doc.has_manual_corrections?'<span class="status valid">Manual corrections saved</span> · You can continue editing this corrected policy.':`<span class="status ${doc.policy.review_required?'review':'valid'}">${doc.policy.review_required?'Review required':'Extraction completed'}</span> · Review the values below and correct anything missing or inaccurate.`;
 const p=correctionWorking,vehicle=p.vehicle||{};
 $('policyCorrectionFields').innerHTML=[correctionInput('Insurer name','insurer_name',p.insurer_name),correctionInput('Policy number','policy_number',p.policy_number),correctionInput('Named insured','named_insured',p.named_insured),correctionInput('Policy term','policy_term',p.policy_term),correctionInput('Term length','term_length',p.term_length),correctionInput('State / jurisdiction','state',p.state),correctionInput('Vehicle year','vehicle.year',vehicle.year,'number'),correctionInput('Vehicle make','vehicle.make',vehicle.make),correctionInput('Vehicle model','vehicle.model',vehicle.model),correctionInput('Base premium (USD)','base_premium',p.base_premium,'number'),correctionInput('Declared total (USD)','declared_total',p.declared_total,'number')].join('');
 renderCoverageCorrectionRows(p.coverages||[]);renderAdjustmentCorrectionRows(p.premium_adjustments||[]);updateCorrectionPreview();
}
function renderCoverageCorrectionRows(rows){$('coverageCorrectionRows').innerHTML=rows.map((c,i)=>`<tr><td><input data-coverage="${i}" data-key="coverage_name" value="${safe(c.coverage_name||c.normalized_name||'')}" placeholder="e.g. Collision"></td><td><input data-coverage="${i}" data-key="limit" value="${safe(c.limit||'')}" placeholder="Limit"></td><td><input data-coverage="${i}" data-key="deductible" value="${safe(c.deductible||'')}" placeholder="Deductible"></td><td><input data-coverage="${i}" data-key="base_premium" type="number" step="0.01" value="${safe(c.base_premium??'')}" placeholder="0.00"></td><td><button class="remove-row" data-remove-coverage="${i}" type="button" aria-label="Remove coverage">×</button></td></tr>`).join('')||'<tr><td colspan="5">No coverage rows. Use Add coverage to enter missing details.</td></tr>'}
function renderAdjustmentCorrectionRows(rows){$('adjustmentCorrectionRows').innerHTML=rows.map((a,i)=>`<tr class="${a.is_duplicate?'duplicate-adjustment':''}"><td><input data-adjustment="${i}" data-key="adjustment_name" value="${safe(a.adjustment_name||'')}" placeholder="Adjustment description">${a.is_duplicate?'<span class="duplicate-flag">⚠ DUPLICATE ENDORSEMENT</span>':''}</td><td><select data-adjustment="${i}" data-key="adjustment_type"><option value="unknown" ${!a.adjustment_type||a.adjustment_type==='unknown'?'selected':''}>Select type</option><option value="discount" ${a.adjustment_type==='discount'?'selected':''}>Discount</option><option value="surcharge" ${a.adjustment_type==='surcharge'?'selected':''}>Surcharge</option><option value="endorsement" ${a.adjustment_type==='endorsement'?'selected':''}>Endorsement</option><option value="fee" ${a.adjustment_type==='fee'?'selected':''}>Fee</option></select></td><td><input data-adjustment="${i}" data-key="amount" type="number" step="0.01" value="${safe(a.amount??'')}" placeholder="0.00"></td><td>${a.is_duplicate?`<label class="duplicate-confirm"><input data-adjustment="${i}" data-key="include_in_calculation" type="checkbox" ${a.include_in_calculation?'checked':''}> Confirm include</label>`:'<span class="muted">Included</span>'}</td><td><button class="remove-row" data-remove-adjustment="${i}" type="button" aria-label="Remove adjustment">×</button></td></tr>`).join('')||'<tr><td colspan="5">No adjustments. Add any discounts, surcharges, endorsements or fees.</td></tr>'}

function readCorrectionForm(){
 const p=JSON.parse(JSON.stringify(correctionWorking||{}));p.vehicle=p.vehicle||{};
 document.querySelectorAll('[data-policy-field]').forEach(el=>{const key=el.dataset.policyField;const value=el.type==='number'?numOrNull(el.value):el.value.trim();if(key.startsWith('vehicle.'))p.vehicle[key.split('.')[1]]=value;else p[key]=value});
 p.coverages=(p.coverages||[]).map((c,i)=>{const row={...c};document.querySelectorAll(`[data-coverage="${i}"]`).forEach(el=>{row[el.dataset.key]=el.dataset.key==='base_premium'?numOrNull(el.value):el.value.trim()});return row});
 p.premium_adjustments=(p.premium_adjustments||[]).map((a,i)=>{const row={...a};document.querySelectorAll(`[data-adjustment="${i}"]`).forEach(el=>{row[el.dataset.key]=el.dataset.key==='amount'?numOrNull(el.value):(el.dataset.key==='include_in_calculation'?el.checked:el.value)});return row});
 return p;
}
function updateCorrectionPreview(){
 if(!$('recalculatedPremium'))return;
 const p=readCorrectionForm();let total=Number(p.base_premium)||0;
 const seen=new Set();let duplicates=[];
 for(const a of p.premium_adjustments||[]){
  const amount=Number(a.amount)||0;const name=String(a.adjustment_name||'').trim().toLowerCase().replace(/\s+/g,' ');
  const duplicate=a.adjustment_type==='endorsement'&&name&&seen.has(name);
  if(a.adjustment_type==='endorsement'&&name&&!seen.has(name))seen.add(name);
  if(duplicate){duplicates.push(a);if(!a.include_in_calculation)continue}
  total+=a.adjustment_type==='discount'?-amount:amount;
 }
 const declared=numOrNull(p.declared_total),variance=declared===null?null:declared-total;
 $('recalculatedPremium').textContent=`Calculated total: ${money(total)}`;
 $('premiumDifference').textContent=declared===null?'Declared total: Missing. Enter it to reconcile the calculation.':`Declared total: ${money(declared)} · Calculated total: ${money(total)} · Variance (declared − calculated): ${money(variance)} · Unreconciled amount: ${money(Math.abs(variance))}${Math.abs(variance)<=0.01?' · Reconciled':' · MISMATCH — review base premium and adjustments'}`;
 if(duplicates.length){$('premiumDifference').textContent+=` · ${duplicates.length} duplicate endorsement(s) flagged; excluded unless confirmed.`}
}

$('createManualPolicy')?.addEventListener('click',async()=>{try{const result=await api('/api/documents/manual',{method:'POST'});state.docs.push(result);renderDocs();renderExtraction();renderCorrection();$('correctionSelect').value=result.id;renderCorrection();toast('Blank manual policy created. Enter the declaration values below.')}catch(err){toast(err.message)}});
$('correctionSelect')?.addEventListener('change',renderCorrection);
$('addCoverageRow')?.addEventListener('click',()=>{const p=readCorrectionForm();p.coverages.push({coverage_name:'',limit:'',deductible:'',base_premium:null});correctionWorking=p;renderCoverageCorrectionRows(p.coverages);updateCorrectionPreview()});
$('addAdjustmentRow')?.addEventListener('click',()=>{const p=readCorrectionForm();p.premium_adjustments.push({adjustment_name:'',adjustment_type:'fee',amount:null,include_in_calculation:true});correctionWorking=p;renderAdjustmentCorrectionRows(p.premium_adjustments);updateCorrectionPreview()});
document.addEventListener('click',e=>{const c=e.target.closest('[data-remove-coverage]'),a=e.target.closest('[data-remove-adjustment]');if(c){const p=readCorrectionForm();p.coverages.splice(Number(c.dataset.removeCoverage),1);correctionWorking=p;renderCoverageCorrectionRows(p.coverages);updateCorrectionPreview()}if(a){const p=readCorrectionForm();p.premium_adjustments.splice(Number(a.dataset.removeAdjustment),1);correctionWorking=p;renderAdjustmentCorrectionRows(p.premium_adjustments);updateCorrectionPreview()}});
document.addEventListener('input',e=>{if(e.target.closest('#correctionEditor'))updateCorrectionPreview()});document.addEventListener('change',e=>{if(e.target.closest('#correctionEditor'))updateCorrectionPreview()});
$('resetCorrection')?.addEventListener('click',async()=>{const doc=state.docs.find(d=>d.id===$('correctionSelect').value);if(!doc)return;try{const result=await api(`/api/documents/${doc.id}/correction/reset`,{method:'POST'});doc.policy=result.policy;doc.has_manual_corrections=false;renderDocs();renderExtraction();renderCorrection();if(state.docs.length>=2){await runComparison();showView('correction');renderCorrection()}toast('Restored original extracted values and refreshed calculations.')}catch(err){toast(err.message)}});
$('saveCorrection')?.addEventListener('click',async()=>{const doc=state.docs.find(d=>d.id===$('correctionSelect').value);if(!doc)return toast('Select a document first.');const btn=$('saveCorrection');btn.disabled=true;btn.textContent='Saving & recalculating…';try{const policy=readCorrectionForm();const result=await api(`/api/documents/${doc.id}/correction`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({policy})});doc.policy=result.policy;doc.has_manual_corrections=true;renderDocs();renderExtraction();renderCorrection();state.comparison=null;$('exportPdf').disabled=true;$('exportExcel').disabled=true;$('exportBtn').disabled=true;$('executiveContent').classList.add('hidden');$('executiveEmpty').classList.remove('hidden');if(state.docs.length>=2){await runComparison();showView('correction');renderCorrection();toast('Corrections saved. Premiums and comparison refreshed.')}else{toast('Corrections saved. Upload another policy to compare updated results.')}}catch(err){toast(`Could not save corrections: ${err.message}`)}finally{btn.disabled=false;btn.textContent='Save corrections & recalculate'}});
