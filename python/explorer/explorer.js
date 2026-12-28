"use strict";

const $ = id => document.getElementById(id);
const number = new Intl.NumberFormat("en-US",{maximumFractionDigits:3});
const fmt = n => n==null ? "—" : number.format(n);
const ns = n => n==null ? "—" : Math.abs(n)<10000 ? fmt(n)+" ns" : fmt(n/1e6)+" ms";
const signed = n => n==null ? "—" : (n>0 ? "+" : "")+ns(n);
const tone = n => n>0 ? "pos" : n<0 ? "neg" : "";
const elem = (tag,text,cls) => {
  const el=document.createElement(tag);
  if (text!=null) el.textContent=text;
  if (cls) el.className=cls;
  return el;
};
const append = (el,...children) => {el.append(...children);return el;};
const cell = v => v instanceof Node ? append(elem("td"),v) : elem("td",v ?? "—");
const row = (...values) => append(elem("tr"),...values.map(cell));
const table = (head,rows) => append(elem("table"),
  append(elem("thead"),append(elem("tr"),...head.map(s=>elem("th",s)))),
  append(elem("tbody"),...rows.map(r=>row(...r))));
const labels = {both_met:"Both met",both_missed:"Both missed",new_miss:"New miss",
  recovered:"Recovered",missing:"Missing",added:"Added",incomplete:"Incomplete"};
const badge = name => elem("span",labels[name] || name,"pill "+(name==="new_miss"?"pos":name==="recovered"?"neg":""));
const empty = (el,n) => {const r=row("No records for this selection.");r.firstChild.colSpan=n;el.replaceChildren(r);};
let catalog, active=0, selection=null, cursors=[null], more=null, offset=0, tableTicket=0, detailTicket=0, eventTicket=0;

