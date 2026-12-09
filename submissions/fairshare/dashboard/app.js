"use strict";
const $ = id => document.getElementById(id);
const unknown = "Onbekend";
const number = new Intl.NumberFormat("nl-NL", {maximumFractionDigits: 6});
const date = new Intl.DateTimeFormat("nl-NL", {dateStyle:"medium", timeStyle:"medium", timeZone:"Europe/Amsterdam"});
const names = {ministerie:"Ministerie", uitvoering:"Uitvoering", provincie:"Provincie", gemeenten:"Gemeenten"};
const states = {reserved:"Gereserveerd", queued:"Wachtrij", running:"In uitvoering", completed:"Afgerond", rejected:"Geweigerd", failed:"Mislukt", cancelled:"Geannuleerd", unknown:"Uitkomst onbekend"};
const statuses = {ready:"Gereed", degraded:"Beperkt", unavailable:"Onbereikbaar", unconfigured:"Niet geconfigureerd", unknown:"Onbekend"};
const reasons = {accepted:"Toegelaten",policy_denied:"Beleid verbiedt route",unauthorized:"Niet geautoriseerd",invalid_request:"Ongeldige aanvraag",deadline_expired:"Deadline verstreken",duplicate_attempt:"Dubbele poging",capacity_exhausted:"Capaciteit uitgeput",queue_full:"Wachtrij vol",local_protection:"Eigen dienstverlening beschermd",critical_reserve:"Kritieke reserve beschermd",fair_share_wait:"Wacht op eerlijk aandeel",budget_exhausted:"Budget uitgeput",provider_unavailable:"Provider niet beschikbaar",provider_error:"Providerfout",outcome_unknown:"Uitkomst niet bevestigd",completed:"Afgerond",cancelled:"Geannuleerd"};
const measurements = {simulator:"Simulator (referentiemodel)",gateway_clock:"Gatewayklok",provider_response:"Providerrespons",gpu_telemetry:"GPU-telemetrie"};
const usageSources = {estimated:"Geschat",provider_reported:"Provider gerapporteerd",unavailable:"Niet beschikbaar"};
const labels = v => v == null ? unknown : String(v);
const num = (v, suffix="") => {
  if(typeof v!=="number"||!Number.isFinite(v))return unknown;
  // Do not turn a nonzero sub-micro amount into a displayed zero.
  return (v!==0&&Math.abs(v)<0.000001?v.toExponential(3).replace(".",","):number.format(v))+suffix;
};
const money = v => num(v," EUR");
const time = v => v == null || !Number.isFinite(Date.parse(v)) ? unknown : date.format(new Date(v))+" NL";
const org = v => names[v] || labels(v);
const measurement = v => measurements[v] || unknown;
function el(tag, text, cls){
  const node=document.createElement(tag);
  if(text!==undefined && text!==null) node.textContent=String(text);
  if(cls) node.className=cls;
  return node;
}
function append(parent,...children){ parent.append(...children);return parent; }
function replace(id,...nodes){
  const host=$(id), active=document.activeElement;
  const region=active?.classList.contains("table-wrap") && host.contains(active);
  const x=region?active.scrollLeft:0;
  host.replaceChildren(...nodes);
  if(region){
    const next=host.querySelector(".table-wrap");
    if(next){next.focus({preventScroll:true});next.scrollLeft=x;}
  }
}
function empty(text){ return el("div",text,"empty"); }
function tag(text,cls=""){return el("span",text,"tag"+(cls?" "+cls:""));}
function dl(pairs){
  const d=el("dl");
  for(const [key,value] of pairs) append(d,el("dt",key),el("dd",value));
  return d;
}
function rowTop(title,badge){return append(el("div",null,"row-top"),el("h3",title),badge);}
function table(title, columns, rows, rowHeaders=false, emptyMessage="Geen records in deze snapshot. Volledig aanbod of verbruik blijft onbekend."){
  if(!rows.length) return empty(emptyMessage);
  const wrap=el("div",null,"table-wrap");wrap.tabIndex=0;wrap.setAttribute("role","region");wrap.setAttribute("aria-label",title+"; horizontaal scrollbaar indien nodig");
  const t=el("table"), header=el("tr");
  for(const column of columns){const th=el("th",column);th.scope="col";header.append(th);}
  append(t,append(el("thead"),header));
  const body=el("tbody");
  for(const row of rows){
    const tr=el("tr");
    row.forEach((value,i)=>{
      const cell=el(rowHeaders&&i===0?"th":"td");
      if(rowHeaders&&i===0)cell.scope="row";
      if(value instanceof Node)cell.append(value);else cell.textContent=value;
      tr.append(cell);
    });
    body.append(tr);
  }
  return append(wrap,append(t,body));
}
let snapshot=null, source=null, problem=null, loading=false;
const originFilter=$("origin-filter"), modeFilter=$("mode-filter");
function passesOrigin(orgId){return !originFilter.value||originFilter.value===orgId;}
function passesMode(mode){return !modeFilter.value||modeFilter.value===(mode||"unknown");}
function matchingRequest(d,s){return s.requests.find(x=>x.attempt_id===d.attempt_id&&x.request_id===d.request_id&&x.origin_org===d.origin_org);}
function attemptLabel(r,s){return (s.fixture?"Fixture · ":"")+r.execution_mode;}

