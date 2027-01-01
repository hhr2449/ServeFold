// Included inside Fleet. Copy registration and workflow events share the
// dispatch clock. Only producers with an actual downstream reader need alarms.
 i64 last_issue=-1,flow_end=0,live_probes=0,copy_pages=0,copy_refused=0,timeouts=0;
 void live_run(){
  const bool step=opt.method=="kv-live-step",sparse=opt.method=="kv-live";
  const int n=a.count(),words=(count+63)/64;
  struct Job {
   vector<Event> children;
   i64 duration=0,timeout=0;
   int server=-1,retry=-1,parents=0,priority=0,owner=-1;
   bool observed()const{return server>=0||!children.empty();}
  };
  struct Copy {i64 at;int src,dst,row,pages;};
  vector<Job> work(n);
  vector<i64> released(n),finished(n,-1);
  vector<int> changed;
  for(int i=0;i<n;++i)released[i]=arrival17(a,i).ts;
  ifstream in(opt.scenario);
  int servers,edges,tools,priorities,copies,fixed;
  i64 setup,rate;
  if(!(in>>servers>>edges>>tools>>priorities>>copies>>fixed>>setup>>rate)
     ||min({servers,edges,tools,priorities,copies})<0||rate<=0||setup<0)
   throw invalid_argument("invalid live header");
  if(opt.graph23.enabled&&(servers||tools||copies||priorities||fixed))
   throw invalid_argument("live23 supports only dependencies and external release bounds");
  vector<i64> avail(servers);
  for(int k=0;k<edges;++k){
   int i,j;i64 lag;
   if(!(in>>i>>j>>lag)||i<0||i>=j||j>=n||lag<0)throw invalid_argument("invalid dependency");
   work[i].children.emplace_back(lag,j);++work[j].parents;
  }
  for(int k=0;k<tools;++k){
   int i,s,r;i64 d,h;
   if(!(in>>i>>s>>d>>h>>r)||i<0||i>=n||s<0||s>=servers||r>=servers||r< -1
      ||d<=0||h<0||work[i].server>=0||(h==0)!=(r<0))throw invalid_argument("invalid tool or timeout");
   auto& x=work[i];x.server=s;x.duration=d;x.timeout=h;x.retry=r;
  }
  for(int k=0;k<priorities;++k){
   int i,p;
   if(!(in>>i>>p)||i<0||i>=n||p<0)throw invalid_argument("invalid priority");
   work[i].priority=p;
  }
  vector<Copy> orders(copies);
  i64 prev=-1;
  for(auto& c:orders){
   if(!(in>>c.at>>c.src>>c.dst>>c.row>>c.pages)||c.at<0||c.at<prev||c.src==c.dst
      ||min(c.src,c.dst)<0||max(c.src,c.dst)>=count||c.row<0||c.row>=n
      ||c.pages<1||c.pages>a.rows[c.row].shared)throw invalid_argument("invalid copy");
   prev=c.at;
  }
  if(opt.bridge){
   if(fixed)throw invalid_argument("online20 cannot override a fixed graph map");
   opt.bridge->start(n,count);
   if(opt.bridge->event_path!="-")out.observer=opt.bridge;
  }
  if(fixed)for(auto& job:work)
   if(!(in>>job.owner)||job.owner<0||job.owner>=count)throw invalid_argument("invalid fixed owner");
  string extra;
  if(in>>extra)throw invalid_argument("extra interaction data");
  ofstream log;
  log.exceptions(ios::badbit|ios::failbit);log.open(opt.scenario+".events.csv");
  log<<"time_ns,event,id,resource,value"<<(opt.bridge?",tool_attempt,seq\n":"\n");
  i64 logged_at=-1,log_seq=0;
  auto record=[&](i64 t,const char* name,int i,int resource,i64 value){
   log<<t<<','<<name<<','<<i<<','<<resource<<','<<value;
   if(opt.bridge){
    if(logged_at!=t){logged_at=t;log_seq=0;}
    log<<',';
    if(string_view(name)=="retry")log<<1;
    else if(string_view(name)=="limited"||string_view(name)=="tool")log<<0;
    log<<','<<log_seq++;
   }
   log<<'\n';
  };
  out.finished=&finished;
  out.changes=&changed;
  vector<int> open(count);
  vector<i64> due(count,-1);
  for(auto& x:actors){x->released=&released;x->tape.dense=true;}
  if(sparse)kv_seen.resize(words*a.widths.size());
  auto post=[&](int i,int j){
   if(sparse&&!a.rows[i].runs.empty())
    kv_seen[size_t(a.rows[i].runs.front().key)*words+j/64]|=uint64_t(1)<<(j%64);
  };
  enum Kind {Register,Alarm,Deliver,Retry,Join,Order,Dispatch,Launch};
  using Tick=tuple<i64,Kind,int,int>;
  priority_queue<Tick,vector<Tick>,greater<Tick>> q;
  auto issue=[&](int i){q.emplace(released[i],Dispatch,-work[i].priority,i);};
  for(int i=0;i<n;++i)if(!work[i].parents)issue(i);
  if(copies)q.emplace(orders[0].at,Order,0,0);
  auto alarm_at=[&](int j,i64 t){
   if(due[j]<0||t<due[j]){due[j]=t;q.emplace(t,Alarm,0,j);}
  };
  auto reach=[&](int j,i64 t)->Actor<M>&{
   auto& x=*actors[j];
   if(!step&&x.m.now<t){
    ++readers;x.reach(t,true);
    for(int id:changed)if(work[id].observed()){
     if(finished[id]<t)throw logic_error("late producer alarm");
     --open[j];q.emplace(finished[id],Deliver,0,id);
    }
    changed.clear();
   }
   return x;
  };
  auto arm_step=[&](int j){
   auto t=actors[j]->ready();
   if(t>=0)q.emplace(t,Launch,0,j);
  };
  Row key{};
  Req src{},dst{};
  size_t peak=0;
  while(!q.empty()){
   peak=max(peak,q.size());
   auto [t,kind,rank,i]=q.top();q.pop();++pops;
   if(kind==Alarm){
    if(due[i]!=t)continue;
    due[i]=-1;
    if(!open[i])continue;
    ++live_probes;
    auto& x=reach(i,t);
    if(!open[i])continue;
    // Bound the earliest *any* downstream observer can fire. For a
    // full pure batch each member needs at most one page per P rounds.
    // Before a completion or memory pressure no waiter can be admitted.
    int b=x.live.size(),left=1;
    bool waiting=x.id>=0||!x.retry.empty();
    if(b&&(!waiting||b==x.cfg.batch)){
     left=INT_MAX;
     for(int k=0;k<b;++k){
      auto& h=x.hot[k];
      if(waiting&&h.gap){left=1;break;}
      left=min(left,h.left);
     }
     if(waiting)left=int(min<i64>(left,1+i64(x.pool.freeN/b)*P));
    }
    alarm_at(i,time_after(max(t,x.m.now),WideTime(left)*price_floor));
    continue;
   }
   if(kind==Launch){
    auto& x=*actors[i];
    x.advance(t);arm_step(i);
    for(int j:changed)if(work[j].observed())q.emplace(finished[j],Deliver,0,j);
    changed.clear();continue;
   }
   if(kind==Order||kind==Register){
    auto c=orders[i];
    auto& x=reach(c.src,t);auto& y=reach(c.dst,t);
    if(kind==Register){
     y.pool.publish_to(key,dst,c.pages);dst.c=P*c.pages;
     y.pool.release(dst,true,key);x.pool.release(src,true,key);
     post(c.row,c.dst);
     record(t,"register",i,c.dst,c.pages);flow_end=max(flow_end,t);
    }else{
     const char* reason=nullptr;
     key=a.rows[c.row];key.p=c.pages*P+1;key.shared=c.pages;
     src=Req{};dst=Req{};src.id=dst.id=c.row;src.eager=dst.eager=c.pages;
     if(x.ready()>=0||y.ready()>=0||x.m.now>t||y.m.now>t)reason="busy";
     else if(c.pages>y.cfg.cap)reason="capacity";
     else if(x.pool.probe(key,src).first<c.pages)reason="missing";
     else if(int h=y.pool.probe(key,dst).first;h==c.pages)reason="resident";
     else{
      x.pool.adopt(key,src,c.pages);y.pool.adopt(key,dst,h);
      y.pool.consume(c.pages-h);copy_pages+=c.pages-h;
      auto e=time_after(t,WideTime(setup)+WideTime(rate)*(c.pages-h));
      for(auto p:{&x,&y}){
       p->pending_count=p->pending_work=0;
       p->m.idle_ns+=e-p->m.now;p->m.now=e;
      }
      record(t,"reserve",i,c.dst,c.pages-h);q.emplace(e,Register,0,i);continue;
     }
     ++copy_refused;record(t,reason,i,c.dst,0);
    }
    if(i+1<copies)q.emplace(max(t,orders[i+1].at),Order,0,i+1);
    continue;
   }

   auto& job=work[i];
   if(kind==Dispatch){
    if(t!=last_issue){++boundaries;last_issue=t;}
    ++decisions;
    int best=-1,depth=0;
    i64 load=0;
    auto test=[&](int j,bool positive){
     auto& x=reach(j,t);int h=x.resident(i);++comparisons;
     if(positive&&!h)return;
     auto b=x.unfinished(t);
     if(best<0||h>depth||(depth==h&&b<load)){best=j;depth=h;load=b;}
    };
    if(opt.bridge){
     auto& bridge=*opt.bridge;
     for(int j=0;j<count;++j){
      auto& actor=reach(j,t);
      bridge.workers[j]={actor.unfinished(t),actor.resident(i)};
     }
     comparisons+=count-1;
     best=bridge.choose(i,t,t,arrival17(a,i).p,opt.route);
     auto state=bridge.workers[best];depth=state.visible_prefix_pages;load=state.unfinished;
    }
    else if(fixed)test(job.owner,false);
    else if(!sparse){for(int j=0;j<count;++j)test(j,false);}
    else{
     auto& r=a.rows[i];
     if(r.shared&&r.p>P){
      size_t offset=size_t(r.runs.front().key)*words;
      for(int w=0;w<words;++w)
       for(auto bits=kv_seen[offset+w];bits;bits&=bits-1){
        ++kv_candidates;test(w*64+std::countr_zero(bits),true);
       }
     }
     if(best<0){
      ++kv_fallbacks;
      for(int j=0;j<count;++j){test(j,false);if(!load)break;}
     }
    }
    if(routes.is_open())routes<<i<<','<<t<<','<<t<<','<<best<<','<<depth<<','<<load<<'\n';
    auto row=arrival17(a,i);row.ts=t;
    auto& x=*actors[best];
    bool start=step&&x.ready()<0;
    job.owner=best;x.attach(i,row);post(i,best);
    if(start)arm_step(best);
    if(!step&&job.observed()){
     ++open[best];alarm_at(best,time_after(max(t,x.m.now),WideTime(row.d)*price_floor));
    }
    continue;
   }
   if(kind==Join){
    flow_end=max(flow_end,t);record(t,"join",i,-1,0);
    for(auto [lag,j]:job.children){
     released[j]=max(released[j],time_after(t,lag));
     if(!--work[j].parents)issue(j);
    }
   }else if(job.server<0)q.emplace(t,Join,0,i);
   else{
    int s=kind==Retry?job.retry:job.server;
    i64 start=max(t,avail[s]);
    if(kind==Deliver&&job.timeout&&WideTime(start)+job.duration>WideTime(t)+job.timeout){
     auto deadline=time_after(t,job.timeout);
     ++timeouts;avail[s]=max(avail[s],deadline);
     record(t,"limited",i,s,deadline);q.emplace(deadline,Retry,0,i);
    }else{
     avail[s]=time_after(start,job.duration);
     record(t,kind==Retry?"retry":"tool",i,s,avail[s]);q.emplace(avail[s],Join,0,i);
    }
   }
  }
  for(int n:open)if(n)throw logic_error("undelivered dependency");
  // Some leaf jobs have not even been admitted yet. Their send times
  // remain live until the last deferred tape entry has been popped.
  progress(-1);
  log.close();
  out.finished=nullptr;out.changes=nullptr;
  for(auto& x:actors)x->released=nullptr;
  extra18=capacity_bytes(open)+capacity_bytes(due)+capacity_bytes(work)+capacity_bytes(orders)+capacity_bytes(released)+capacity_bytes(finished)
         +capacity_bytes(avail)+capacity_bytes(changed)+peak*sizeof(Tick);
  for(auto& job:work)extra18+=capacity_bytes(job.children);
 }
