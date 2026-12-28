// Inside Fleet. Each incarnation gets a fresh scheduler and KV namespace.
// The agenda publishes only work launched strictly before the observation.
void elastic20(){
 struct Life {
  int slot;
  i64 create,ready,stop;
  bool online(i64 t)const{return ready<=t&&(stop<0||t<stop);}
 };
 vector<Life> plan(count);
 ifstream input(opt.scenario);
 i64 last=0;
 for(auto& x:plan){
  if(!(input>>x.slot>>x.create>>x.ready>>x.stop)||x.slot<0||x.create<last||
     x.ready<x.create||x.ready==INT64_MAX||(x.stop!=-1&&x.stop<=x.ready))
   throw invalid_argument("expected sorted slot create_ns ready_ns stop_ns, stop=-1 or after ready");
  last=x.create;
 }
 string extra;
 if(input>>extra)throw invalid_argument("too many lifecycle fields");
 auto& b=*opt.bridge;
 b.start(a.count(),count);
 if(b.event_path!="-")out.observer=&b;
 int created=0;
 unordered_map<int,int> slots;
 auto create_until=[&](i64 t){
  while(created<count&&plan[created].create<=t){
   auto life=plan[created];
   progress(life.create);
   auto [it,fresh]=slots.emplace(life.slot,created);
   if(!fresh){
    int old=it->second;
    auto& prev=*actors[old];
    if(plan[old].stop<0||plan[old].stop>life.create||prev.ready()>=0||prev.m.now>life.create)
     throw invalid_argument("physical slot not drained before recreation");
    it->second=created;
   }
   activate();
   auto& x=*actors[created++];
   x.tape.dense=true;
   // Account for front-end waiting using original arrival times, while the
   // execution clock prevents any request from entering before readiness.
   x.m.idle_ns=x.m.now=life.ready;
  }
 };
 i64 t=0;
 vector<int> live;
 for(int i=0;i<a.count();++i){
  auto row=arrival17(a,i);
  t=max(t,row.ts);
  i64 next=INT64_MAX;
  for(auto& life:plan)if(life.stop<0||t<life.stop)next=min(next,max(t,life.ready));
  if(next==INT64_MAX)throw invalid_argument("no future service at id "+to_string(i));
  t=next;
  create_until(t);
  progress(t);
  live.clear();
  for(int j=0;j<created;++j)if(plan[j].online(t)){
   auto& x=*actors[j];
   b.workers[j]={x.unfinished(t),x.resident(i)};
   live.push_back(j);
  }
  decisions++;
  auto score=[&](int j){
   auto w=b.workers[j];
   return pair{opt.route==KV?-w.visible_prefix_pages:0,w.unfinished};
  };
  int j=live[i%live.size()];
  if(opt.route!=RR){
   j=live[0];
   for(size_t k=1;k<live.size();++k){
    ++comparisons;
    if(score(live[k])<score(j))j=live[k];
   }
  }
  if(i==b.replace&&!plan[b.target].online(t))
   throw invalid_argument("override must name a serving incarnation");
  int actual=b.apply(i,t,t,j,b.ordinal++);
  auto& x=*actors[actual];
  bool idle=x.ready()<0;
  x.attach(i,row);
  if(idle)schedule(actual);
 }
 create_until(INT64_MAX);
 progress(-1);
 struct Transition {i64 time;int kind,id;};
 vector<Transition> log;
 flow_end=out.finish;
 for(int j=0;j<count;++j){
  auto life=plan[j];auto& x=*actors[j];
  log.push_back({life.create,2,j});
  log.push_back({life.ready,3,j});
  flow_end=max(flow_end,life.ready);
  if(life.stop>=0){
   auto released=max(life.stop,x.m.now);
   log.push_back({life.stop,0,j});
   log.push_back({released,1,j});
   flow_end=max(flow_end,released);
  }
 }
 sort(log.begin(),log.end(),[](auto l,auto r){
  return tie(l.time,l.kind,l.id)<tie(r.time,r.kind,r.id);
 });
 ofstream file;
 file.exceptions(ios::badbit|ios::failbit);
 file.open(opt.scenario+".events.csv",ios::binary);
 file<<"time_ns,seq,kind,instance,slot\n";
 const char* names[]={"stop","drained","create","ready"};
 last=-1;
 int seq=0;
 for(auto e:log){
  if(last!=e.time){last=e.time;seq=0;}
  file<<e.time<<','<<seq++<<','<<names[e.kind]<<','<<e.id<<','<<plan[e.id].slot<<'\n';
 }
 bridge_bytes+=file.tellp();
 file.close();
 extra18+=capacity_bytes(plan)+capacity_bytes(log)+capacity_bytes(live);
}