function isStale(s, now=Date.now()){
  const timestamp=Date.parse(s.generated_at);
  return !Number.isFinite(timestamp) || timestamp>now+5000 || now-timestamp>s.stale_after_s*1000;
}
function freshProvider(p,s){
  if(s.fixture || problem || isStale(s) || p.observed_at==null) return false;
  const t=Date.parse(p.observed_at);
  return t<=Date.now()+5000 && Date.now()-t<=s.stale_after_s*1000;
}
function updateFreshness(){
  const s=snapshot;
  $("source-name").textContent=source==="fixture"?"Synthetische fixture":source==="runtime"?"Runtimebron":"Bron onbekend";
  const connection=$("connection"), notice=$("notice");
  const text=problem?"Storing · "+problem:s?"Snapshot ontvangen":loading?"Verbinding controleren":"Geen snapshot";
  if(connection.textContent!==text) connection.textContent=text;
  let msg,cls;
  if(problem){msg="STORING · "+(s?"Laatste bekende snapshot, verouderd. ":"Geen bruikbare snapshot. ")+problem+" · Geen terugval op voorbeelddata.";cls="bad";}
  else if(!s&&loading){msg="LADEN · Snapshot ophalen…";cls="";}
  else if(!s){msg="Geen bruikbare snapshot beschikbaar.";cls="warn";}
  else if(s.fixture){msg="VOORBEELDDATA · Synthetische fixture, geen uitgevoerde run. "+(isStale(s)?"Verouderde historische snapshot.":"Geen live bewijs.");cls="warn";}
  else if(isStale(s)){msg="VEROUDERD · Snapshot buiten versheidsgrens of tijdstip ligt in de toekomst. Geen actuele toestand bevestigd.";cls="warn";}
  else {msg="RUNTIME · Actuele snapshot ontvangen. Een afgeronde live providerrespons is alleen gemeld bewijs van de producer, niet onafhankelijk geverifieerd.";cls="";}
  if(notice.textContent!==msg) notice.textContent=msg;
  notice.className="notice"+(cls?" "+cls:"");
  const sticky=$("top-source");
  const stickyText=problem?"Storing · data niet actueel":!s?(loading?"Bron laden…":"Geen snapshot"):s.fixture?"Fixture · voorbeelddata":isStale(s)?"Runtime · verouderd":"Runtime · actueel";
  if(sticky.textContent!==stickyText)sticky.textContent=stickyText;
  sticky.className="top-source"+(problem?" bad":(!s||s.fixture||isStale(s))?" warn":"");
  if(s){
    replace("metadata",dl([["Routermodus",s.routing_mode],["Laatste update",time(s.generated_at)],["Dataversheid",problem||isStale(s)?"Verouderd / onbekend":"Binnen grens"],["Snapshotleeftijd",Date.parse(s.generated_at)>Date.now()?unknown:num(Math.floor((Date.now()-Date.parse(s.generated_at))/1000)," s")],["Versheidsgrens",num(s.stale_after_s," s")],["Meetperiode","Onbekend (niet geleverd)"],["Run-ID",s.run_id],["Commit",labels(s.commit_sha)],["Beleid",s.policy_version]]));
    for(const node of document.querySelectorAll("[data-provider-index]")){
      const p=s.providers[Number(node.dataset.providerIndex)];
      if(!p) continue;
      const fresh=freshProvider(p,s);
      node.textContent=(statuses[p.status]||unknown)+(s.fixture?" · fixture":fresh?"":" · niet actueel");
      node.className="tag"+(p.status==="unavailable"?" bad":p.status==="unconfigured"||p.status==="degraded"||!fresh?" warn":p.status==="ready"?" good":"");
    }
  } else replace("metadata",dl([["Routermodus",unknown],["Laatste update",unknown],["Dataversheid",unknown],["Meetperiode",unknown]]));
}
function providerName(id,s){
  if(id==null)return unknown;
  if(id==="greenpt-eu")return "GreenPT EU";
  const p=s.providers.find(x=>x.id===id);
  return p?.owner_org ? org(p.owner_org)+" · "+id : id;
}
function renderRouteOverview(s){
  if(!s.decisions.length){replace("route-overview",empty("Geen beslisrecords ontvangen; toegestane routes onbekend."));return;}
  const destinations=[...Object.keys(names),"greenpt-eu","other","none"];
  const destLabel={...names,"greenpt-eu":"GreenPT EU",other:"Overig / onbekend",none:"Geen bestemming"};
  const destination=id=>{
    if(id===null)return "none";
    if(id==="greenpt-eu")return id;
    const owner=s.providers.find(p=>p.id===id)?.owner_org;
    return Object.hasOwn(names,owner)?owner:"other";
  };
  const matrix=new Map();
  function record(origin,dest,type){
    const key=origin+"|"+dest;
    if(!matrix.has(key))matrix.set(key,{chosen:0,excluded:0,denied:0});
    matrix.get(key)[type]++;
  }
  for(const d of s.decisions){
    if(d.allowed&&d.selected_provider_id!==null)record(d.origin_org,destination(d.selected_provider_id),"chosen");
    if(!d.allowed)record(d.origin_org,destination(d.selected_provider_id),"denied");
    // Deduplicate repeated destination groups within one decision. A group represents decision records, not provider counts.
    for(const dest of new Set(d.excluded_provider_ids.map(destination)))record(d.origin_org,dest,"excluded");
  }
  const visibleDest=destinations.filter(d=>d!=="other"&&d!=="none"||[...matrix.keys()].some(k=>k.endsWith("|"+d)));
  const rows=Object.keys(names).map(origin=>[names[origin],...visibleDest.map(dest=>{
    const v=matrix.get(origin+"|"+dest);
    if(!v)return el("span","Niet gemeld","matrix-empty");
    const cell=el("div",null,"matrix-cell");
    if(v.chosen)cell.append(tag(num(v.chosen)+" gekozen","chosen"));
    if(v.excluded)cell.append(tag(num(v.excluded)+" uitgesloten","bad"));
    if(v.denied)cell.append(tag(num(v.denied)+" geweigerd","bad"));
    return cell;
  })]);
  replace("route-overview",table("Gemelde routes",["Herkomst → bestemming",...visibleDest.map(d=>destLabel[d])],rows,true));
}
function providerCard(p,s){
  const c=p.capacity, v=c.outstanding_work_units, max=c.limit_work_units;
  const box=el("div",null,"provider");
  const b=tag(statuses[p.status]||unknown); b.dataset.providerIndex=s.providers.indexOf(p);
  append(box,append(el("div",null,"row-top"),el("h4",p.id),b),
    el("div",num(v)+" / "+num(max)+" RWU","metric"),
    el("p","Uitstaand / limiet · "+measurement(c.measurement_source),"sub"));
  if(typeof v==="number"&&typeof max==="number"&&max>0){
    const meter=el("meter",null,"meter");meter.min=0;meter.max=max;meter.value=Math.min(v,max);
    meter.setAttribute("aria-label","Uitstaand werk "+num(v)+" van "+num(max)+" referentiewerkeenheden");
    box.append(meter);
    if(v>max) box.append(el("p","Boven gemelde limiet","sub"));
  }
  append(box,dl([["Wachtrij",num(p.queued_requests," aanvragen")],["In uitvoering",num(p.in_flight_requests," aanvragen")],["Fysieke GPU's",num(c.physical_gpu_count)],["Budget resterend",money(p.budget_remaining_eur)],["Regio",labels(p.region)],["Modus",p.execution_mode+(s.fixture?" · fixture":"")],["Model",labels(p.model_id)],["Waargenomen",time(p.observed_at)]]));
  return box;
}
// User-triggered route illustration only; never simulate live network traffic.
const motionPreference=window.matchMedia("(prefers-reduced-motion: reduce)");
function updateMotion(){
  const allowed=Boolean($("route-preview").querySelector(".route-arrow[data-allowed]"));
  $("animate-routes").disabled=motionPreference.matches||!allowed;
  $("motion-status").textContent=motionPreference.matches?"Animatie uitgeschakeld wegens bewegingsvoorkeur.":!allowed?"Geen toegestane route om te illustreren.":"";
}
function renderRoutePreview(s){
  const cards=s.decisions.slice(0,3).map(d=>{
    const from=org(d.origin_org);
    const to=d.selected_provider_id==null?"Geen bestemming bevestigd":providerName(d.selected_provider_id,s);
    const arrow=el("span",d.allowed?"→":"⊘","route-arrow");
    arrow.setAttribute("aria-hidden","true");
    if(d.allowed&&d.selected_provider_id!=null)arrow.dataset.allowed="";
    const route=append(el("div",null,"route-line"),el("span",from,"route-node"),arrow,el("span",to,"route-node"));
    route.setAttribute("role","group");
    route.setAttribute("aria-label","Van "+from+" naar "+to);
    return append(el("div",null,"preview-card"),tag(d.allowed?"Toegestaan":"Geweigerd",d.allowed?"":"bad"),route,
      el("p",d.request_id+" · "+(reasons[d.reason_code]||d.reason_code),"sub"));
  });
  replace("route-preview",...(cards.length?cards:[empty("Geen gemelde routebeslissingen.")]));
  updateMotion();
}
$("animate-routes").addEventListener("click",()=>{
  if(motionPreference.matches)return;
  for(const arrow of $("route-preview").querySelectorAll(".route-arrow[data-allowed]")){
    arrow.classList.remove("route-motion");
    void arrow.offsetWidth;
    arrow.classList.add("route-motion");
  }
  $("motion-status").textContent="Route-illustratie getoond; geen live verkeer.";
});
motionPreference.addEventListener("change",updateMotion);