async function api(method,params={}) {
  const query=new URLSearchParams({run:active,...params});
  const res=await fetch("/api/"+method+"?"+query);
  if(!res.ok) throw new Error("Unable to load "+method+" ("+res.status+"). Check the comparison and ID.");
  return res.json();
}
function showError(e){$("error").textContent=e.message;$("error").hidden=false;}
function task(promise){$("error").hidden=true;promise.catch(showError);}
function item(){return catalog.runs[active];}
function pairName(r){return r.runs.map(v=>v.label).join("  →  ");}
function card(label,main,note,cls=""){
  return append(elem("div",null,"stat"),elem("h3",label),elem("strong",main,cls),elem("div",note,"secondary"));
}
function requestLink(title,ref){
  const link=elem("button",title+"#"+ref.id+(ref.attempt?"/"+ref.attempt:""));
  link.onclick=()=>{
    $("find").value=ref.id;
    $("filter").value="";
    cursors=[null];
    task(list(ref.attempt));
  };
  return link;
}
function phases(tag){
  const box=$("phases");
  box.replaceChildren();
  box.hidden=!tag?.by_phase;
  box.open=false;
  if(box.hidden)return;
  const labels={finished:"Finished",decoding:"First token emitted",waiting_for_first:"Waiting for first token",
                action:"Forced dispatch",later:"Dispatched later"};
  const g=tag.by_phase;
  const active=["decoding","waiting_for_first"].reduce((n,k)=>n+(g[k]?.changed_latency??0),0);
  const flips=Object.values(g).reduce((n,r)=>n+r.new_miss+r.recovered,0);
  const rows=Object.entries(labels).filter(([k])=>g[k]).map(([k,name])=>{
    const p=g[k];
    return [name,fmt(p.attempts),fmt(p.compared),fmt(p.changed_latency),fmt(p.recovered),
      fmt(p.new_miss),p.example?requestLink("",p.example):"—"];
  });
  box.append(elem("summary","At "+ns(tag.send_ns)+" · "+fmt(active)+" earlier requests changed latency · "+
    fmt(flips)+" SLO outcomes switched"),
    elem("p","Groups use the original dispatch order. Earlier requests can still be affected until they finish. A changed latency means TTFT or E2E differed. Links show the first such request in each group.","note"),
    append(elem("div",null,"scroll"),table(["Original state","Attempts","Paired","Latency changed","Recovered","New miss","Inspect"],rows)));
}
function prefixOutcomes(r){
  const box=$("prefix-outcomes");
  const groups=r.runs.map(v=>v.prefix_outcomes);
  box.replaceChildren();
  box.hidden=!groups.some(g=>g?.visible_no_hit||g?.unseen_hit);
  box.open=false;
  if(box.hidden)return;
  const show=(g,key)=>g[key]?requestLink(fmt(g[key])+" · inspect ",g[key+"_example"]):"0";
  const rows=groups.map((g,i)=>[i?"After":"Before",...(g?
    [fmt(g.observed),fmt(g.visible),fmt(g.reused),show(g,"visible_no_hit"),show(g,"unseen_hit")]:
    Array(5).fill("—"))]);
  box.append(elem("summary","Prefix visibility and actual reuse differ · inspect requests"),
    elem("p","Compare the assigned worker at dispatch with cumulative token hits. Each link opens the lowest request ID in that group. A later hit may occur on re-entry.","note"),
    append(elem("div",null,"scroll"),table(["Run","Observed","Visible","Any hit","Visible but no hit","Hit without visible pages"],rows)));
}
function metrics(r){
  const c=r.crossing;
  const meets = [r.before,r.after].map(x=>x.ttft_samples-x.misses);
  $("label").textContent=pairName(r);
  $("scope").textContent=["Matched completions "+fmt(r.presence.paired || 0),
    ...(c.incomplete||c.added||c.missing?["Completed per run "+[r.before,r.after].map(x=>fmt(x.ttft_samples)).join(" → "),
      "Incomplete pairs "+fmt(c.incomplete||0)]:[]),
    ...Object.entries(r.thresholds_ns).filter(([,v])=>v!=null).map(([k,v])=>k.toUpperCase()+" ≤ "+ns(v)),
    r.matched_input?"Matched input digest":"Input digest unavailable"].join("   ·   ");
  const a=r.before,b=r.after;
  $("metrics").replaceChildren(
    card("Within SLO",meets.map(fmt).join(" → "),fmt(c.both_missed || 0)+" missed both"),
    card("New misses",fmt(c.new_miss || 0),fmt(c.recovered || 0)+" recovered",c.new_miss?"pos":""),
    card("After · p90 TTFT",ns(b.p90_ttft_ns),"Before  "+ns(a.p90_ttft_ns)),
    card("After · p90 E2E",ns(b.p90_e2e_ns),"Before  "+ns(a.p90_e2e_ns)));
  const tag=r.intervention, first=r.first_dispatch_change || r.first_placement_change;
  phases(tag);
  prefixOutcomes(r);
  const bar=$("factor");
  bar.replaceChildren(elem("b",tag?.verified?"Controlled reroute":"Observed comparison"));
  if(first){
    const title=r.first_dispatch_change?"First worker change":"First placement difference by send time";
    bar.append(requestLink(title+"  ",first));
  }
  if(!r.paired_decisions && !r.first_dispatch_change){
    bar.append(elem("span",r.paired_decisions===0?"No paired dispatch records. Decision order is unknown.":
                    "Dispatch coverage unavailable for this index."));
  } else if(!first){
    bar.append(elem("span","Same worker in "+fmt(r.paired_decisions)+" paired decisions"));
  }
  if(tag?.verified){
    bar.append(elem("span","Worker "+tag.original+" → "+tag.replacement+"   ·   "+
      "Changed later choices "+fmt(tag.later_proposals_changed)+"   ·   "+
      "Changed send times "+fmt(tag.send_changes)));
    if(tag.all_worker_views_checked)bar.append(elem("span","All worker views match through the intervention"));
    if(tag.first_changed_proposal)bar.append(requestLink("First later proposal change · original order  ",tag.first_changed_proposal));
  }else if(tag?.reason || !r.note){
    bar.append(elem("span",tag?.reason || "Inspect the first difference before testing an intervention."));
  }
  if(r.note) bar.append(elem("span","Experiment note · "+r.note));
  const change=r.event_comparison;
  if(change?.status==="changed"){
    const link=elem("button","First event difference · row "+fmt(change.equal_prefix+1));
    link.onclick=()=>openEventDifference(change.before?0:1);
    bar.append(link);
  }
  const choices=$("filter");
  choices.replaceChildren(new Option("All outcomes",""));
  for(const [key,count] of Object.entries(c)) choices.add(new Option(labels[key]+"  ·  "+fmt(count),key));
  $("csv").href="/impact.csv?run="+active;
}
function choose(id,attempt){
  selection=id+"/"+attempt;
  for (const tr of $("rows").children) tr.classList.toggle("selected",tr.dataset.key===selection);
  task(detail(id,attempt));
}
function resetRows(){
  cursors=[null]; $("rows").parentElement.parentElement.scrollTop=0;
  task(list());
}
async function list(attempt=null){
  const ticket=++tableTicket;
  const params={crossing:$("filter").value,...cursors.at(-1)};
  const value=$("find").value.trim();
  if(value && !/^\d+$/.test(value)) throw new Error("Enter a nonnegative request ID.");
  if(value) params.id=value;
  if(attempt!==null) params.focus_attempt=attempt;
  const data=await api("list",params);
  if(ticket!==tableTicket) return;
  $("rows").replaceChildren();
  $("range").textContent=data.rows.length+" shown";
  $("prev").disabled=cursors.length===1;
  $("next").disabled=!data.more;
  $("page").textContent="Page "+cursors.length;
  if(!data.rows.length){
    ++detailTicket;
    empty($("rows"),5);$("detail").replaceChildren(elem("h2","Select another request"));return;
  }
  for(const r of data.rows){
    const id="#"+r.id+(r.attempt?"/"+r.attempt:"");
    const tr=row(elem("button",id),
      (r.before_instance??"—")+" → "+(r.after_instance??"—"),
      elem("span",signed(r.delta_ttft_ns),tone(r.delta_ttft_ns)),
      elem("span",signed(r.delta_e2e_ns),tone(r.delta_e2e_ns)),badge(r.crossing));
    tr.dataset.key=r.id+"/"+r.attempt;
    tr.onclick=()=>choose(r.id,r.attempt);
    $("rows").append(tr);
  }
  const last=data.rows.at(-1);
  more={after:last.id,attempt:last.attempt};
  const first=data.rows[0];
  choose(first.id,first.attempt);
}
function workerView(el,detail){
  const samples=detail.decisions.filter(r=>r.workers);
  if(!samples.length)return;
  el.append(elem("h3","Candidate workers at dispatch"));
  for(const sample of samples){
    const box=elem("div",null,"worker-view"), side=sample.side?"After":"Before";
    const info=elem("p",null,"note"), content=elem("div",null,"scroll");
    const input=elem("input"), line=elem("code");
    input.type="number";
    input.min=0;
    input.max=sample.workers.length-1;
    input.value=sample.actual;
    input.setAttribute("aria-label",side+" worker ID");
    function render(){
      const worker=input.valueAsNumber;
      if(!Number.isInteger(worker)||worker<0||worker>=sample.workers.length){
        line.textContent="Select a worker between 0 and "+input.max+".";
        return;
      }
      line.textContent="--override '"+JSON.stringify({id:sample.id,instance:worker})+"'";
      const first=worker-worker%20;
      info.textContent=side+" · sampled at "+ns(sample.sample_ns)+" · "+fmt(sample.workers.length)+" workers";
      const rows=sample.workers.slice(first,first+20).map(([load,hit],idx)=>{
        const i=idx+first, link=elem("button","#"+i);
        link.onclick=()=>{input.value=i;render();};
        const flags=[];
        if(sample.proposed===i)flags.push("Proposed");
        if(sample.actual===i)flags.push("Assigned");
        return [link,fmt(load),fmt(hit),flags.join(" · ")];
      });
      content.replaceChildren(table(["Worker","Unfinished","Visible pages","Action"],rows));
    }
    input.oninput=render;
    render();
    box.append(info,content,append(elem("div",null,"choice"),elem("span","Test worker"),input,line));
    el.append(box);
  }
  el.append(elem("p","Enter a worker ID or choose a row. Copy one override into the original online command. Keep --views, replace any prior override and choose a new output folder. The viewer is read-only.","note"));
}
function chart(requests){
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 520 87");
  svg.setAttribute("class","timeline");
  svg.setAttribute("aria-label","Request latency from each send");
  function draw(name,attrs,label){
    const el=document.createElementNS(svg.namespaceURI,name);
    for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
    if(label!=null)el.textContent=label;
    svg.append(el);
  }
  const endOf=r=>r.finish_ns??r.cancel_ns;
  const span=Math.max(1,...requests.filter(d=>endOf(d)!=null).map(d=>endOf(d)-d.send_ns));
  for (const r of requests){
    const y=11+r.side*36;
    draw("text",{x:0,y:y+14},r.side?"After":"Before");
    const end=endOf(r);
    if(end==null)continue;
    const admitted=r.admit_ns??(r.cancel_ns!=null?end:r.send_ns);
    const parts=[r.send_ns,admitted,r.first_ns??r.observed_first_ns??end,end].map(t=>(t-r.send_ns)*351/span);
    ["queue","prompt","decode"].forEach((cls,i)=>{
      if(parts[i+1]>parts[i])draw("rect",{x:56+parts[i],y,width:parts[i+1]-parts[i],height:19,class:cls});
    });
    draw("text",{x:515,y:y+14,"text-anchor":"end"},r.cancel_ns!=null?"Cancelled":ns(end-r.send_ns));
  }
  return svg;
}
function eventRow(e){
  const state=e.state ? Object.entries(JSON.parse(e.state)).map(([k,v])=>k+"="+v).join("  ") : "—";
  const id=e.id==null?"—":e.id+(e.attempt==null?"":" / "+e.attempt);
  return [fmt(e.time_ns),e.source+" · "+e.event_id,e.kind,id,e.resource,
          [e.amount,e.unit].filter(v=>v!=null&&v!=="").join(" ") || "—",e.cause||"—",state];
}
function openEventDifference(side){
  $("event-form").reset();
  $("side").value=side;
  switchView("events",item().event_comparison.equal_prefix);
}
function compareEvents(){
  const box=$("event-compare"), change=item().event_comparison;
  box.replaceChildren();
  box.hidden=!change;
  if(!change)return;
  if(change.status!=="changed"){
    const text={unrecorded:"Neither run recorded events.",empty:"Both event logs are empty.",
      equal:fmt(change.equal_prefix)+" matching events.",
      different_sources:"Different event logs. Before · "+(change.sources?.[0].join(", ")||"none")+
        "   After · "+(change.sources?.[1].join(", ")||"none")};
    box.append(elem("p",text[change.status],"note"));
    return;
  }
  const lines=[change.before,change.after].map((e,side)=>{
    const label=side?"After":"Before";
    if(!e)return [label,"End of log",...Array(7).fill("—")];
    const button=elem("button","Jump · "+label);
    button.onclick=()=>openEventDifference(side);
    return [button,...eventRow(e)];
  });
  box.append(elem("h3","First event difference · "+fmt(change.equal_prefix)+" matching rows"),
    append(elem("div",null,"scroll"),table(["Run","Time","Source · event","Kind","ID / attempt","Resource","Quantity","Cause","State"],lines)),
    elem("p","Rows use display order across sources. Check prior actions and resource constraints before attributing a cause.","note"));
}
async function detail(id,attempt){
  const ticket=++detailTicket;
  const d=await api("request",{id,attempt});
  if(ticket!==detailTicket) return;
  const el=$("detail"), impact=d.impact;
  el.replaceChildren(append(elem("div",null,"cap"),elem("h2","Request #"+id+"  /  Attempt "+attempt),badge(impact.crossing)));
  const heading=["Measure","Before","After"];
  const legend=elem("p",null,"note");
  for(const [key,label] of [["queue","Queue"],["prompt","To first token"],["decode","Remaining decode"]]){
    legend.append(elem("i",null,"swatch "+key),label);
  }
  el.append(elem("h3","Elapsed from send"),legend,chart(d.requests));
  const pair=(list,key,format=fmt)=>[0,1].map(side=>format(list.find(r=>r.side===side)?.[key]));
  const values=[
    ["Status",...pair(d.requests,"status",v=>v??"—")],
    ["TTFT",ns(impact.before_ttft_ns),ns(impact.after_ttft_ns)],
    ["Arrived at",...pair(d.requests,"send_ns",ns)],
    ["Admitted at",...pair(d.requests,"admit_ns",ns)],
    ["Observed first token at",...pair(d.requests,"observed_first_ns",ns)],
    ["Generated tokens",...pair(d.requests,"generated")],
    ["Cancelled at",...pair(d.requests,"cancel_ns",ns)],
    ["Dispatched at",...pair(d.decisions,"send_ns",ns)],
    ["Proposed worker",...pair(d.decisions,"proposed")],
    ["Assigned worker",...pair(d.requests,"instance")],
    ["Model length · 2,048 tokens",...pair(d.requests,"outside_length",
      v=>v==null?"—":v?"Above limit":"Within length limit")],
    ["Sampled at",...pair(d.decisions,"sample_ns",ns)],
    ["Sample age at dispatch",...pair(d.decisions,"sample_age_ns",ns)],
    ["Dispatch to admission",...pair(d.decisions,"admission_wait_ns",ns)],
    ["Unfinished before",...pair(d.decisions,"unfinished")],
    ["Visible prefix · pages",...pair(d.decisions,"visible_pages")],
    ["Actual hit · tokens",...pair(d.requests,"hit_tokens")],
    ["Preemptions",...pair(d.requests,"preempt")],
    ["Decode worker",...pair(d.requests,"decode_instance")],
    ["Decode hit · pages",...pair(d.requests,"hit_pages")],
    ["From host · pages",...pair(d.requests,"host_pages")],
    ["From prefill · pages",...pair(d.requests,"pd_pages")]
  ].filter(v=>v[1]!=="—"||v[2]!=="—");
  el.append(table(heading,values));
  workerView(el,d);
  el.append(elem("h3","Recorded events · ns"));
  if(d.events.length){
    const lines=d.events.map(e=>{
      const [t,source,kind,,resource,amount]=eventRow(e);
      return [e.side?"After":"Before",t,kind,resource,amount];
    });
    el.append(append(elem("div",null,"scroll"),table(["Run","Time","Kind","Resource","Quantity"],lines)));
    if(d.more_events.some(Boolean)) el.append(elem("p","First 200 per run. Open Events to browse further.","note"));
  }else el.append(elem("p","No event log for this pair. Enable events on the source run.","note"));
  const link=elem("button","Open event ledger →");
  link.onclick=()=>{
    $("event-form").reset();
    $("side").value=d.requests[0].side;
    $("event-id").value=id;
    $("event-attempt").value=attempt;
    switchView("events");
  };
  el.append(append(elem("p",null,"note"),link));
}
async function events(position=null){
  const ticket=++eventTicket;
  if($("event-attempt").value && !$("event-id").value)throw new Error("Enter a request ID to filter by attempt.");
  const data=await api("events",{side:$("side").value,id:$("event-id").value,
                               attempt:$("event-attempt").value,
                               from:$("from").value,kind:$("kind").value.trim(),offset});
  if(ticket!==eventTicket)return;
  const el=$("ledger");
  el.replaceChildren(...data.rows.map(r=>row(...eventRow(r))));
  if(!data.rows.length)empty(el,8);
  $("earlier").disabled=offset===0;
  $("later").disabled=!data.more;
  $("event-page").textContent="Page "+(offset/100+1);
  const pane=el.parentElement.parentElement;
  pane.scrollTop=0;
  if(position!=null){
    const target=el.children[position-offset];
    if(target){
      target.classList.add("difference");
      pane.scrollTop=target.getBoundingClientRect().top-pane.getBoundingClientRect().top-pane.clientHeight/2;
    }
  }
}
function resources(){
  const r=item(), el=$("resources");
  const values=[
    ["Run",v=>v.label],["Input SHA-256",v=>v.input_digest],
    ["Clock",v=>v.model?JSON.stringify(v.model).replace(/^"|"$/g,""):null],
    ["Above model length limit",v=>v.length_domain?
      fmt(v.length_domain.outside)+" of "+fmt(v.length_domain.rows):null],
    ["Largest prompt + output",v=>fmt(v.length_domain?.longest)],
    ["Measured batch coverage",v=>v.length_domain?.batch_coverage ?? "—"],
    ["Compared prefix outcomes",v=>fmt(v.prefix_outcomes?.observed)],
    ["Visible but no hit",v=>fmt(v.prefix_outcomes?.visible_no_hit)],
    ["Hit without visible pages",v=>fmt(v.prefix_outcomes?.unseen_hit)],
    ["Python callbacks",v=>fmt(v.callbacks)],
    ["Worker views · bytes",v=>fmt(v.view_bytes)],
    ["Router implementation",v=>v.router?.source||(v.router?.sha256?"Python file":v.router?.name)||"—"],
    ["Native call · seconds",v=>fmt(v.native_s)],
    ["Native vm_kib · KiB",v=>fmt(v.native_vm_kib)],
    ["Inference span",v=>ns(v.inference_ns)],["Graph end",v=>ns(v.flow_end_ns)],
    ["Scale plan end",v=>ns(v.scale_end_ns)],
    ["Host write wait",v=>ns(v.host?.write?.wait_ns)],["Host read wait",v=>ns(v.host?.read?.wait_ns)],
    ["Simulation drained at",v=>ns(v.host?.drained_at_ns)],
    ["Workflow wall · seconds",v=>fmt(v.wall_s)],["Workflow CPU · seconds",v=>fmt(v.cpu_s)],
    ["RSS sample interval · ms",v=>fmt(v.sampling_ms)],
    ["Sampled process tree peak · MiB",v=>v.peak_bytes==null?"—":fmt(v.peak_bytes/1048576)]
  ].map(([k,f])=>[k,...r.runs.map(f)]);
  el.replaceChildren(elem("h2","Execution contract"),elem("p",
    "Simulation time and host execution time are separate. Process tree memory requires a sampled measurement.","note"),
    append(elem("div",null,"scroll"),table(["Field","Before","After"],values)));
  const device=$("device");
  device.replaceChildren(elem("h2","Device evidence"));
  if(!catalog.device){
    device.append(elem("p","No device report attached. Prediction accuracy and deployment confidence are unknown.","note"));
  }else{
    const d=catalog.device;
    device.append(elem("p",d.scope || "Separate measurements attached. Check the deployment domain.","note"));
    if(d.domain){
      const m=d.domain.engine;
      device.append(elem("p",[m.model,m.dtype,"vLLM "+m.vllm,d.domain.instances+" × TP"+m.tensor_parallel_size,
        "page "+m.block_size,"batch "+m.max_num_seqs,"budget "+m.max_num_batched_tokens,
        "APC "+(m.enable_prefix_caching?"on":"off"),"eager "+m.enforce_eager].join(" · ")));
      device.append(elem("p","Seal "+d.sealed_utc+" · collector start "+(d.domain.start_utc??"unknown")+
        ". Host clocks may differ. Verify command order before treating this as a holdout.","note"));
      if(d.domain.recorded_seal_before_start===false)
        device.append(elem("p","Check chronology. Recorded collector start is at or before the prediction seal.","pos"));
    }
    if(d.cases)device.append(append(elem("div",null,"scroll"),table(
      ["Case","Actual p90 TTFT","Predicted p90 TTFT","TTFT error","Actual p90 E2E","Predicted p90 E2E","Coverage"],
      d.cases.map(c=>[c.case,ns(c.actual_ttft_ns),ns(c.predicted_ttft_ns),
        c.ttft_error_pct==null?"—":fmt(c.ttft_error_pct)+"%",ns(c.actual_e2e_ns),ns(c.predicted_e2e_ns),c.coverage]))));
    if(d.decisions?.ranking_p90_e2e){
      const costs=byCase=>byCase?Object.entries(byCase).map(([k,v])=>k+" "+ns(v)).join(", "):"—";
      device.append(elem("h3","Lowest p90 E2E by policy"),table(
        ["Pages","Measured","Free routing","Fixed assignment","Loss of free choice","Loss of fixed choice"],
        d.decisions.ranking_p90_e2e.map(r=>[r.pages,r.observed.join(", "),r.free.join(", "),
          r.fixed_assignment.join(", "),costs(r.free_regret_ns),costs(r.fixed_regret_ns)])));
      device.append(elem("p","Loss is measured E2E above the best observed policy at the same capacity. Fixed assignments use observed labels. All tied choices are shown.","note"));
    }
    if(d.decisions?.prespecified){
      const modes=[["Prespecified",d.decisions.prespecified],["Prediction-derived diagnostic",d.decisions.prediction_boundary_only]];
      if(d.decisions.user)modes.push(["User limits",d.decisions.user]);
      device.append(elem("h3","Capacity decisions"),table(
        ["Threshold source","Comparisons","False accepts","False rejects","Largest shortfall"],
        modes.map(([name,group])=>[name,group.length,group.reduce((n,r)=>n+r.false_accept.length,0),
          group.reduce((n,r)=>n+r.false_reject.length,0), Math.max(0,...group.map(r=>-(r.extra_pages??0)))+" pages"])));
      device.append(elem("p","False accepts and rejects count individual capacities. Shortfall includes only pairs with feasible choices on both sides.","note"));
      if(d.primary_limits_ns){
        const changes=modes.flatMap(([name,group])=>group.filter(r=>r.actual[0]!==r.actual_joint_90[0]||
          r.predicted[0]!==r.predicted_joint_90[0]).map(r=>[name,r.window,r.limits_ns.join(" / "),
            r.actual[0]??"none",r.actual_joint_90[0]??"none",r.predicted[0]??"none",r.predicted_joint_90[0]??"none"]));
        device.append(elem("h3","When a joint target changes the minimum capacity"),
          elem("p","Each p90 can pass on a different set of requests. Joint success requires at least 90% of requests to meet both limits.","note"));
        if(changes.length)device.append(append(elem("div",null,"scroll"),table(
          ["Source","Window","TTFT / E2E (ns)","Observed p90","Observed joint","Predicted p90","Predicted joint"],changes)));
        else device.append(elem("p","Same minimum under both rules at all thresholds in this report."));
      }
    }
    if(d.primary_limits_ns){
      const key=d.user_limits_ns?"user":"primary", limits=d.user_limits_ns??d.primary_limits_ns;
      device.append(elem("h3",(key==="user"?"User limits":"Primary limits")+" · TTFT "+ns(limits[0])+" · E2E "+ns(limits[1])),
        table(["Case","Both p90s met","Observed joint misses","Predicted joint misses","Observed joint ≥90%"],
          d.cases.map(c=>{
            const a=c["actual_"+key],p=c["predicted_"+key];
            return [c.case,c.actual_ttft_ns<=limits[0]&&c.actual_e2e_ns<=limits[1]?"yes":"no",
              a.joint_failed+" / "+c.requests,p.joint_failed+" / "+c.requests,a.joint_90_met?"yes":"no"];
          })));
    }
    if(d.validation_points?.length){
      const dual=d.role==="dual", pair=v=>v.map(signed).join(" / ");
      device.append(elem("h3",dual?"Inspect the first routing difference":"Suggested checks near SLO limits"),
        elem("p",dual?"Check completion reports visible before these decisions. Later assignments already include feedback.":
          "Margins are limit minus p90 in TTFT / E2E order. Negative values miss the limit. These checks reuse the measurements.","note"));
      const rows=dual?table(["Case","First ID","Measured winner","Free winner","Fixed winner"],
        d.validation_points.map(p=>[p.case,p.first_route_difference_id,...[p.observed_winner,p.free_winner,p.fixed_winner].map(x=>x?"yes":"no")])):
        table(["Case","Limits from","Check","TTFT / E2E limits","Measured margins","Predicted margins"],
          d.validation_points.map(p=>[p.case,p.source.replaceAll("_"," "),p.reason,p.limits_ns.map(v=>v+" ns").join(" / "),
            pair(p.actual_margin_ns),pair(p.predicted_margin_ns)]));
      device.append(append(elem("div",null,"scroll"),rows));
    }
  }
}
function switchView(view,position=null){
  for(const key of ["pairs","events","model"])$(key).hidden=key!==view;
  document.querySelectorAll("nav button").forEach(b=>b.classList.toggle("active",b.dataset.view===view));
  if(view==="events"){
    compareEvents();
    offset=position==null?0:Math.floor(position/100)*100;
    task(events(position));
  }
  if(view==="model") resources();
}
function show(){
  ++detailTicket;
  active=Number($("run").value);
  $("find").value="";
  $("event-form").reset();
  metrics(item());resetRows();switchView("pairs");
}
async function start(){
  catalog=await api("runs");
  catalog.runs.forEach((r,i)=>$("run").add(new Option(r.name+" · "+pairName(r),i)));
  $("bundle").hidden=!catalog.bundle;
  $("run").onchange=show;
  $("filter").onchange=resetRows;
  $("find").oninput=resetRows;
  $("prev").onclick=()=>{cursors.pop();task(list());};
  $("next").onclick=()=>{cursors.push(more);task(list());};
  $("event-form").onsubmit=e=>{e.preventDefault();offset=0;task(events());};
  $("event-id").oninput=()=>{$("event-attempt").value="";};
  $("earlier").onclick=()=>{offset-=100;task(events());};
  $("later").onclick=()=>{offset+=100;task(events());};
  document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>switchView(b.dataset.view));
  show();
}
task(start());
