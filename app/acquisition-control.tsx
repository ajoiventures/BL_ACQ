'use client';
import {useEffect,useRef,useState} from 'react';
import Link from 'next/link';
import CollegeParkBaseline from './college-park-baseline';
import StrategyLibrary from './strategy-library';
import CollegeParkMap from './college-park-map';
type RunSource='retained'|'orange_2026_final_roll'|'seminole_2026_final_roll'|'lake_2026_final_roll'|'osceola_2026_final_roll'|'volusia_2026_final_roll'|'demo';
const sourceLabels:Record<RunSource,string>={lake_2026_final_roll:'Lake County final assessment roll (research)',osceola_2026_final_roll:'Osceola County final assessment roll (research)',volusia_2026_final_roll:'Volusia County final assessment roll (research)',seminole_2026_final_roll:'Seminole County final assessment roll (research)',demo:'Synthetic training sample',retained:'Retained parcel pilot',orange_2026_final_roll:'Orange County final assessment roll (public sample)'};
type BatchReceipt={backend?:string;start?:number;end?:number;compute_s?:number;transfer_in_s?:number|null;transfer_out_s?:number|null;cuda_live_input_output_bytes?:number|null;counts:Record<string,number>};
type WorkerTask={run_id:string;state:string;committed_batches:number;requested_batches:number};
type Run={id:string;snapshot_source?:RunSource;state:string;cursor:number;total:number;version:number;backend:string;actual_backend?:string|null;error:string|null;offer_ready?:number;batches?:BatchReceipt[]};
type Parcel={parcel_key:string;reported_units?:number|null;source_feature_ids:string[];source_use_codes?:string[];source_observations?:{use_code?:string}[];college_park_spine_match?:boolean;run_result:null|{screen:string;reason:string;features?:{corridor_spine_match?:boolean}}};
type Cohort={id:string;total:number;manifest:{source_manifest:{research_quarantine_required?:boolean;synthetic?:boolean};filters:{source_city:string;source_use_code:string;reported_units?:number}}};
type CountyPoint = {
  latitude: number;
  longitude: number;
  crs: string;
  kind: string;
};
type RecordedSale = {
  clerk_reference: string | null;
  sale_month: string;
  reported_consideration_dollars: number | null;
};
type Evidence={source_context?:{county_internal_point?:CountyPoint|null;recorded_sales?:RecordedSale[]};parcel_key:string;record_sha256:string;source_reported_values:Record<string,string[]>;conflicting_fields:string[];next_action:string;verification:string;decision_gates?:Partial<Record<'buyable'|'fundable'|'sellable',string>>};
type Preparation={run_id:string;expected_version:number;context_sha256:string;source:string;parcel_evidence:{
 parcel_key:string;record_sha256:string;knowledge_cutoff:string;reviewed_metrics:Record<string,{state:string;value:number|string|null}>
}};
type Page={items:Parcel[];matches:number;offset:number;next_cursor?:string|null;manifest:{sources?:{path:string;sha256:string}[];snapshot_source?:string;inventory_sha256?:string}};
async function api(path='',body?:unknown,root='/api/acquisition-runs'){const r=await fetch(root+path,body===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:JSON.stringify(d.detail));return d;}
function ParcelSourceObservations({context}: {context: Evidence['source_context']}) {
  const point = context?.county_internal_point;
  const sales = context?.recorded_sales ?? [];
  const dollars = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
  return <details>
    <summary>Location and recorded transfers</summary>
    {point ? <p>Orange County Property Appraiser internal point ({point.crs}) · {point.latitude.toFixed(6)}, {point.longitude.toFixed(6)}.</p>
      : <p>County parcel location unavailable in this run.</p>}
    {sales.length ? <table>
      <caption>FDOR reported transfers</caption>
      <thead><tr><th scope="col">Month</th><th scope="col">Clerk reference</th><th scope="col">Reported consideration</th></tr></thead>
      <tbody>{sales.map((sale, index) => <tr key={index}>
        <td>{sale.sale_month}</td>
        <td>{sale.clerk_reference ?? 'Unavailable'}</td>
        <td>{sale.reported_consideration_dollars === null ? 'Unknown' : dollars.format(sale.reported_consideration_dollars)}</td>
      </tr>)}</tbody>
    </table> : <p>Recorded transfer observations unavailable in this run.</p>}
  </details>;
}