let autoRefresh=true;
function updateAutoRefresh(){
  const button=$("auto-refresh"), status=$("auto-refresh-status");
  button.disabled=source!=="runtime";
  button.setAttribute("aria-pressed",String(source==="runtime"&&autoRefresh));
  const text=source==="fixture"?"Niet actief in voorbeeldmodus.":source==="runtime"?(autoRefresh?"Aan · elke 5 seconden":"Gepauzeerd · handmatig verversen blijft mogelijk"):"Bron laden…";
  if(status.textContent!==text)status.textContent=text;
}
$("auto-refresh").addEventListener("click",()=>{
  autoRefresh=!autoRefresh;
  updateAutoRefresh();
  if(autoRefresh)refresh();
});

function render(s){
  renderRoutePreview(s);
  renderRouteOverview(s);
  const cards=[];
  for(const [id,name] of Object.entries(names)){
    const o=s.organisations.find(x=>x.id===id);
    const card=el("article",null,"org");
    append(card,el("p","ORGANISATIEGRENS","boundary"),el("h3",o?o.label:name+" · onbekend"),el("p","Eigen gateway → lokale uitvoering","sub"));
    if(o){
      const ps=s.providers.filter(p=>o.local_provider_ids.includes(p.id)&&p.owner_org===id);
      for(const p of ps) card.append(providerCard(p,s));
      if(!ps.length) card.append(empty("Lokale capaciteit onbekend; geen providerrecord."));
    }else card.append(empty("Geen organisatierecord ontvangen."));
    cards.push(card);
  }
  replace("orgs",...cards);
  const clouds=[];
  const gp=s.providers.find(p=>p.id==="greenpt-eu");
  const green=append(el("article",null,"cloud"),el("p","EU CLOUD / VERPLICHTE ADAPTER","eyebrow"),el("h3","GreenPT EU"));
  green.append(gp?providerCard(gp,s):empty("Geen GreenPT-providerrecord. Verbinding onbekend."));
  green.append(el("p",s.fixture?"Geen live connectiviteit geverifieerd.":"Een live modus alleen bewijst geen geslaagde provideroproep.","note"));clouds.push(green);
  for(const p of s.providers.filter(x=>x.kind==="commercial"&&x.id!=="greenpt-eu")){
    clouds.push(append(el("article",null,"cloud"),el("h3",p.id),providerCard(p,s)));
  }
  clouds.push(append(el("article",null,"future"),el("p","FEDERATIE / BELEID","eyebrow"),el("h3","Rechtstreekse routes"),el("p","Eigen, federatieve en externe bestemmingen zijn taakafhankelijk. Zie hieronder de gemelde routekeuzes en uitgesloten providers."),el("p","Bijzonder blijft bij de eigenaar; GreenPT-demo uitsluitend openbaar / synthetisch (ontwerpgrens).","note")));
  replace("cloud",...clouds);
  const counts=[];
  const unique=new Set(s.requests.map(r=>JSON.stringify([r.origin_org,r.request_id])));
  counts.push(append(el("div",null,"count"),el("strong",num(unique.size)),el("span","Zichtbare unieke aanvragen")));
  counts.push(append(el("div",null,"count"),el("strong",num(s.requests.length)),el("span","Zichtbare pogingrecords")));
  for(const [state,title] of Object.entries(states)){
    counts.push(append(el("div",null,"count"),el("strong",num(s.requests.filter(r=>r.state===state).length)),el("span",title+" · pogingen")));
  }
  replace("counts",...counts);
  $("work-note").textContent="Tellers betreffen uitsluitend zichtbare records (geen volledig aangeboden workload). Aangeboden referentiewerk, resterend totaal en tijdigheid: onbekend. Onbekende uitkomsten kunnen nog reserveringen vasthouden.";
  renderDetails(s);
  replace("share-data",table("Fair-sharegegevens",["Organisatie","Klasse","Gewicht","Gereserveerd (RWU)","Bediend (RWU)","Geleend (RWU)","Herkomst"],s.shares.map(x=>[org(x.org_id),x.tier,num(x.weight),num(x.reserved_work_units),num(x.served_work_units),num(x.borrowed_work_units),measurement(x.measurement_source)+(s.fixture?" · fixture":" · uitvoeringsmodus onbekend")])));
  const hybrid=s.fixture?null:s.errors.find(e=>e.code==="security_hybrid_profile");
  const errors=s.errors.filter(e=>e!==hybrid);
  $("security-profile").hidden=!hybrid;
  if(hybrid) replace("security-profile",append(el("article",null,"data-row"),el("h3","Gemeld hybride profiel"),el("p",hybrid.message)));
  else replace("security-profile");
  replace("errors",...(errors.length?errors.map(e=>append(el("article",null,"data-row"),rowTop(providerName(e.provider_id,s),tag(e.code,"warn")),el("p",e.message),el("p",s.fixture?"Fixture · geen runtimebewijs":"Uitvoeringsmodus niet geleverd","sub"))):[empty("Geen foutrecords gemeld; dit is geen bewijs dat alle providers gezond zijn.")]));
  updateFreshness();
}
function renderDetails(s){
  const filteredRequests=s.requests.filter(r=>passesOrigin(r.origin_org)&&passesMode(r.execution_mode));
  const filteredDecisions=s.decisions.filter(d=>passesOrigin(d.origin_org)&&passesMode(matchingRequest(d,s)?.execution_mode));
  const label=originFilter.value?org(originFilter.value):"Alle organisaties";
  const mode=modeFilter.value==="unknown"?"onbekende modus":modeFilter.value||"alle modi";
  $("filter-summary").textContent=label+" · "+mode+" · "+filteredRequests.length+" van "+s.requests.length+" pogingrecords";
  $("route-filter-summary").textContent=label+" · "+mode+" · "+filteredDecisions.length+" van "+s.decisions.length+" beslisrecords";
  const requests=filteredRequests.map(r=>{
    const reportedLive=!s.fixture&&r.execution_mode==="live"&&r.measurement_source==="provider_response"&&r.state==="completed";
    const card=el("article",null,"data-row");
    append(card,rowTop(r.request_id,tag(states[r.state]||unknown,r.state==="rejected"||r.state==="failed"?"bad":r.state==="unknown"?"warn":"")),
      el("p",org(r.origin_org)+" → "+providerName(r.provider_id,s)+" · "+r.data_class+" / "+r.tier),
      el("p",attemptLabel(r,s)+" · "+measurement(r.measurement_source)+(reportedLive?" · live providerrespons gemeld (producer)":""),"sub"),
      append(el("div",null,"details-grid"),
        dl([["Poging",r.attempt_id],["Reden",reasons[r.reason_code]||r.reason_code],["Beleid",r.policy_version],["Modelprofiel",r.model_profile],["Model",labels(r.model_id)]]),
        dl([["Reservering",num(r.reserved_work_units," RWU")],["Geschatte input",num(r.input_tokens_estimate," tokens")],["Max. output",num(r.max_output_tokens," tokens")],["Deadline",time(r.deadline)]]),
        dl([["Gereserveerd om",time(r.reserved_at)],["Gestart om",time(r.started_at)],["Geëindigd om",time(r.finished_at)]])));
    return card;
  });
  replace("requests",...(requests.length?requests:[empty(s.requests.length?"Geen pogingrecords voor dit filter.":"Geen pogingrecords ontvangen.")]));
  const decisions=filteredDecisions.map(d=>{
    const p=s.providers.find(x=>x.id===d.selected_provider_id);
    const r=matchingRequest(d,s);
    let kind=unknown;
    if(d.selected_provider_id==="greenpt-eu")kind="EU-cloud";
    else if(p?.owner_org)kind=p.owner_org===d.origin_org?"Lokaal":"Rechtstreekse federatie";
    const card=el("article",null,"data-row");
    append(card,rowTop(d.request_id,tag(d.allowed?"Toegestaan":"Geweigerd",d.allowed?"":"bad")),
      append(el("div",null,"route-line"),el("span",org(d.origin_org),"route-node"),el("span",d.allowed?"→":"⊘","route-arrow"),el("span",d.selected_provider_id==null?"Geen bestemming bevestigd":providerName(d.selected_provider_id,s),"route-node"),tag(d.allowed?kind:"Niet toegelaten")),
      el("p",(reasons[d.reason_code]||d.reason_code)+" ("+d.reason_code+")"),
      el("p","Routeruitleg (eventuele verwachtingen en kosten zijn schattingen, geen TTFT of factuur): "+d.explanation,"sub"),
      dl([["Poging",d.attempt_id],["Modus",r?attemptLabel(r,s):unknown],["Uitgesloten",d.excluded_provider_ids.length?d.excluded_provider_ids.map(id=>providerName(id,s)).join(", "):"Geen gemeld"],["Overige toegelaten bestemmingen","Onbekend (niet geleverd)"]]));
    return card;
  });
  replace("decisions",...(decisions.length?decisions:[empty(s.decisions.length?"Geen routingbeslissingen voor dit filter.":"Geen routingbeslissingen gemeld.")]));
  replace("usage-data",table("Token- en kostengegevens",["Poging / modus","Input geschat","Input werkelijk","Output werkelijk","Bron tokens","Kosten (EUR)","Tariefversie"],filteredRequests.map(r=>[r.attempt_id+" / "+(s.fixture?"fixture · ":"")+r.execution_mode,num(r.input_tokens_estimate),num(r.usage.input_tokens_actual),num(r.usage.output_tokens_actual),usageSources[r.usage.usage_source]||unknown,num(r.usage.cost_eur),labels(r.usage.tariff_version)]),false,s.requests.length?"Geen token- of kostengegevens voor dit filter.":"Geen pogingrecords in deze snapshot."),
    el("p","Kostengrondslag: gerapporteerd kostbedrag + tariefversie. Het contract heeft geen afzonderlijke kostenbron; tokenbron is niet automatisch kostenbron. Geen totaal of verrekening afgeleid.","note"));
}
function renderUnknown(){
  $("security-profile").hidden=true;
  replace("security-profile");
  for(const id of ["route-preview","route-overview","orgs","cloud","counts","requests","decisions","share-data","usage-data","errors"]) replace(id,empty("Onbekend · geen geldige snapshot."));
  $("work-note").textContent="Geen gegevens om aanvraag- of pogingtellers te bepalen.";
  $("filter-summary").textContent="Geen geldige snapshot.";
  $("route-filter-summary").textContent="Geen geldige snapshot.";
  updateMotion();
  updateFreshness();
}
async function refresh(){
  if(loading) return;
  loading=true;$("refresh").disabled=true;updateFreshness();
  try{
    if(source===null){
      const config=await fetch("/api/config",{cache:"no-store"});
      if(!config.ok)throw Error("Bronconfiguratie onbereikbaar");
      source=(await config.json()).source;updateAutoRefresh();
    }
    const response=await fetch("/api/snapshot",{cache:"no-store"});
    const payload=await response.json();
    if(!response.ok)throw Error(payload.error||"Snapshot niet beschikbaar");
    if(payload.source!==source||!payload.snapshot||payload.snapshot.schema_version!=="0.1.0")throw Error("Ongeldige snapshotbron of contractversie");
    const unchanged=snapshot && JSON.stringify(snapshot)===JSON.stringify(payload.snapshot);
    snapshot=payload.snapshot;problem=null;
    if(unchanged)updateFreshness();else render(snapshot);
  }catch(e){
    problem=e.message||"Onbekende verbindingsfout";
    if(snapshot)updateFreshness();else renderUnknown();
  }finally{loading=false;$("refresh").disabled=false;updateFreshness();}
}
const evalModes=["naive","coordinated","fair-share"];
const evalLabels={"werkdag":"Werkdag","drukke-dag":"Drukke dag","storing-ministerie":"Storing ministerie","piek-uitvoering":"Piek uitvoering","netcongestie":"Netcongestie","handhaving":"Tijdkritische handhaving"};
const percent=new Intl.NumberFormat("nl-NL",{style:"percent",minimumFractionDigits:2,maximumFractionDigits:2});
function evalMetric(row){
  if(row?.metrics?.on_time_share!=null)return percent.format(row.metrics.on_time_share);
  if(row?.status==="not comparable")return "Niet vergelijkbaar";
  return row?.status==="evaluated"?"Onbekend":"Niet beschikbaar";
}
function renderEvaluation(data){
  const host=$("evaluation-output");
  if(data.source==="not_configured"){
    replace("evaluation-output",el("p","Geen afzonderlijke evaluatierapporten ingeladen.","note"));
    return;
  }
  $("comparison-default").hidden=true;
  const sourceCard=append(el("article",null,"eval-source"),
    el("p","OPGESLAGEN SIMULATIE / GEEN LIVE METING","eyebrow"),
    el("h3","Aandeel tijdig afgerond oorspronkelijk referentiewerk"),
    el("p","Noemer = AL het oorspronkelijk aangeboden referentiewerk, ook geweigerd, mislukt, geannuleerd, resterend en onbekend."),
    el("p","Uitgevoerde coderevisie: "+data.commit_sha+" · invoer-, werkmanifest- en rapporthashes gecontroleerd. De bron kan afwijken van de huidige runtime of fixture.","sub"));
  const summary=table("Vergelijkbare scenariorapporten",["Scenario / beleid","Aangeboden werk (fictieve ref.-GPU-s)",...evalModes],
    data.scenarios.map(s=>[(evalLabels[s.scenario]||s.scenario)+" · "+s.policy_version,num(s.offered_ref_work),...evalModes.map(m=>evalMetric(s.modes[m]))]),true);
  const detail=el("div",null,"eval-detail");
  const select=el("select");select.id="evaluation-scenario";
  const label=el("label","Bekijk effect op werk van elke organisatie");label.htmlFor=select.id;
  for(const s of data.scenarios){
    const option=el("option",evalLabels[s.scenario]||s.scenario);option.value=s.scenario;select.append(option);
  }
  function showDetail(){
    const s=data.scenarios.find(x=>x.scenario===select.value);
    const rows=Object.keys(names).map(orgId=>[names[orgId],...evalModes.map(m=>{
      const r=s.modes[m], g=r.by_org?.[orgId];
      return g?.on_time_share!=null?percent.format(g.on_time_share):evalMetric({status:r.status,metrics:null});
    })]);
    detail.replaceChildren(table("Tijdig afgerond werk per organisatie",["Herkomst",...evalModes],rows,true),
      el("p","Werk van de eigen gebruikers, ongeacht uitvoeringslocatie. Dit is geen fysieke GPU-belasting en geen meting van uitsluitend lokaal uitgevoerde taken.","note"));
  }
  select.addEventListener("change",showDetail);
  const control=append(el("div",null,"filter-panel"),append(el("div"),label,select));
  host.replaceChildren(sourceCard,summary,control,detail);
  showDetail();
}
async function loadEvaluation(){
  try{
    const response=await fetch("/api/evaluation",{cache:"no-store"});
    const data=await response.json();
    if(!response.ok)throw Error(data.error||"Evaluatiebron onleesbaar");
    if(data.source!=="not_configured"&&(data.source!=="saved_simulator_reports"||data.schema_version!=="0.1.0"))throw Error("Onbekende evaluatiebron");
    renderEvaluation(data);
  }catch(e){
    $("comparison-default").hidden=false;
    replace("evaluation-output",el("div","EVALUATIERAPPORTEN GEWEIGERD · "+(e.message||"Onbekende fout")+" · Geen vergelijking getoond.","notice bad"));
  }
}
$("refresh").addEventListener("click",refresh);
for(const control of [originFilter,modeFilter])control.addEventListener("change",()=>{if(snapshot)renderDetails(snapshot);});
renderUnknown();refresh();loadEvaluation();
setInterval(updateFreshness,1000);
setInterval(()=>{if(source==="runtime"&&autoRefresh)refresh();},5000);

// Native links keep browser history and keyboard behavior.
function updateNav(){
  const raw=location.hash||"#main";
  const current=["#shares","#comparison"].includes(raw)?"#work":raw;
  for(const a of document.querySelectorAll(".navigation a")){
    if(a.getAttribute("href")===current) a.setAttribute("aria-current","location");
    else a.removeAttribute("aria-current");
  }
}
window.addEventListener("hashchange",updateNav);
updateNav();
