#pragma once
// A: FCFS over all active rows. No membership, shared clock or page summary.
// live[] is the parallel array of request ids. gap>0 is the exact remaining
// prefill/recompute work to produce the next output. gap==0 means caught up.
template<class Memory,Limit limit,Guard guard,int Kind=Plain>
struct HotEngine : Engine<Memory,limit,guard,Kind> {
 using Base=Engine<Memory,limit,guard,Kind>;
 using Base::cfg;using Base::in;using Base::m;using Base::pool;using Base::qs;
 using Base::live;using Base::wait;using Base::covers;using Base::events;
 using Base::next;using Base::idx;using Base::complete;using Base::blocked;
 using Base::gap_depth;using Base::gap_key;using Base::watch_gap;using Base::edge_at;
 struct Hot {int c,left,gap,hi;};
 Hot hot[64];
 bool spare11=false;
 explicit HotEngine(const Input &a,Conf c):Base(a,c){
  static_assert(P==16&&limit==Histogram&&guard==OnFailure);
  if(!c.apc||c.batch>64||c.fixed||c.cutoff!=INT64_MAX||c.timeout!=INT64_MAX||
     c.cross||(c.registration!=Conf::Immediate&&c.registration!=Conf::Depth))
   throw invalid_argument("hot requires APC, batch<=64, full run, default or table clock, immediate or depth");
 }
 // While the row is decoding, the cold count includes exactly the work
 // through r.c. All later grants belong to this same, uninterrupted lease.
 void project(int i){
  const auto &d=hot[i];int j=live[i];auto &r=qs[j];
  r.computed+=d.c-r.c;r.c=d.c;r.out=in.rows[j].d-d.left;
 }
 void observe_depth(int j){
  if(covers.empty())covers.resize(in.widths.size());
  const auto &a=in.rows[j];auto &r=qs[j];int from=0;
  for(auto [g,end]:a.runs){
   auto &s=covers[g];
   if(s.owner>=0&&end>qs[s.owner].eager){
    auto &q=qs[s.owner];const auto &b=in.rows[s.owner];
    // A live owner has a slot because this suffix is shared. A released
    // owner has c==0. Change the hot bound before the next scheduling pass.
    if(q.slot>=0){
     int i=find(live.begin(),live.end(),s.owner)-live.begin();
     assert(i<int(live.size()));project(i);hot[i].hi=b.shared*P;
    }
    int z=min(b.shared,q.c/P);
    if(z>q.pinned_pages){pool.publish_to(b,q,z);++pool.flushes;}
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
  while(true){
   auto [t,j]=next();if(t>m.now)return;
   if(in.rows[j].tree<0)idx++;else events.pop();
   if(cfg.registration==Conf::Depth)observe_depth(j);
   qs[j].ts=t;wait.push_back(j);m.client++;
  }
 }
 void wake(const Row&a,int c,int k){
  if(!cfg.gap||(gap_key>=0&&c/P<=gap_depth&&(c+k)/P>gap_depth&&edge_at(a,gap_depth)==gap_key)){
   blocked=false;m.wake_pub++;
  }else m.ignored_pub++;
 }
 bool pressure(int i,int need,vector<int>& victims,bool&pure){
  do{
   int tail=int(live.size())-1;project(tail);
   int j=live.back();auto &r=qs[j];live.pop_back();
   if(cfg.dump)victims.push_back(j);
   m.reprocessed+=r.c;m.end_lease(r);
   PHASE(cache);MARK(release);pool.release(r,cfg.apc);PHASE(scheduler);
   ++r.preempt;++m.evict;wait.push_front(j);
   pure=blocked=false;
   if(i==tail)return false;
  }while(need>pool.freeN);
  return true;
 }
 void retire(){
  int n=live.size(),i=0;
  while(hot[i].left)++i;
  int write=i;
  for(;i<n;i++){
   int j=live[i];
   if(!hot[i].left){
    project(i);auto &r=qs[j];r.end=m.now;++m.done;
    m.end_lease(r);PHASE(cache);MARK(release);pool.release(r,cfg.apc);blocked=false;
    PHASE(client);complete(j);PHASE(state);
   }else{
    hot[write]=hot[i];live[write++]=j;
   }
  }
  live.resize(write);
 }
 template<bool Dump>void step(){
  int room=cfg.budget,ctx=0,prefill_tokens=0,miss=0;
  i64 pairs=0;
  bool pure=true,finishing=false,show_end=false;
  int first[64],nf=0,grant[64];
  vector<int> victims;
  const int nr=live.size();
  // Admission and interrupted prefill already have current cold state.
  // In particular, the table class for a one-token recompute uses old
  // output, even though the scheduler must still treat it as mixed.
  auto dynamic=[&](int i,int j,int k){
   auto &d=hot[i];auto &r=qs[j];const auto &a=in.rows[j];
   if constexpr(Dump){show_end|=d.left==1;grant[i]=k;}
   if(k==1&&r.out)ctx+=r.c;
   else{prefill_tokens+=k;pairs+=i64(k)*(2*r.c+k+1)/2;}
   PHASE(cache);MARK(advance);pool.advance(a,r,k);PHASE(scheduler);
   r.computed+=k;d.c=r.c;d.gap-=k;room-=k;pure=false;
   if(!d.gap){
    if(!r.out)first[nf++]=j;
    ++r.out;finishing|=--d.left==0;
   }else{
    ++miss;
    // Recovery can reach c=p+out-1 without producing output this round.
    // Its next grant is already a decode when an earlier output exists.
    if(d.gap==1&&r.out)d.gap=0;
   }
  };
  int s=0;
  for(;s<int(live.size())&&room;s++){
   auto &d=hot[s];int c=d.c;
   if(d.gap){
    int k=min({room,cfg.chunk,d.gap}),need=pages(c+k)-pages(c);
    if(need>pool.freeN&&!pressure(s,need,victims,pure))break;
    int j=live[s];
    if(blocked&&c<d.hi&&(c+k)/P>c/P)wake(in.rows[j],c,k);
    dynamic(s,j,k);
   }else{
    // A caught-up row requests one token. Allocate and publish at the
    // two distinct boundaries in FCFS order, never batch page requests.
    if(!(c&(P-1))){
     if(!pool.freeN&&!pressure(s,1,victims,pure))break;
     PHASE(cache);pool.consume(1);PHASE(scheduler);
    }else if(c<d.hi&&!((c+1)&(P-1))){
     int j=live[s];const auto &a=in.rows[j];
     if(blocked)wake(a,c,1);
     PHASE(cache);pool.publish_to(a,qs[j],(c+1)/P);PHASE(scheduler);
    }
    if constexpr(Dump){show_end|=d.left==1;grant[s]=1;}
    ctx+=c;--room;d.c=c+1;finishing|=--d.left==0;
   }
  }
  if(blocked)m.avoided++;
  if(s==nr&&!blocked){
   while(room&&int(live.size())<cfg.batch&&!wait.empty()){
    int j=wait.front();auto &r=qs[j];const auto &a=in.rows[j];
    PHASE(cache);MARK(probe);auto [h,pinned]=pool.probe(a,r);PHASE(scheduler);
    int gap=a.p+r.out-h*P,k=min({room,cfg.chunk,gap});
    ++m.checks;
    if(pages(cfg.reserve?a.p+r.out:h*P+k)-pinned>pool.freeN){
     BOOK(book.finish(false));++m.failed;
     if(pure&&cfg.suppress){
      blocked=true;++m.guards;
      if(cfg.gap)watch_gap(a,r,h);
     }
     break;
    }
    ++m.admit;m.hits+=h*P;
    r.hit=h*P;r.hits+=r.hit;r.entered_h=r.hit;
    if(r.admit<0){r.admit=m.now;m.initial_hits+=r.hit;}
    else m.reprocessed-=r.hit;
    wait.pop_front();live.push_back(j);
    PHASE(cache);MARK(adopt);pool.adopt(a,r,h);PHASE(scheduler);
    hot[s]={r.c,a.d-r.out,gap,r.eager*P};dynamic(s,j,k);++s;
   }
  }
  assert(s>0);
  spare11=room>0;
  int tokens=cfg.budget-room,db=tokens-prefill_tokens;
  ++m.steps;m.computed+=tokens;m.pure+=pure;m.visits+=s;m.generated+=s-miss;
  BOOK(book.step=m.steps);
  bool show=false;
  if constexpr(Dump){
   show=cfg.dump==1||cfg.dump==2||(cfg.dump==3&&(!pure||show_end));
   if(show){
    cout<<"S "<<m.steps<<" "<<m.now<<" "<<pool.freeN;
    for(int j:victims)cout<<" -"<<j;
    for(int i=0;i<s;i++)
     cout<<" "<<live[i]<<","<<grant[i]<<","<<hot[i].c<<","<<(i<nr?-1:qs[live[i]].hit);
   }
  }
  PHASE(forecast);
  m.now+=cfg.profile?cfg.profile->mixed(tokens,db,ctx,pairs):5000000+40000LL*tokens+ctx+db+pairs;
  PHASE(state);
  for(int i=0;i<nf;i++){auto &r=qs[first[i]];r.first=m.now;
   m.misses+=r.first-r.ts>cfg.first_limit;
  }
  m.observe(live.size(),pool.freeN);
  if(finishing)retire();
  if constexpr(Dump)if(show)cout<<" F "<<pool.freeN<<" "<<m.now<<"\n";
 }
 // V6 histogram jump. Check the last row first for a common, immediately
 // disqualifying prefill. This may change a stop reason, never the bound.
 bool jump(int horizon=INT_MAX){
  const int b=live.size();
  if(!b)return false;
  const bool full=b==cfg.batch;
  if(!full&&!wait.empty()&&!blocked){++m.blocked_rounds;return false;}
  if(hot[b-1].gap){++m.stop_mixed;return false;}
  int k=horizon,count[P]={},sum=0;
  i64 *stop=&m.stop_finish;
  auto bound=[&](int h,i64 &reason){if(h<k){k=h;stop=&reason;}};
  for(int i=0;i<b;i++){
   const auto &d=hot[i];
   if(d.gap){++m.stop_mixed;return false;}
   bound(d.left-1,m.stop_finish);
   int phase=d.c&(P-1);
   if(d.c<d.hi&&k>=P-phase){bound(P-phase-1,m.stop_pub);++m.stops;}
   if(k<2){++*stop;return false;}
   ++count[(-d.c)&(P-1)];sum+=d.c;
  }
  PHASE(forecast);
  auto cost=[&](i64 h)->i64{
   if(cfg.profile)return cfg.profile->pure(b,sum/b,h);
   return h*(5000000+40001LL*b+sum)+b*h*(h-1)/2;
  };
  if(!full&&wait.empty()){
   i64 diff=next().first-m.now;
   if(cost(k)>diff){
    int l=1,u=k;
    while(l<u){int mid=(l+u)/2;if(cost(mid)>=diff)u=mid;else l=mid+1;}
    bound(l,m.stop_arrival);
   }
  }
  PHASE(scheduler);
  int q=pool.freeN/b,r=pool.freeN%b,s=0;
  while(r>=count[s])r-=count[s++];
  if(i64(q)*P+s<k)bound(q*P+s,m.stop_capacity);
  ++*stop;if(k<2)return false;
  auto need=[&](int n){return n/P*b+accumulate(count,count+n%P,0);};
  if(cfg.dump==1){
   for(int t=1;t<=k;t++){
    int left=pool.freeN-need(t);
    cout<<"S "<<m.steps+t<<" "<<m.now+cost(t-1)<<" "<<left;
    for(int i=0;i<b;i++)cout<<" "<<live[i]<<",1,"<<hot[i].c+t<<",-1";
    cout<<" F "<<left<<" "<<m.now+cost(t)<<"\n";
   }
  }
  PHASE(cache);pool.consume(need(k));PHASE(state);
  for(int i=0;i<b;i++){hot[i].c+=k;hot[i].left-=k;}
  m.generated+=i64(k)*b;m.computed+=i64(k)*b;m.now+=cost(k);
  m.pure+=k;m.steps+=k;++m.jumps;m.skipped+=k;m.visits+=b;
  if(blocked)m.avoided+=k;
  return true;
 }
 // Same window and modes as V6 prefill.hpp. Every non-tail row is
 // rechecked, and none may complete or publish within this window.
 i64 observed_until=0;
 bool prefill(){
  const int b=int(live.size())-1;
  if(b<0||blocked||cfg.chunk!=INT_MAX||cfg.dump==2||cfg.dump==3)return false;
  if(cfg.fill==1&&observed_until>m.steps)return false;
  auto &tail=hot[b];const int s=cfg.budget-b;
  int h=(tail.gap-1)/s;
  if(h<2)return false;
  ++m.fill_cases;
  auto &r=qs[live[b]];const auto &a=in.rows[r.id];
  if(cfg.profile&&((s==1&&r.out>0)||cfg.profile->coef[2]<0))return false;
  i64 sumc=0;
  for(int i=0;i<b;i++){
   const auto &d=hot[i];
   if(d.gap)return false;
   h=min(h,d.left-1);
   if(d.c<d.hi)h=min(h,P-d.c%P-1);
   if(h<2){++m.fill_front_stop;return false;}
   sumc+=d.c;
  }
  const i64 first_pairs=i64(s)*(2LL*r.c+s+1)/2;
  auto cost=[&](i64 n){
   if(cfg.profile)return cfg.profile->prefill_cost(n,cfg.budget,b,sumc,first_pairs);
   return i64(n*(5000000+40000LL*cfg.budget+sumc+b+first_pairs)+(i64(s)*s+b)*n*(n-1)/2);
  };
  auto end=next().first;
  if(end!=INT64_MAX&&cost(h-1)>=end-m.now){
   int l=1,u=h-1;
   while(l<u){int z=(l+u)/2;if(cost(z)>=end-m.now)u=z;else l=z+1;}
   h=l;++m.fill_arrival;
  }
  if(h<2)return false;
  auto decode_need=[&](int n){
   int v=0;
   for(int i=0;i<b;i++){int c=hot[i].c;v+=pages(c+n)-pages(c);}
   return v;
  };
  auto need=[&](int n){return pages(r.c+n*s)-pages(r.c)+decode_need(n);};
  if(need(h)>pool.freeN){
   int l=0,u=h-1;
   while(l<u){int z=(l+u+1)/2;if(need(z)<=pool.freeN)l=z;else u=z-1;}
   h=l;++m.fill_capacity;
  }
  if(h<2)return false;
  if(min(r.eager,(r.c+h*s)/P)>r.pinned_pages&&!pool.absent(a,r)){
   ++m.fill_present;return false;
  }
  ++m.fill_runs;m.fill_rounds+=h;m.fill_visits+=i64(b+1)*h;
  m.fill_wait+=!wait.empty()?h:0;m.fill_mixed+=b?h:0;
  if(cfg.fill==1){observed_until=m.steps+h;return false;}
  if(cfg.dump==1){
   for(int t=1;t<=h;t++){
    int left=pool.freeN-need(t);
    cout<<"S "<<m.steps+t<<" "<<m.now+cost(t-1)<<" "<<left;
    for(int i=0;i<b;i++)cout<<" "<<live[i]<<",1,"<<hot[i].c+t<<",-1";
    cout<<" "<<r.id<<","<<s<<","<<r.c+t*s<<",-1 F "<<left<<" "<<m.now+cost(t)<<"\n";
   }
  }
  PHASE(cache);
  if(cfg.fill==2){
   for(int t=0;t<h;t++){
    for(int i=0;i<b;i++)if(!((hot[i].c+t)&(P-1)))pool.consume(1);
    pool.advance(a,r,s);
   }
  }else{
   int dn=decode_need(h);if(dn)pool.consume(dn);
   pool.advance(a,r,h*s);
  }
  r.grant=s;r.hit=-1;r.computed+=h*s;tail.gap-=h*s;tail.c=r.c;
  if(tail.gap==1&&r.out)tail.gap=0;
  for(int i=0;i<b;i++){hot[i].c+=h;hot[i].left-=h;}
  m.generated+=i64(b)*h;m.computed+=i64(cfg.budget)*h;m.steps+=h;
  m.skipped+=h;++m.jumps;m.visits+=b+1;m.now+=cost(h);
  return true;
 }
#ifdef AUDIT
 void snapshot(){
  for(int i=0;i<int(live.size());i++)project(i);
  audit_state(*this);
 }
#endif
 void run(){
  while(true){
   if(this->reject_query())return;
   BOOK(book.step=m.steps);
   PHASE(client);
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   drain();
   PHASE(scheduler);MARK(jump);
   if(cfg.jump){
    if(cfg.fill&&prefill()){
     m.observe(live.size(),pool.freeN);
#ifdef AUDIT
     if(cfg.dump==4)snapshot();
#endif
     continue;
    }
    if(cfg.dump!=2&&jump()){m.observe(live.size(),pool.freeN);continue;}
   }
   PHASE(scheduler);
   if(cfg.dump)step<true>();else step<false>();
#ifdef AUDIT
   if(cfg.dump==2)snapshot();
#endif
  }
  PHASE(outside);
#ifdef AUDIT
  if(cfg.dump==2||cfg.dump==4)audit_state(*this);
#endif
  assert(m.done==i64(qs.size())&&pool.freeN==cfg.cap);
 }
};