export default function AcquisitionControl(){
 const [runs,setRuns]=useState<Run[]>([]),[run,setRun]=useState<Run|null>(null),[page,setPage]=useState<Page|null>(null),[query,setQuery]=useState(''),[backend,setBackend]=useState('cpu_reference'),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const [reportedUnits,setReportedUnits]=useState('');
 const appliedSearch=useRef({query:'',units:''});
 const [city,setCity]=useState(''),[code,setCode]=useState(''),[cohort,setCohort]=useState<Cohort|null>(null),[evidence,setEvidence]=useState<Evidence|null>(null);
 const [preparation,setPreparation]=useState<Preparation|null>(null);
 const [source,setSource]=useState<RunSource>('retained'),[sources,setSources]=useState<RunSource[]>([]);
 const [workerStatus,setWorkerStatus]=useState<{key:string;task:WorkerTask|null;error?:string}|null>(null);
 const [workerRefresh,setWorkerRefresh]=useState(0);
 const runId=run?.id;
 const workerStatusKey=runId?runId+':'+run.version+':'+workerRefresh:'';
 useEffect(()=>{
  if(!runId)return;
  let active=true;
  api('/'+runId+'/worker-task').then(({task})=>{
   if(active)setWorkerStatus({key:workerStatusKey,task});
  }).catch(error=>{
   if(active)setWorkerStatus({key:workerStatusKey,task:null,error:error.message});
  });
  return()=>{active=false;};
 },[runId,workerStatusKey]);
 const currentWorkerStatus=workerStatus?.key===workerStatusKey?workerStatus:null;
 const stop=useRef(false);const startKey=useRef('');const startInput=useRef('');
 useEffect(()=>{api().then(setRuns).catch(e=>setError(e.message));api('/sources').then(d=>{setSources(d.sources);if(d.sources[0]==='demo'){setSource('demo');setBackend('cpu_reference');}}).catch(e=>setError(e.message));return()=>{stop.current=true}},[]);
 async function readPage(r:Run,q=appliedSearch.current.query,offset=0,units=appliedSearch.current.units,cursor?:string){
  setPage(null);
  const params=new URLSearchParams({q});
  if(cursor)params.set('cursor',cursor);
  else params.set('offset',String(offset));
  if(units)params.set('reported_units',units);
  const result:Page=await api('/'+r.id+'/properties?'+params);
  setPage({...result,offset});
  appliedSearch.current={query:q,units};
 }
 async function perform(fn:()=>Promise<void>){setBusy(true);setError('');try{await fn();setRuns(await api());}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 async function select(id:string){setCohort(null);setEvidence(null);setPage(null);await perform(async()=>{const r=await api('/'+id);setRun(r);await readPage(r);})}
 async function start(cohortId?:string){setEvidence(null);await perform(async()=>{const selectedSource=cohortId?'retained':source;const signature=backend+'|'+selectedSource+'|'+(cohortId||'full');if(!startKey.current||startInput.current!==signature){startKey.current=crypto.randomUUID();startInput.current=signature;}const r=await api('',{request_id:startKey.current,backend,batch_size:1000,cohort_id:cohortId||null,snapshot_source:selectedSource});startKey.current='';setRun(r);await readPage(r);})}
 async function step(action:string,continuous=false){if(!run)return;stop.current=false;await perform(async()=>{let r=run;do{r=await api('/'+r.id+'/step',{version:r.version,action});setRun(r);if(!continuous||stop.current||!['READY','RUNNING'].includes(r.state))break;}while(true);await readPage(r);})}
 const canFreeze=!!page;
 async function freeze(){if(!run||!canFreeze)return;await perform(async()=>{setCohort(await api('',{run_id:run.id,city:page?.manifest.snapshot_source==='demo'?'':city,use_code:page?.manifest.snapshot_source==='demo'?'':code,reported_units:appliedSearch.current.units?Number(appliedSearch.current.units):null},'/api/acquisition-cohorts'));startKey.current='';});}
 async function inspect(key:string){
  if(!run)return;
  await perform(async()=>{
   setEvidence(null);
   setPreparation(null);
   const id='/'+run.id;
   const record:Evidence=await api(id+'/evidence/'+encodeURIComponent(key));
   setEvidence(record);
   const context:Preparation=await api(id+'/preparation-context?parcel_key='+encodeURIComponent(key));
   if(context.run_id!==run.id||context.parcel_evidence.parcel_key!==key||
      context.parcel_evidence.record_sha256!==record.record_sha256){
    throw Error('Preparation context no longer matches the selected parcel.');
   }
   setPreparation(context);
  });
 }
 const parcelPreparation=preparation?.run_id===run?.id&&
  preparation?.parcel_evidence.parcel_key===evidence?.parcel_key?preparation:null;
 const enabled=run&&['READY','RUNNING'].includes(run.state);
 const scheduled=currentWorkerStatus?.task;
 const workerActive=scheduled&&['QUEUED','RUNNING','PAUSED'].includes(scheduled.state);

 const batches=run?.batches??[];
 const receiptsCoverProgress=!!run&&batches.reduce(
  (end,batch)=>end>=0&&batch.start===end&&typeof batch.end==='number'&&batch.end>end?batch.end:-1,0
 )===run.cursor;
 const batchCount=(field:string)=>receiptsCoverProgress&&batches.every(
  batch=>Number.isSafeInteger(batch.counts?.[field])&&batch.counts[field]>=0
 )?batches.reduce((total,batch)=>total+batch.counts[field],0):null;
 const reportedCounts=[2,3,4].map(units=>batchCount('reported_'+units));
 const latestBatch=batches.at(-1);
 const seconds=(value:number|null|undefined)=>value==null?'Unavailable':value.toFixed(4)+' s';
 const unknownUnitsCount=batchCount('unknown');
 return <>{sources.includes('retained')&&<CollegeParkBaseline domain="COMMERCIAL"/>}<section className="panel"><h2>Acquisition Control Center · retained parcel pilot</h2><p>Start with site inventory and synthesis in Cities & Planning; inspect a selected parcel below to discover site-derived paths. Research only. Parcel coverage depends on the selected source. Legal units and financial inputs are unknown. No offers are authorized.</p>{source==='demo'&&<p>Synthetic parcel records for testing the workflow.</p>}{sources.length>1&&<label>Source <select disabled={busy} value={source} onChange={e=>setSource(e.target.value as RunSource)}>{sources.map(id=><option key={id} value={id}>{sourceLabels[id]}</option>)}</select></label>} <label>Requested executor <select disabled={busy} value={backend} onChange={e=>{setBackend(e.target.value);startKey.current=''}}><option value="cuda">CUDA (no fallback)</option><option value="cpu_reference">CPU reference</option></select></label> <button className="primary" disabled={busy||!sources.includes(source)} onClick={()=>{setCohort(null);void start()}}>Create run</button> <label>Saved run <select disabled={busy} value={run?.id||''} onChange={e=>e.target.value&&select(e.target.value)}><option value="">Select checkpoint</option>{runs.map(r=><option key={r.id} value={r.id}>{r.snapshot_source ? (sourceLabels[r.snapshot_source] ?? r.snapshot_source) + ' · ' : ''}{r.id.slice(0,8)} · {r.state} · {r.cursor.toLocaleString()}/{r.total.toLocaleString()}</option>)}</select></label>{error&&<p role="alert">{error}</p>}{run&&<><h3>{run.state} · {run.cursor.toLocaleString()} / {run.total.toLocaleString()}</h3><progress value={run.cursor} max={run.total}/><p>Requested: {run.backend} · Actual: {run.actual_backend||'Not executed'} </p><p>{Math.max(0,run.total-run.cursor).toLocaleString()} awaiting processing · {unknownUnitsCount===null?'Unknown lawful-unit count unavailable':unknownUnitsCount.toLocaleString()+' processed with unknown lawful units'}{run.offer_ready!==undefined&&<> · {run.offer_ready.toLocaleString()} offer ready</>}</p><p>Assessor-reported units in processed parcels: {reportedCounts.map((count,index)=><span key={index}>{index>0?' · ':''}{index+2} units: {count?.toLocaleString()??'Unknown'}</span>)}</p>{latestBatch&&<details><summary>Latest committed batch</summary><p>Executor {latestBatch.backend??'Unknown'} · Compute {seconds(latestBatch.compute_s)}</p>{latestBatch.backend==='cuda'&&<p>Upload {seconds(latestBatch.transfer_in_s)} · Readback {seconds(latestBatch.transfer_out_s)} · {latestBatch.cuda_live_input_output_bytes==null?'GPU memory unavailable in this receipt':latestBatch.cuda_live_input_output_bytes.toLocaleString()+' bytes in live GPU input and output arrays (excludes peak overhead)'}</p>}</details>}{run.error&&<p role="alert">{run.error}</p>}<button disabled={busy||!enabled} onClick={()=>step('advance')}>Run next batch</button> <button className="primary" disabled={busy||!enabled} onClick={()=>step('advance',true)}>Run pipeline</button> <button disabled={!busy} onClick={()=>{stop.current=true}}>Stop after batch</button> <button disabled={busy||!enabled} onClick={()=>step('pause')}>Pause</button> <button disabled={busy||!['PAUSED','FAILED'].includes(run.state)} onClick={()=>step('resume')}>Resume / retry</button> <button disabled={busy||['COMPLETED','CANCELLED'].includes(run.state)} onClick={()=>step('cancel')}>Cancel</button><p>Browser-run batches stop after this page closes. Scheduled worker tasks are managed separately.</p><details><summary>Scheduled worker task</summary><button type="button" onClick={()=>setWorkerRefresh(n=>n+1)}>Refresh worker status</button>{!currentWorkerStatus?<p role="status">Loading worker status…</p>:currentWorkerStatus.error?<p role="alert">{currentWorkerStatus.error}</p>:currentWorkerStatus.task?<p>{currentWorkerStatus.task.state} · {currentWorkerStatus.task.committed_batches} / {currentWorkerStatus.task.requested_batches} batches committed</p>:<p>No scheduled worker task for this run.</p>}</details></>}</section>{run&&<section className="panel" aria-labelledby="next-action-heading">
 <h2 id="next-action-heading">Today’s Actions</h2>
 {workerActive ? <p>Scheduled worker task {scheduled.state.toLowerCase()} · {scheduled.committed_batches} of {scheduled.requested_batches} batches committed.</p> :
  run.state==='FAILED'||run.state==='PAUSED' ? <button type="button" disabled={busy} onClick={()=>step('resume')}>Resume or retry this run</button> :
  run.state==='CANCELLED' ? <p>The run was cancelled. Select or create another run.</p> :
  enabled ? <button type="button" disabled={busy||!currentWorkerStatus||!!currentWorkerStatus.error} onClick={()=>step('advance')}>Process the next batch</button> :
  evidence ? <p>{evidence.next_action}</p> :
  <a href="#property-review">Review a screened parcel</a>}
 </section>}{run&&<section className="panel" id="property-review" tabIndex={-1}><h2>Property review queue</h2><details open><summary>Freeze source-reported cohort</summary><p>Reported unit filter from the last search: {appliedSearch.current.units||'Any'}.</p><p>Postal locality and use code are screening observations, not legal units or zoning. Both filters match the same source row.</p>{page?.manifest.snapshot_source!=='demo'&&<><label>Source locality <input disabled={busy} value={city} onChange={e=>{setCity(e.target.value);setCohort(null);startKey.current=''}}/></label> <label>Exact source use code <input disabled={busy} value={code} onChange={e=>{setCode(e.target.value);setCohort(null);startKey.current=''}}/></label></>} <button disabled={busy||!canFreeze} onClick={freeze}>Freeze cohort</button>{cohort&&<div><p>{cohort.total.toLocaleString()} distinct parcels · {cohort.id.slice(0,12)} · {cohort.manifest.filters.source_city||'All localities'} / {cohort.manifest.filters.source_use_code||'All codes'} · {cohort.manifest.filters.reported_units??'Any'} reported units</p><button disabled={busy||cohort.total===0} onClick={()=>start(cohort.id)}>Create run from cohort</button> {cohort.manifest.source_manifest.synthetic?<p>Demo parcel IDs have no authoritative QGIS join.</p>:cohort.manifest.source_manifest.research_quarantine_required?<p>QGIS export is unavailable pending source review.</p>:<><a href={'/api/acquisition-cohorts/'+cohort.id+'/qgis.csv'}>Export QGIS attributes (CSV)</a><p>No geometry supplied. Join to an authoritative county parcel layer using text identifiers.</p></>}</div>}</details><input aria-label="Parcel ID" disabled={busy} value={query} onChange={e=>setQuery(e.target.value)} placeholder="Search parcel ID"/><label>Reported units <select disabled={busy} value={reportedUnits} onChange={event=>setReportedUnits(event.target.value)}><option value="">Any</option><option value="2">2</option><option value="3">3</option><option value="4">4</option></select></label><button disabled={busy} onClick={()=>perform(()=>readPage(run,query,0,reportedUnits))}>Search</button>{page?<p>{page.matches.toLocaleString()} matching parcels.</p>:<p>{busy?'Loading parcel results…':'Parcel results unavailable.'}</p>}<table><thead><tr><th>Parcel key</th><th>Reported units</th><th>Use code</th><th>College Park spine sample</th><th>Screen</th></tr></thead><tbody>{page?.items.map(p=><tr key={p.parcel_key}><td><button disabled={busy} onClick={()=>inspect(p.parcel_key)}>{p.parcel_key}</button></td><td>{p.reported_units??'Unknown'}</td><td>{(p.source_use_codes ?? [...new Set(p.source_observations?.flatMap(row=>row.use_code?[row.use_code]:[]) ?? [])]).join(', ')||'Unknown'}</td><td>{(p.college_park_spine_match ?? p.run_result?.features?.corridor_spine_match) === true ? 'Matched' : 'Unverified'}</td><td>{p.run_result?p.run_result.screen+' · '+p.run_result.reason:'Not processed'}</td></tr>)}</tbody></table><button disabled={busy||!page||page.offset===0} onClick={()=>perform(()=>readPage(run,appliedSearch.current.query,Math.max(0,(page?.offset||0)-25)))}>Previous</button> <button disabled={busy||!page||page.offset+25>=page.matches} onClick={()=>perform(()=>readPage(run,appliedSearch.current.query,(page?.offset||0)+25,appliedSearch.current.units,page?.next_cursor??undefined))}>Next</button>{evidence&&<section><h3>Deal Workspace · {evidence.parcel_key}</h3><p>{evidence.verification} · legal units and financial inputs unknown.</p>{Object.entries(evidence.source_reported_values).map(([k,v])=><p key={k}>{k}: {v.join(' | ')||'Unknown'}</p>)}<ParcelSourceObservations context={evidence.source_context}/><p>Conflicting fields: {evidence.conflicting_fields.join(', ')||'None observed'}</p><dl>{(['buyable','fundable','sellable'] as const).map(gate=><div key={gate}><dt>{gate[0].toUpperCase()+gate.slice(1)}</dt><dd>{evidence.decision_gates?.[gate]??'Unknown'}</dd></div>)}</dl><p><strong>Next action</strong> {evidence.next_action}</p><small>Record SHA-256: {evidence.record_sha256}</small> {parcelPreparation&&<details><summary>Preparation evidence revision</summary>
 <p>{parcelPreparation.expected_version===run.version?'Current run revision':'Run updated. Reopen this parcel to refresh its preparation context.'}</p>
 <p>Knowledge cutoff {parcelPreparation.parcel_evidence.knowledge_cutoff}</p>
 <ul>{Object.entries(parcelPreparation.parcel_evidence.reviewed_metrics).map(([metric,projection])=><li key={metric}>
 {metric.replaceAll('_',' ')} · {projection.state} · {projection.value??'Unknown'}</li>)}</ul>
 <p style={{overflowWrap:'anywhere'}}>Context SHA-256 <code>{parcelPreparation.context_sha256}</code></p></details>}</section>}<details><summary>Source lineage</summary>{page?.manifest.snapshot_source==='orange_2026_final_roll'&&<><p>Orange County final assessment roll · public development sample</p><p>Reported units come from the assessor. Lawful unit counts and verified financial inputs are still needed.</p>{page.manifest.inventory_sha256&&<small>Inventory SHA-256: {page.manifest.inventory_sha256}</small>}</>}{page?.manifest.sources?.map(s=><p key={s.path}>{s.path} · {s.sha256}</p>)}</details><Link href="/cities-planning">Cities & Planning</Link> · <Link href="/swarm">Work tickets</Link></section>}{sources.includes('retained')&&<><CollegeParkMap onReview={run && !busy && page?.manifest.snapshot_source==='orange_2026_final_roll' ? parcelId=>{
  document.getElementById('property-review')?.focus();
  void inspect('12095:'+parcelId);
 } : undefined}/><StrategyLibrary key={(run?.id||'none')+':'+(evidence?.parcel_key||'none')} runId={run?.id} parcelKey={evidence?.parcel_key}/></>}</>;
}
