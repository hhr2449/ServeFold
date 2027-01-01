#pragma once
#include "profile.hpp"
#include "diag11.hpp"
#include "charge.hpp"
#include <bit>
#ifdef AUDIT
#include "audit.hpp"
#endif
#ifdef QWEN
#include "qwen.hpp"
#endif
struct Stats {
 int peak_live=0,min_free=INT_MAX;
 size_t victim_bytes=0;
 void observe(int active,int free_pages){
  peak_live=max(peak_live,active);
  min_free=min(min_free,free_pages);
 }
 i64 misses=0,expired=0;
 size_t cursor=0;
 bool rejected=false;
 i64 initial_hits=0,reprocessed=0,redo_tokens=0;
 void end_lease(BasicReq&r,int revoked=0){
  int computed=r.c-revoked;
  redo_tokens+=max(0,min(computed,r.peak_c)-r.entered_h);
  r.peak_c=max(computed,r.peak_c);
 }
 i64 steps=0,pure=0,computed=0,admit=0,evict=0,hits=0,outRest=0,now=0,done=0;
 i64 stops=0,capstops=0,generated=0,client=0;
 i64 jumps=0,skipped=0,checks=0,guards=0,avoided=0,visits=0;
 i64 direct_guards=0,mixed_guards=0,guard_jumps=0,depth_guards=0,overlap_scans=0;
 i64 failed=0,wake_pub=0,blocked_rounds=0;
 i64 ignored_pub=0,idle_ns=0;
 i64 cross_pubs=0,cross_jumps=0;
 i64 stop_finish=0,stop_wake=0,stop_arrival=0,stop_capacity=0,stop_timeout=0;
 i64 stop_pub=0,stop_mixed=0;
 i64 fill_cases=0,fill_front_stop=0,fill_arrival=0,fill_capacity=0,fill_cut=0,fill_present=0;
 i64 fill_runs=0,fill_rounds=0,fill_visits=0,fill_wait=0,fill_mixed=0;
 i64 group_step=0,group_jump=0,group_fill=0,group_victims=0;
 i64 temp_step=0,temp_started=0,temp_restored=0,temp_expired=0,temp_reader=0;
 i64 event_rows=0,event_fallback=0,event_scans=0,event_paid=0,event_short=0;
 i64 hot_rounds=0,summary_rounds=0,entered=0,exited=0,moved=0;
 int chosen=0;
 i64 group_calls=0,group_pages=0,group_scan=0,group_attached=0,group_short=0;
};
enum Limit { Binary, Whole, Histogram };
enum Guard { Original, NoDuplicates, OnFailure };
enum PrefixKind { Plain, Permanent, Individual, Combined, Window, Visible, Calendar, Ordered };
template<class Memory=Pool,Limit limit=Binary,Guard guard=Original,int Kind=Plain>
struct Engine {
 static constexpr bool Group=Kind!=Plain;
 static constexpr bool Dense=Kind==Individual||Kind==Combined;
 static constexpr bool Sparse=Kind==Calendar||Kind==Ordered;
 static constexpr bool Limited=Kind==Window||Kind==Visible||Sparse;
 // V29: observation and integer timing, leaving grant and pool decisions here.
 Receipt &record;
 const Input &in;
 Conf cfg;
 Stats m;
 Memory pool;
 using Request=conditional_t<is_same_v<Memory,Private15>,BasicReq,
               conditional_t<is_same_v<Memory,Anon15>,TailReq,Req>>;
 vector<Request> qs;
 vector<int> live,successor,prior;
#ifdef V8_ACCOUNT
 vector<int> just_admitted;
#endif
 deque<int> wait;
 // Single-rank cadence counts paid steps, not scheduler calls or wall time.
 // A cold run has no previous prefill and no capacity exception.
 i64 last_prefill=-cfg.local_interval(),held_chunks=0,held_heads=0;
 bool capacity_bound=false;
 i64 executed()const{return m.steps-record.empty_steps;}
 Receipt::Cadence cadence()const{return {m.steps,executed(),last_prefill,capacity_bound};}
 bool within_interval(i64 candidate)const{
  return cfg.local_interval()>1&&last_prefill>=0&&candidate-last_prefill<cfg.local_interval();
 }
 // One permanent key per logical arrival. A resumed request keeps its
 // original key, even when input ordinals and release order disagree.
 auto queue_key(int j)const{return pair{in.rows[j].priority,qs[j].entry};}
 void enqueue(int j,bool resumed){
  if(!cfg.by_priority){
   if(resumed)wait.push_front(j);else wait.push_back(j);
   return;
  }
  wait.push_back(j);
  push_heap(wait.begin(),wait.end(),[this](int a,int b){return queue_key(a)>queue_key(b);});
 }
 void dequeue(){
  if(!cfg.by_priority){wait.pop_front();return;}
  pop_heap(wait.begin(),wait.end(),[this](int a,int b){return queue_key(a)>queue_key(b);});
  wait.pop_back();
 }
 pair<int,int> evict_running(int& scanned,int& room){
  if(!cfg.by_priority){
   int j=live.back();live.pop_back();return {j,0};
  }
  auto it=max_element(live.begin(),live.end(),[this](int a,int b){return queue_key(a)<queue_key(b);});
  int j=*it,revoked=0;
  if(it<live.begin()+scanned){
   --scanned;
   // Deferred runners before the cursor never received a reservation.
   revoked=qs[j].grant;
  }
  if(revoked){
   // Undo the grant, not the allocations. The real KV manager has
   // already published complete pages. Release the entire resulting lease.
   if(record.audit)record.withdrawals.push_back({m.steps+1,j,revoked,qs[j].grant_blocks});
   room+=revoked;
   ++record.revoked_grants;
   record.revoked_tokens+=revoked;
  }
  live.erase(it);
  return {j,revoked};
 }
 size_t peak_wait=0;
 using Event=pair<i64,int>;
 vector<int> by_rank;
 int priority(int j)const{return cfg.priority?(*cfg.priority)[j]:j;}
 struct Events:priority_queue<Event,vector<Event>,greater<Event>>{
  size_t bytes()const{return this->c.capacity()*sizeof(Event);}
 } events;
 int idx=0,started=0;
 vector<int> remaining;
 void launch(i64 base){
  if(started==(int)remaining.size())return;
  for(int j:in.roots[started++])events.emplace(time_after(base,in.rows[j].ts),priority(j));
 }
 void complete(int j){
#ifdef QWEN
  controller->client.complete(j,m.now);return;
#endif
  if(cfg.flow){cfg.flow->finish(*this,j);return;}
  const auto &a=in.rows[j];
  if(a.tree<0)return;
  for(auto [v,d]:a.after){
   auto &r=qs[v];
   r.ready=max(r.ready,time_after(m.now,d));
   if(!--r.pending)events.emplace(r.ready,priority(v));
  }
  if(!--remaining[a.tree])launch(m.now);
 }
 Event next() const {
#ifdef QWEN
  i64 wake=controller->next();
  return {wake,wake==INT64_MAX?-1:0};
#endif
  Event e=events.empty()?Event{INT64_MAX,-1}:events.top();
  if(idx<(int)in.arrivals.size()){
   int j=in.arrivals[idx];
   Event candidate{in.rows[j].ts,priority(j)};
   if(e.second<0||candidate<e)e=candidate;
  }
  if(e.second<0||(cfg.cutoff!=INT64_MAX&&e.first>=cfg.cutoff))return {INT64_MAX,-1};
  if(cfg.priority)e.second=by_rank[e.second];
  return e;
 }
 struct Cover{int depth=0,owner=-1;};
 vector<Cover> covers;
 // The first arrival reaching a previously unseen suffix may defer its
 // generation there. No previous arrival can touch it. The first later
 // overlapping arrival flushes the owner before it enters the queue.
 void observe_depth(int j){
  if(covers.empty())covers.resize(in.widths.size());
  auto &a=in.rows[j];auto &r=qs[j];int from=0;
  for(auto [g,end]:a.runs){
   auto &s=covers[g];
   if(s.owner>=0&&end>qs[s.owner].eager){
    if constexpr(Kind==Visible)if(front.n>front.fixed){
     // The arriving reader may change which future pages are eager.
     ++m.temp_reader;restore_suffix();
    }
    auto &q=qs[s.owner];auto &b=in.rows[s.owner];
    int pos=q.c;
    if constexpr(Sparse)if(q.slot>=0&&front.n>front.fixed){
     auto it=find(live.begin()+front.fixed,live.begin()+front.n,s.owner);
     if(it!=live.begin()+front.n){
      int i=int(it-live.begin());
      pos+=missing(i);++m.temp_reader;
      if(pos/P<b.shared)schedule(i,pos);
     }
    }
    int z=min(b.shared,pos/P);
    if(z>q.pinned_pages){
     if constexpr(requires{pool.publish_to(b,q,z);})pool.publish_to(b,q,z);
     else pool.acquire(b,q,z,false);
     ++pool.flushes;
    }
    q.eager=b.shared;s.owner=-1;
   }
   int bound=max({s.depth,from,a.p/P});
   if(end>bound&&r.eager==a.shared){
    r.eager=bound;pool.deferred+=a.shared-bound;s.owner=j;
   }
   s.depth=max(s.depth,end);from=end;
  }
 }
 void drain(){
#ifdef QWEN
  controller->drain(m.now,qs,wait);
  cfg.timeout=controller->client.deadline();
  return;
#endif
  while(true){
   auto [t,j]=next();if(j<0||t>m.now)break;
   if(in.rows[j].tree<0)idx++;else events.pop();
   if constexpr(requires{pool.observe(j,qs);})
    if(cfg.registration==Conf::Online)pool.observe(j,qs);
   if constexpr(requires{pool.flushes;pool.deferred;})
    if(cfg.registration==Conf::Depth)observe_depth(j);
   qs[j].ts=t;record.rows[j].submitted=m.now;qs[j].entry=++m.client;enqueue(j,false);
  }
  // A preemption round does not admit. Between drains the queue can
  // therefore only shrink, or grow until the following drain.
  peak_wait=max(peak_wait,wait.size());
 }
#ifdef QWEN
 QClient* controller=nullptr;
#endif
 int external_id(int j)const{return j;}
 int target(int j)const{
#ifdef QWEN
  return controller->client.length(j);
#else
  return in.rows[j].d;
#endif
 }
 // Only external arrivals in timestamp order are eligible. At a committed
 // boundary a passed deadline is final even for an unadmitted request.
 bool reject_query(){
  if(cfg.first_limit==INT64_MAX&&cfg.end_limit==INT64_MAX)return false;
  const auto allowed=i64(qs.size()/10);
  if(cfg.deadlines){
   while(m.cursor<qs.size()){
    auto j=m.cursor;
    if(m.now-in.rows[j].ts<=cfg.first_limit)break;
    m.expired+=qs[j].first<0||qs[j].first-in.rows[j].ts>cfg.first_limit;
    ++m.cursor;
   }
  }
  m.rejected=m.now>cfg.end_limit||max(m.misses,m.expired)>allowed;
  return m.rejected;
 }
 bool blocked=false;
 int gap_key=-1,gap_depth=-1;
 static int edge_at(const Row& a,int offset){
  if(offset>=a.shared)return -1;
  return lower_bound(a.runs.begin(),a.runs.end(),offset+1,
        [](Run r,int d){return r.end<d;})->key;
 }
 // While blocked there are no new successful pins or releases.
 // Evicting an unpinned old first copy always costs one free page.
 // A longer prefix requires the exact first missing page to appear.
 void watch_gap(const Row& a,const BasicReq& r,int h){
  gap_depth=h;
  gap_key=h<(a.p+r.out-1)/P?edge_at(a,h):-1;
 }
 explicit Engine(const Input &i,Conf c,Receipt& observer):record(observer),in(i),cfg(c),pool(c.cap,i),qs(i.rows.size()),remaining(i.size){
  if constexpr(Group){
   static_assert(limit==Histogram);
   if(c.batch>64||c.fixed||c.cutoff!=INT64_MAX||c.timeout!=INT64_MAX||
      c.cross||(c.chunk!=INT_MAX&&(c.mode<74||c.mode>76))||(c.registration!=Conf::Immediate&&c.registration!=Conf::Depth))
    throw invalid_argument("prefix requires batch<=64, full run, default or table clock, immediate or depth");
  }
  assert(cfg.budget>=cfg.batch&&cfg.rate>0);
  live.reserve(cfg.batch);
  if(cfg.priority){
   assert(in.arrivals.empty());
   by_rank.resize(qs.size());
   for(int j=0;j<(int)qs.size();j++)by_rank.at(priority(j))=j;
  }
  for(int j=0;j<(int)qs.size();j++){
   auto&a=in.rows[j];auto&r=qs[j];r.id=j;
   r.pending=a.incoming;r.eager=a.eager;
   if(cfg.atomic_prefill&&(a.p+a.d-1>cfg.budget||cfg.chunk!=INT_MAX))
    throw invalid_argument("atomic prefill requires budget for every complete recomputation and no chunk limit");
   if(pages(a.p+a.d-1)>cfg.cap)throw runtime_error("sequence larger than pool");
   m.outRest+=a.d-1;
  }
  #ifndef QWEN
  if(cfg.flow)cfg.flow->begin(*this);
  for(int t=0;t<min(cfg.lanes,(int)remaining.size());t++)launch(0);
#endif
 }
 // Pure decode allocates at one phase per request and publishes at the
 // preceding phase. Replay only the publication points. Each point needs
 // all earlier allocations, including those by earlier rows in this round.
 void cross_publications(int k,int need,const int *count,int producer){
  const int b=live.size();
  ++m.cross_jumps;
  i64 before=pool.pubs;
  if(producer>=0&&need<=pool.unhashed){
   // One producer, no LRU victims or other writes to interleave.
   auto &r=qs[producer];
   pool.consume(need);
   pool.publish_to(in.rows[producer],r,min(r.eager,(r.c+k)/P));
  }else{
   int first[P],last[P],earlier[P]={},prefix[P]={};
   fill_n(first,P,-1);
   partial_sum(count,count+P-1,prefix+1);
   successor.resize(b);prior.resize(b);
   int end=0;
   for(int i=0;i<b;i++){
    const auto &q=qs[live[i]];
    int t=P-q.c%P,r=t-1;
    prior[i]=prefix[r]+earlier[r];
    ++earlier[t%P];
    int bound=min(k,q.eager*P-q.c);
    if(t>bound)continue;
    end=max(end,bound);
    if(first[r]<0)first[r]=i;
    else successor[last[r]]=i;
    last[r]=i;successor[i]=-1;
   }
   int used=0;
   for(int t=1;t<=end;t++){
    int *link=&first[(t-1)%P];
    while(*link!=-1){
     int i=*link,j=live[i];
     auto &q=qs[j];
     int consumed=(t-1)/P*b+prior[i];
     if(consumed>used)pool.consume(consumed-used);
     used=consumed;
     int z=(q.c+t)/P;
     pool.publish_to(in.rows[j],q,z);
     if(z==q.eager)*link=successor[i];
     else link=&successor[i];
    }
   }
   pool.consume(need-used);
  }
  i64 pubs=pool.pubs-before;
  m.cross_pubs+=pubs;
  if(blocked)m.ignored_pub+=pubs;
 }
 // With retry suppression off, a waiting head in a non-full batch
 // must be re-probed every round. Keep this restriction in both pools.
 #include "prefix.hpp"
 #include "prefill.hpp"
 bool jump(int rounds=INT_MAX){
  int b=live.size();
  if(!b)return false;
  bool full=b==cfg.batch;
  if(!full&&!wait.empty()&&!blocked){m.blocked_rounds++;return false;}
  int k=rounds,room=0,tight=P;
  constexpr bool can_cross=limit==Histogram&&requires(Memory &p,const Row&a,Req&r){p.publish_to(a,r,0);};
  bool merging=can_cross&&cfg.cross&&(cfg.mode==26||cfg.mode==30);
  int earliest=INT32_MAX,producer=-1;
  i64 *stop=&m.stop_finish;
  auto bound=[&](int h,i64& reason){if(h<k){k=h;stop=&reason;}};
  auto too_short=[&]{if(k>=2)return false;++*stop;return true;};
  int count[P]={};
  i64 x=5000000+40000*b;
  int prefix=front_size();
  if constexpr(Group)if(prefix){
   if constexpr(Dense){
    for(int i=0;i<prefix;i++){
     bound(int(remaining_at(i))-1,m.stop_finish);
     if(too_short())return false;
     int c=context_at(i);count[(-c)&(P-1)]++;x+=c+1;
    }
   }else{
    bound(int(front.earliest-m.steps-1),m.stop_finish);
    if constexpr(Limited)if(front.until!=INT64_MAX)bound(int(front.until-m.steps-1),m.stop_pub);
    if(too_short())return false;
    x+=front.sum+prefix;
    for(int p=0;p<P;p++)count[p]=front.phase[(p+m.steps)%P];
   }
  }
  for(int i=prefix;i<b;i++){
   int j=live[i];
   const auto&r=qs[j];const auto&a=in.rows[j];
   if(!r.out||r.c!=a.p+r.out-1||(cfg.local_interval()>1&&r.prefill_chunk)){
    ++m.stop_mixed;return false;
   }
   bound(target(j)-r.out-1,m.stop_finish);
   if(r.c/P<r.eager&&k>=(r.c/P+1)*P-r.c){
    int pub=(r.c/P+1)*P-r.c;
    if(!merging){bound(pub-1,m.stop_pub);m.stops++;}
    else{
     earliest=min(earliest,pub);
     producer=producer==-1?j:-2;
     // The wake round runs step(): first publish, then retry the head.
     if(blocked){
      if(!cfg.gap)bound(pub-1,m.stop_wake);
      else if(gap_key>=0&&r.c/P<=gap_depth&&gap_depth<r.eager
              &&(gap_depth+1)*P-r.c<=k&&edge_at(a,gap_depth)==gap_key)
       bound((gap_depth+1)*P-r.c-1,m.stop_wake);
     }
    }
   }
   if(too_short())return false;
   int slack=pages(r.c)*P-r.c;
   if constexpr(limit==Binary)room+=slack;
   if constexpr(limit==Whole)tight=min(tight,slack);
   if constexpr(limit==Histogram)count[slack]++;
   x+=r.c+1;
  }
  PHASE(forecast);
  auto cost=[&](i64 h)->WideTime{
   #ifdef QWEN
   return controller->clock.decode(b,x-5000000-40001*b,h);
#endif
   if(cfg.fixed)return record.duration(0,b,x-5000000-40000LL*b)*h
                 + WideTime(record.kv)*b*h*(h-1)/2;
   if(cfg.profile)return cfg.profile->pure(b,(x-5000000-40001*b)/b,h);
   return h*x+b*h*(h-1)/2;
  };
  // Even a queued online reader can flush a producer and make subsequent
  // publications eager. Drain before doing any work in the arrival round.
  i64 horizon=cfg.timeout;
  bool bounded=horizon!=INT64_MAX;
  auto stop_at_arrival=[&]{
   auto [t,j]=next();
   if(j>=0){horizon=min(horizon,t);bounded=true;}
  };
  if constexpr(Kind==Visible||Sparse)if(front.n>front.fixed&&cfg.registration==Conf::Depth)
   stop_at_arrival();
  // Submission is observable even while all sequence slots are occupied.
  stop_at_arrival();
  bool integrate=false;
  i64 integrated=0;
#ifdef QWEN
  integrate=controller->clock.method>=2;
#endif
  if(!integrate&&bounded){
   i64 diff=horizon-m.now;
   // The cumulative cost may reach an arrival and then stay flat.
   if(cost(k)>=diff){
    int l=1,u=k;
    while(l<u){int mid=(l+u)/2;if(cost(mid)>=diff)u=mid;else l=mid+1;}
    bound(l,cfg.timeout!=INT64_MAX&&horizon==cfg.timeout?m.stop_timeout:m.stop_arrival);
   }
  }
  PHASE(scheduler);
  auto reqPages=[&](int h){
   int v=prefix_pages(h);
   for(int i=prefix;i<b;i++){int c=qs[live[i]].c;v+=pages(c+h)-pages(c);}return v;
  };
  int need;
  if constexpr(limit==Whole){
   // Every P steps cost exactly b pages. Then every row has >= tight unused slots.
   int safe=(pool.freeN/b)*P+tight;
   bound(safe,m.stop_capacity);
   if(too_short())return false;
   need=k==safe?k/P*b:reqPages(k);
  }else if constexpr(limit==Histogram){
   int q=pool.freeN/b,r=pool.freeN%b,s=0;
   while(r>=count[s])r-=count[s++];
   if(i64(q)*P+s<k)bound(q*P+s,m.stop_capacity);
   if(too_short())return false;
   need=k/P*b+accumulate(count,count+k%P,0);
  }else{
   i64 safe=(i64(pool.freeN)*P+room)/b;
   if(safe<k)bound(int(safe),m.stop_capacity);
   if(too_short())return false;
   need=reqPages(k);
   if(need>pool.freeN){
    // Every P steps use exactly b pages. Only the last P steps are in question.
    int lo=max(0,k-P),hi=k-1;
    while(lo<hi){int mid=(lo+hi+1)/2;if(reqPages(mid)<=pool.freeN)lo=mid;else hi=mid-1;}
    bound(lo,m.stop_capacity);if(too_short())return false;
    need=reqPages(k);
   }
  }
  #ifdef QWEN
  if(integrate){
   PHASE(forecast);
   auto [reached,dt]=controller->clock.integrate(b,x-5000000-40001*b,k,horizon-m.now,cfg.timeout-m.now);
   PHASE(scheduler);
   if(reached<2)return false;
   if(reached!=k){k=reached;need=reqPages(k);}
   integrated=dt;
  }else
#endif
  if(cfg.timeout!=INT64_MAX&&cost(k)>cfg.timeout-m.now){
   bound(k-1,m.stop_timeout);if(too_short())return false;
   need=reqPages(k);
  }
  ++*stop;
  record.merge(m.steps,m.now,live,qs,k,need,wait.size(),pool.freeN,cost);
  if(cfg.dump==1){
   for(int t=1;t<=k;t++){
    int left=pool.freeN-reqPages(t);
    cout<<"S "<<m.steps+t<<" "<<time_after(m.now,cost(t-1))<<" "<<left;
    for(int i=0;i<b;i++)cout<<" "<<live[i]<<",1,"<<qs[live[i]].c+t+missing(i)<<",-1";
    cout<<" F "<<left<<" "<<time_after(m.now,cost(t))<<"\n";
   }
  }
  PHASE(cache);
  if constexpr(can_cross){
   if(merging&&earliest<=k)cross_publications(k,need,count,producer);
   else pool.consume(need);
  }else pool.consume(need);
  // No release in a merged interval. Its smallest free count is at the end.
  m.observe(b,pool.freeN);
  PHASE(state);
  if constexpr(Group){if constexpr(!Dense)front.sum+=i64(k)*prefix;m.group_jump+=prefix;}
  for(int i=prefix;i<b;i++){auto &r=qs[live[i]];r.out+=k;r.c+=k;r.computed+=k;}
  m.generated+=i64(k)*b;
  // Pure decodes cannot stamp a prefill. The first unheld step in
  // the span refreshes the capacity exception from a constant queue.
  if(capacity_bound||!within_interval(executed()+k))
   capacity_bound=!wait.empty();
  m.computed+=i64(k)*b;m.now=time_after(m.now,integrate?integrated:cost(k));m.pure+=k;m.steps+=k;
  m.jumps++;m.skipped+=k;m.visits+=b;
  if(blocked)m.avoided+=k;
  return true;
 }
#ifdef TRACK
 i64 eligible=0,decoders=0,latent=0,exposed=0,after_pub=0,pub_rows=0,open_rows=0;
 i64 room_bins[17]{},risk_rounds=0,front_rounds=0,before_pressure=0;
 void opportunities(){
  int n=front_size(),ready=n,span=16;
  before_pressure+=n;
  bool behind=false;front_rounds+=n>0;
  for(int i=n;i<(int)live.size();++i){
   int j=live[i];auto&r=qs[j];auto&a=in.rows[j];
   if(!r.out||r.c!=a.p+r.out-1)break;
   ++ready;
   if(r.c/P<a.shared){
    ++pub_rows;behind=true;
    span=min(span,15-r.c%P);
    exposed+=r.c%P==15;
   }else if(behind)++after_pub;
   else ++n;
   open_rows+=span>0;
  }
  eligible+=n;decoders+=ready;
  latent+=ready-n;risk_rounds+=behind;++room_bins[span];
 }
 void opportunity(ostream&o){
  o<<",\"eligible\":"<<eligible<<",\"decoders\":"<<decoders<<",\"latent\":"<<latent
   <<",\"exposed\":"<<exposed<<",\"after_pub\":"<<after_pub<<",\"pub_rows\":"<<pub_rows
   <<",\"safe_tail\":"<<open_rows<<",\"before_pressure\":"<<before_pressure
   <<",\"risk_rounds\":"<<risk_rounds<<",\"front_rounds\":"<<front_rounds<<",\"spans\":[";
  for(int i=0;i<=16;i++)o<<(i?",":"")<<room_bins[i];
  o<<"]";
 }
#endif
 void step(){
  const i64 previous_allocs=pool.allocs;
#ifdef TRACK
  if constexpr(Kind==Permanent)opportunities();
#endif
  int room=cfg.budget;
  if constexpr(requires{pool.plan20(*this);})pool.plan20(*this);
  i64 dt=5000000,ctx=0,pairs=0;
  int db=0;
  bool pure=true,finishing=false;
  int pre=0,dec=0;
  i64 decode_kv=0;
#ifdef QWEN
  i64 pkv=0;
#endif
  vector<int> preempted;
  int nr=live.size(),s=0;
  const bool defer=!capacity_bound&&within_interval(executed()+1)&&
   any_of(live.begin(),live.end(),[this](int j){return !qs[j].prefill_chunk;});
  bool carried_prefill=false;
  // 0.30 caps both admission and continued work even when alone.
  // Later revisions decide the exemption once at the start of the pass.
  const int chunk=cfg.single_prefill_exempt()&&live.size()+wait.size()==1?INT_MAX:cfg.chunk;
  if constexpr(Group)if(front.n){
   reserve_front(preempted,pure);
   s=front.n;room-=s;dt+=40001LL*s+front.sum;
   if(cfg.profile){db+=s;ctx+=front.sum;}
   finishing=front.earliest==m.steps+1;
   m.group_step+=s;
   if constexpr(Limited)m.temp_step+=s-front.fixed;
  }
  int represented=s;
  for(;s<(int)live.size()&&room;s++){
   int j=live[s];auto&r=qs[j];auto&a=in.rows[j];
   if(defer&&r.prefill_chunk){
    r.grant=0;++held_chunks;continue;
   }
   int k=min(min(room,chunk),a.p+r.out-r.c);
   if constexpr(requires{pool.grant20(s,k);})k=pool.grant20(s,k);
#ifdef QWEN
   k=pool.grant(a.p,r.c,a.p+r.out,room);
   if(!k){pure=false;break;}
#endif
   while(pages(r.c+k)-pages(r.c)>pool.freeN){
    auto [id,revoked]=evict_running(s,room);
    if constexpr(requires{pool.decision(0,0,0);})pool.decision(m.steps,id,-1);
    if(record.audit||cfg.dump==1||cfg.dump==2||cfg.dump==3)preempted.push_back(id);
    m.reprocessed+=qs[id].c-revoked;m.end_lease(qs[id],revoked);
    PHASE(cache);MARK(release);pool.release(qs[id],cfg.apc);PHASE(scheduler);
    qs[id].preempt++;m.evict++;enqueue(id,true);
    pure=blocked=false;
    if(id==j)break;
   }
   // Self-preemption also stops the pass when later runners survive.
   if(s>=(int)live.size()||live[s]!=j)break;
   // Like Scheduler.schedule's prefill_scheduled, this latch survives
   // a later withdrawal of the same running allocation.
   carried_prefill|=r.prefill_chunk;
   if(!r.out||r.c!=a.p+r.out-1)pure=false;
   finishing|=(r.out+1==target(j));
   if(blocked&&r.c/P<r.eager&&(r.c+k)/P>r.c/P){
    if(!cfg.gap||(gap_key>=0&&r.c/P<=gap_depth&&(r.c+k)/P>gap_depth&&edge_at(a,gap_depth)==gap_key)){
     blocked=false;m.wake_pub++;
    }else m.ignored_pub++;
   }
   r.hit=-1;PHASE(cache);MARK(advance);pool.advance(a,r,k);PHASE(scheduler);room-=k;
  }
  if(blocked)m.avoided++;
  const bool interrupted=int(live.size())!=nr;
  if(!interrupted&&s==nr&&!blocked){
   int prior=0,owed=0;
   while(room&&live.size()<(size_t)cfg.batch&&!wait.empty()){
    int j=wait.front();auto&r=qs[j];auto&a=in.rows[j];
    PHASE(cache);MARK(probe);auto [h,pinned]=pool.probe(a,r);PHASE(scheduler);
    const bool needs_prefill=h*P<a.p+r.out-1;
    if(defer&&needs_prefill){++held_heads;break;}
    int k=min(min(room,chunk),a.p+r.out-h*P);
#ifdef QWEN
    k=pool.grant(a.p,h*P,a.p+r.out,room);
    if(!k)break;
#endif
    if(cfg.atomic_prefill&&h*P+k<a.p+r.out)break;
    m.checks++;
    if(pages(cfg.reserve?a.p+r.out:h*P+k)-pinned>pool.freeN){
#ifdef LINEAGE
     book.finish(false);
#endif
     m.failed++;
     if(pure&&cfg.suppress){
      blocked=true;m.guards++;
      if(cfg.gap)watch_gap(a,r,h);
     }
     break;
    }
    if(cfg.reserve>=2){
     // Before sampling, a caught-up row may need its next decode page.
     for(;prior<s;++prior){
      int v=live[prior],w=in.rows[v].p+qs[v].out;
      owed+=pages(w+(cfg.reserve==3?P:int(w==qs[v].c)))-pages(qs[v].c);
     }
     if(pages(a.p+r.out)-pinned+owed>pool.freeN){++m.failed;break;}
    }
    if constexpr(requires{pool.allow20(*this,j,h,pinned,k,room);})
     if(!pool.allow20(*this,j,h,pinned,k,room))break;
    carried_prefill|=needs_prefill;
    m.admit++;m.hits+=h*P;pure=false;
    if constexpr(requires{pool.decision(0,0,0);})pool.decision(m.steps,j,h);
    r.hit=h*P;r.hits+=r.hit;
    record.admit(j,m.now,r.hit);
    r.entered_h=h*P;
    if(r.admit<0){r.admit=m.now;m.initial_hits+=h*P;}
    else m.reprocessed-=h*P;
    dequeue();live.push_back(j);
#ifdef V8_ACCOUNT
    if constexpr(is_same_v<Memory,Pool>)just_admitted.push_back(j);
#endif
    PHASE(cache);MARK(adopt);pool.adopt(a,r,h);MARK(advance);pool.advance(a,r,k);PHASE(scheduler);room-=k;s++;
   }
  }
  const bool paid=room!=cfg.budget;
  if(!paid){
   if(!interrupted)throw logic_error("Fast stalled without grants or preemption");
   ++record.empty_steps;
  }
  m.observe(live.size(),pool.freeN);
  m.steps++;m.computed+=cfg.budget-room;m.pure+=pure;m.visits+=s;
  if(!interrupted&&!defer)capacity_bound=!wait.empty();
  if(cfg.local_interval()>1&&carried_prefill)last_prefill=executed();
  if(record.audit&&interrupted&&cfg.interval>1)record.after_preemption.push_back(cadence());
#ifdef LINEAGE
  book.step=m.steps;
#endif
  bool show=cfg.dump==1||cfg.dump==2||(cfg.dump==3&&(!pure||finishing));
  if(cfg.dump)m.victim_bytes=max(m.victim_bytes,preempted.capacity()*sizeof(int));
  if(show){
   cout<<"S "<<m.steps<<" "<<m.now<<" "<<pool.freeN;
   for(int j:preempted)cout<<" -"<<j;
  }
  PHASE(forecast);
  if constexpr(Group)if(show)for(int i=0;i<represented;i++){
   int j=live[i];cout<<" "<<j<<",1,"<<qs[j].c+missing(i)<<",-1";
  }
  for(int i=represented;i<s;i++){
   int j=live[i];auto&r=qs[j];int k=r.grant;
   if(!k)continue;
   r.computed+=k;
   if(cfg.fixed){
    // PR LinearTimingProvider classifies by context BEFORE this grant.
    if(r.c-k<in.rows[j].p)pre+=k;
    else {++dec;decode_kv+=r.c;}
   }
   i64 att=(i64)k*(2*r.c-k+1)/2;
   dt+=40000LL*k+att;
   if(k==1&&r.out){db++;ctx+=r.c-1;}
   else {
    pairs+=att;
#ifdef QWEN
    pkv+=r.c-k;
#endif
   }
   if(show)cout<<" "<<j<<","<<k<<","<<r.c<<","<<r.hit;
  }

#ifdef QWEN
  dt=controller->clock.mixed(s-db,cfg.budget-room-db,pkv,db,ctx);
#endif
  WideTime elapsed=cfg.profile?cfg.profile->mixed(cfg.budget-room,db,ctx,pairs):dt;
  if(cfg.fixed)elapsed=paid?record.duration(pre,dec,decode_kv):0;
  if constexpr(requires{pool.price20(*this,s,elapsed);})elapsed=pool.price20(*this,s,elapsed);
#ifdef OBS11
  if(cfg.mode==1&&db){
   diag11.maxctx=max(diag11.maxctx,ctx/db);
   if(cfg.profile&&ctx/db>4095){++diag11.extrap;diag11.extrap_ns+=cfg.profile->coef[3]*db*(ctx/db-4095);}
  }
#endif

  PHASE(state);
  if(cfg.timeout!=INT64_MAX&&elapsed>cfg.timeout-m.now){
   // The batch was already granted. It produces no sample at the hard stop.
   m.now=cfg.timeout;
   if(show)cout<<" X "<<pool.freeN<<" "<<m.now<<"\n";
   return;
  }
  const int after_alloc=pool.freeN;
  if(record.audit)record.round(m.steps,m.now,time_after(m.now,elapsed),live,qs,s,pre,dec,decode_kv,preempted);
  m.now=time_after(m.now,elapsed);
  int write=0;
  if constexpr(Group){
   if constexpr(!Dense)front.sum+=represented;
   m.generated+=represented;
   write=retire_front();
  }
  for(int i=represented;i<(int)live.size();i++){
   int j=live[i];auto &r=qs[j];auto &a=in.rows[j];
   if(i<s&&r.grant&&r.c==a.p+r.out){
    if(!r.out){r.first=m.now;m.misses+=m.now-r.ts>cfg.first_limit;}
    record.rows[j].deliver(r.out,m.now);
    r.out++;m.generated++;
    if(r.out==target(j)){
     r.end=m.now;m.done++;
     m.end_lease(r);PHASE(cache);MARK(release);pool.release(r,cfg.apc);blocked=false;
     PHASE(client);complete(j);PHASE(state);
     continue;
    }
   }
   if constexpr(Group)if(write==front.n&&(front.n||live.size()>=8))attach(j);
   live[write++]=j;
  }
  live.resize(write);
  if(record.audit)record.end_round(pool.allocs-previous_allocs,after_alloc,pool.freeN);
  if(show)cout<<" F "<<pool.freeN<<" "<<m.now<<"\n";
 }
#ifdef SERIES
 i64 previous_done=0;
 void sample(){
  if constexpr(requires{pool.active_parts();}){
   if(m.done<previous_done+1000 && m.done!=i64(qs.size()))return;
   previous_done=m.done;
   cerr<<cfg.mode<<','<<m.done<<','<<pool.active_parts()<<','<<pool.parts.size()
       <<','<<pool.cuts<<','<<pool.merged<<','<<pool.recs<<','<<pool.peak_holds
       <<','<<pool.peak_exceptions<<','<<pool.pool_bytes()<<','<<pool.buffer_bytes()
       <<','<<m.evict<<','<<m.steps<<'\n';
  }
 }
#endif
 void run(){
  if(record.audit)record.cold=cadence();
  while(cfg.timeout==INT64_MAX||m.now<cfg.timeout){
#ifdef LINEAGE
   book.step=m.steps;
#endif
   PHASE(client);
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 next_time=min(cfg.timeout,max(m.now,e.first));
    m.idle_ns+=next_time-m.now;m.now=next_time;
   }
   if constexpr(Limited&&!Sparse)if(front.until<=m.steps+1){
    ++m.temp_expired;restore_suffix();
   }
   drain();
   if(cfg.timeout!=INT64_MAX&&m.now>=cfg.timeout)break;
   if(live.empty()&&wait.empty())continue;
#ifdef CROSS_AUDIT
   // Compare the actual dispatch boundaries against R. Project deferred
   // pages into a private copy of the compact pool for the snapshot only.
   if constexpr(requires{pool.publish_to(in.rows[0],qs[0],0);}){
    auto shadow=*this;
    for(int j:live){
     const auto &a=in.rows[j];auto &q=shadow.qs[j];
     if(q.eager<a.shared)shadow.pool.publish_to(a,q,min(a.shared,q.c/P));
    }
    audit_state(shadow);
   }else audit_state(*this);
#endif
   PHASE(scheduler);
   MARK(jump);
   if constexpr(requires{pool.absent(in.rows[0],qs[0]);})
    if(cfg.fill&&cfg.jump&&prefill()){
#ifdef AUDIT
     if(cfg.dump==4)snapshot();
#endif
     continue;
    }
   if(cfg.jump&&cfg.dump!=2&&jump())continue;
   PHASE(scheduler);step();
#ifdef SERIES
   sample();
#endif
#ifdef AUDIT
   if(cfg.dump==2)snapshot();
#endif
  }
  PHASE(client);drain();
  PHASE(cache);
  // A cutoff is a visibility boundary. Commit postponed pages and
  // unpin canceled work in live order, before reporting pool counters.
  for(int j:live){m.end_lease(qs[j]);pool.release(qs[j],cfg.apc);}
  live.clear();PHASE(outside);
#ifdef CROSS_AUDIT
  audit_state(*this);
#endif
#ifdef AUDIT
  if(cfg.dump==2||cfg.dump==4)audit_state(*this);
#endif
  assert(pool.freeN==cfg.cap);
  #ifndef QWEN
  if(cfg.cutoff==INT64_MAX)assert(m.done==(int)qs.size()&&pool.freeN==cfg.cap);
#endif
 }
};
