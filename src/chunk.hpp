#pragma once
#include <bit>
#include "reserve9.hpp"
#include "span9.hpp"
#include "meter9.hpp"

// Independent fixed prefill cap, FCFS append and tail preemption only.
// Include after sim.hpp. Multi=false keeps only the leading eligible span.
// Engine supplies the event queue, delayed reader observation and feedback.
template<class Memory,Limit limit,Guard guard,bool Multi=true,bool Dynamic=false>
struct ChunkEngine : Engine<Memory,limit,guard> {
 using Base=Engine<Memory,limit,guard>;
 using Base::in; using Base::cfg; using Base::m; using Base::pool;
 using Base::qs; using Base::wait; using Base::live; using Base::blocked;
 using Base::gap_key; using Base::gap_depth; using Base::edge_at;
 using Base::target; using Base::drain; using Base::complete; using Base::next;

 explicit ChunkEngine(const Input&a,Conf c):Base(a,c){
  static_assert(limit==Histogram);
  if(c.batch>64||!c.apc||c.reserve||c.fill||c.cross||c.fixed||
     c.chunk<=0||c.timeout!=INT64_MAX||c.cutoff!=INT64_MAX||
     (c.registration!=Conf::Immediate&&c.registration!=Conf::Depth))
   throw invalid_argument("chunk spans require full FCFS, <=64, APC on demand, no prefill jump or cross, immediate or depth");
 }
 // The sum of (c - step), due dates and phase counts stay invariant across
 // ordinary grants and pure jumps. Only joins, finishes, and victims edit them.
 using Span=kv9::Span<i64,P>;
 Span span[64];
 i64 due[64];
#ifdef REQUEST_OFFSETS
 // E5 control for mode 73. Store the start of a pause per request slot.
 // Only transitions change its expiration. The aggregate histogram and
 // min-expiry summary, grants, fallback and tail victims remain shared.
 i64 frozen[64]{};
 uint64_t asleep=0;
 static uint64_t range_mask(int i,int n){
  return (~uint64_t(0)>>(64-n))<<i;
 }
 void freeze(int i,int n){
  auto mask=range_mask(i,n);
  for(auto set=mask&~asleep;set;set&=set-1){
   frozen[countr_zero(set)]=m.steps;
#ifdef CHUNK_DIAG
   ++obs.offset_enter;
#endif
  }
  asleep|=mask;
 }
 void resume(uint64_t mask){
  for(auto set=mask&asleep;set;set&=set-1){
   int i=countr_zero(set);
   due[i]+=m.steps-frozen[i];
#ifdef CHUNK_DIAG
   ++obs.offset_resume;
#endif
  }
  asleep&=~mask;
 }
#endif
 uint64_t starts=0;
 static uint64_t bit(int i){return uint64_t(1)<<i;}
 bool begins(int i)const{return starts&bit(i);}
 i64 due_at(int k,int i)const{
#ifdef REQUEST_OFFSETS
  if(asleep&bit(i))return due[i]+m.steps-frozen[i];
#endif
  if constexpr(Dynamic)return due[i]+span[k].shift;
  else return due[i];
 }
 int lag(int i)const{
  int j=live[i];
  int k=0;
  if constexpr(Dynamic)k=int(std::bit_width(starts&(~uint64_t(0)>>(63-i))))-1;
  return int(target(j)-(due_at(k,i)-m.steps))-qs[j].out;
 }
 void restore(int i){
#ifdef CHUNK_DIAG
  ++obs.restored_rows;
#endif
  auto &r=qs[live[i]];int h=lag(i);
  assert(h>=0);
  r.out+=h;r.c+=h;r.computed+=h;
  if(h){r.grant=1;r.hit=-1;}
 }
#ifdef CHUNK_DIAG
 struct Diagnostic{
  i64 offset_enter=0,offset_resume=0;
  i64 restored_rows=0,remin=0;
  i64 pause_members=0,single_pause=0,small_pause=0,partial_width=0;
  i64 target_partial=0,target_width=0,target_frozen=0,target_pause_rows=0;
  i64 segments=0,nonhead=0,other_grants=0,merges=0,joined=0;
  i64 later_victims=0,local_victims=0,revoked=0,dynamic_victims=0;
  i64 consumes=0,paid=0,compacted=0,scanned=0;
  void write(ostream&o)const{
#define SPAN_FIELD(x) o<<",\"" #x "\":"<<x
   SPAN_FIELD(segments);SPAN_FIELD(nonhead);SPAN_FIELD(other_grants);
   SPAN_FIELD(merges);SPAN_FIELD(joined);SPAN_FIELD(later_victims);
   SPAN_FIELD(local_victims);SPAN_FIELD(revoked);SPAN_FIELD(dynamic_victims);
   SPAN_FIELD(consumes);SPAN_FIELD(paid);
   SPAN_FIELD(compacted);SPAN_FIELD(scanned);
   SPAN_FIELD(restored_rows);SPAN_FIELD(remin);
   SPAN_FIELD(offset_enter);SPAN_FIELD(offset_resume);
   SPAN_FIELD(pause_members);SPAN_FIELD(single_pause);SPAN_FIELD(small_pause);SPAN_FIELD(partial_width);
   SPAN_FIELD(target_partial);SPAN_FIELD(target_width);SPAN_FIELD(target_frozen);SPAN_FIELD(target_pause_rows);
#undef SPAN_FIELD
  }
 } obs;
#define CHUNK_COUNT(expr) do{obs.expr;}while(false)
#else
#define CHUNK_COUNT(expr) ((void)0)
#endif
 // Active lease progress must be restored before the release, and only
 // a member of the span being paid can cancel a pending local allocation.
 int victim(int cursor,vector<int>&ids,bool&pure){
  int tail=int(live.size())-1,id=live.back(),cancel=0;
  int k=std::bit_width(starts)-1;
  auto &r=qs[id];
  if(k>=0&&k+span[k].n==tail+1){
   assert(k>=cursor);
#ifdef REQUEST_OFFSETS
   resume(bit(tail));
#endif
   restore(tail);
   auto &v=span[k];v.remove(r.c,m.steps);
   if(k==cursor){
    cancel=r.c%P==0;
    CHUNK_COUNT(local_victims++);CHUNK_COUNT(revoked+=cancel);
   }else{CHUNK_COUNT(later_victims++);}
   if(!v.n)starts^=bit(k);
   else if(v.first_due==due_at(k,tail)){
    CHUNK_COUNT(remin+=v.n);
#ifdef REQUEST_OFFSETS
    v.first_due=INT64_MAX;
    for(int j=k;j<tail;++j)v.first_due=min(v.first_due,due_at(k,j));
#else
    v.first_due=*min_element(due+k,due+tail)+v.shift;
#endif
   }
   ++m.group_victims;
  }else{CHUNK_COUNT(dynamic_victims++);}
  if(cfg.dump)ids.push_back(id);
  m.reprocessed+=r.c;m.end_lease(r);pool.release(r,cfg.apc);
  ++r.preempt;++m.evict;wait.push_front(id);live.pop_back();
  pure=blocked=false;
  return cancel;
 }
 void pay(int i,vector<int>&ids,bool&pure){
  int left=span[i].phase[m.steps&(P-1)];
  CHUNK_COUNT(paid+=left);
  while(!kv9::fits(pool.freeN,kv9::demand(left))){
   int used=pool.freeN;
   if(used){pool.consume(used);CHUNK_COUNT(consumes++);}
   left-=used;
   left-=victim(i,ids,pure);
  }
  if(left){pool.consume(left);CHUNK_COUNT(consumes++);}
 }
 void finish(int j){
  auto &r=qs[j];r.end=m.now;++m.done;
  m.end_lease(r);pool.release(r,cfg.apc);blocked=false;complete(j);
 }
 // After every allocation and publication in this round, retire in FCFS
 // order. A dynamic barrier can disappear by finishing or becoming eligible.
 void settle(){
  int w=0,last=-1,n=live.size();
  uint64_t rebuilt=0;
#ifdef REQUEST_OFFSETS
  uint64_t relocated=0;
#endif
  for(int i=0;i<n;){
   if(begins(i)){
    auto &v=span[i];int stop=i+v.n;
    if(v.first_due<=m.steps){
     CLOCK9(auto expiration9=meter9.enter(7);)
     CHUNK_COUNT(scanned+=v.n);
     v.first_due=INT64_MAX;
     int dst=i;
     for(int k=i;k<stop;k++){
      if(due_at(i,k)==m.steps){
       int j=live[k];restore(k);v.remove(qs[j].c,m.steps);finish(j);
      }else{
       v.first_due=min(v.first_due,due_at(i,k));
       due[dst]=due[k];live[dst++]=live[k];
      }
     }
     CLOCK9(meter9.leave(7,expiration9);)
    }
    int len=v.n;
    if(len){
#ifdef REQUEST_OFFSETS
     // A span with a due member has been paid and cannot be asleep.
     auto held=asleep&range_mask(i,len);
     relocated|=held>>(i-w);
     if(held&&w!=i)std::move(frozen+i,frozen+i+len,frozen+w);
#endif
     if(w!=i){
      CLOCK9(auto compact9=meter9.enter(8);)
      CHUNK_COUNT(compacted+=len);
      std::move(due+i,due+i+len,due+w);
      std::move(live.begin()+i,live.begin()+i+len,live.begin()+w);
      CLOCK9(meter9.leave(8,compact9);)
     }
     if(last>=0){
      if constexpr(Dynamic)if(v.shift!=span[last].shift){
       CLOCK9(auto rebase9=meter9.enter(9);)
       for(int k=w;k<w+len;++k)due[k]+=v.shift-span[last].shift;
       dyn.rebased+=len;
       CLOCK9(meter9.leave(9,rebase9);)
      }
      span[last].merge(v);CHUNK_COUNT(merges++);
     }else{
      if(w!=i)span[w]=v;
      last=w;rebuilt|=bit(w);
     }
     w+=len;
    }
    i=stop;continue;
   }
   int j=live[i++];auto &r=qs[j];auto &a=in.rows[j];
   if(r.c==a.p+r.out){
    if(!r.out){r.first=m.now;m.misses+=m.now-r.ts>cfg.first_limit;}
    ++r.out;++m.generated;
    if(r.out==target(j)){finish(j);continue;}
   }
   if(cfg.mode!=89&&cfg.mode!=94&&((Multi&&(!Dynamic||(cfg.mode!=78&&cfg.mode!=80&&cfg.mode!=88&&cfg.mode!=93&&cfg.mode!=102)))||!w||last>=0)&&(last>=0||n>=8)&&r.out&&r.c==a.p+r.out-1&&r.c/P>=a.shared){
    if(last<0){last=w;span[w]={};rebuilt|=bit(w);}
    i64 date=m.steps+target(j)-r.out;
    due[w]=date-span[last].shift;
    span[last].add(r.c,date,m.steps);
    CHUNK_COUNT(joined++);
   }else last=-1;
   live[w++]=j;
  }
  live.resize(w);starts=rebuilt;
#ifdef REQUEST_OFFSETS
  asleep=relocated;
#endif
 }
 struct Bill{
  i64 dt=5000000,ctx=0,pairs=0;
  int db=0;
  void decode(int n,i64 c){dt+=40001LL*n+c;ctx+=c;db+=n;}
  void row(Req&r,int k){
   r.computed+=k;
   i64 att=i64(k)*(2*r.c-k+1)/2;dt+=40000LL*k+att;
   if(k==1&&r.out){++db;ctx+=r.c-1;}
   else pairs+=att;
  }
 };
 void display(int h,int stop=INT_MAX)const{
  for(int i=0;i<min(stop,int(live.size()));){
   if(begins(i)){
    int end=i+span[i].n;
    for(;i<end;i++){
     int j=live[i];cout<<" "<<j<<",1,"<<qs[j].c+lag(i)+h<<",-1";
    }
   }else{
    int j=live[i++];auto &r=qs[j];
    if(h)cout<<" "<<j<<",1,"<<r.c+h<<",-1";
    else cout<<" "<<j<<","<<r.grant<<","<<r.c<<","<<r.hit;
   }
  }
 }
 struct Meter8{
  i64 paused=0,pause_ranges=0,partial=0,expanded=0,all_back=0;
  i64 cheap=0,fine=0,inspected=0,rebased=0,ordered=0,paid_spans=0;
  i64 cut_ns=0,pause_ns=0,round_max=0;
  i64 no_settle=0,saved_explicit=0,saved_starts=0;
 } dyn;
 void detach(int i){
#ifdef REQUEST_OFFSETS
  resume(range_mask(i,span[i].n));
#endif
  int stop=i+span[i].n;
  for(int j=i;j<stop;++j)restore(j);
  starts^=bit(i);dyn.expanded+=stop-i;
 }
 void step(){ step_impl<false>(false); }
 template<bool Lazy>void step_impl(bool notify){
  int room=cfg.budget,nr=live.size(),grouped=0;
  bool pure=true,finishing=false;
  vector<int> ids;
  Bill bill;
  int s=0;
  CLOCK9(i64 cut9=0;)
#ifdef V8_METERS
  Clock::time_point cut_start;
  bool cut=false;
#endif
  for(;s<int(live.size())&&room;){
   if constexpr(Dynamic)if(begins(s)&&room<span[s].n){
    if constexpr(Lazy)notify=true;
    CLOCK9(cut9=meter9.enter(6,true);)
#ifdef V8_METERS
    cut_start=Clock::now();cut=true;
#endif
    CHUNK_COUNT(partial_width+=span[s].n);
#ifdef CHUNK_DIAG
    if(m.steps>=16&&m.steps<32){++obs.target_partial;obs.target_width+=span[s].n;}
#endif
    ++dyn.partial;detach(s);
   }
   if(begins(s)){
    if constexpr(Dynamic)++dyn.paid_spans;
#ifdef REQUEST_OFFSETS
    if(asleep)resume(range_mask(s,span[s].n));
#endif
    pay(s,ids,pure);
    auto &v=span[s];
    if(!v.n)break;
    assert(room>=v.n);
    bill.decode(v.n,v.sum(m.steps));
    finishing|=v.first_due==m.steps+1;
    if constexpr(Lazy)notify|=v.first_due<=m.steps+1;
    CHUNK_COUNT(segments++);CHUNK_COUNT(nonhead+=s>0);CHUNK_COUNT(other_grants+=s?v.n:0);
    grouped+=v.n;room-=v.n;s+=v.n;
    continue;
   }
   int j=live[s];auto &r=qs[j];auto &a=in.rows[j];
   int k=min(min(room,cfg.chunk),a.p+r.out-r.c);
   assert(k>0);
   // This row's multi-page grant is indivisible. No partial debit here.
   int need=pages(r.c+k)-pages(r.c);
   while(s<int(live.size())&&need>pool.freeN)victim(s,ids,pure);
   if(s>=int(live.size()))break;
   if(!r.out||r.c!=a.p+r.out-1)pure=false;
   finishing|=r.out+1==target(j);
   if(blocked&&r.c/P<r.eager&&(r.c+k)/P>r.c/P){
    if(!cfg.gap||(gap_key>=0&&r.c/P<=gap_depth&&(r.c+k)/P>gap_depth&&edge_at(a,gap_depth)==gap_key)){
     blocked=false;++m.wake_pub;
    }else ++m.ignored_pub;
   }
   r.hit=-1;pool.advance(a,r,k);room-=k;bill.row(r,k);++s;
   if constexpr(Lazy)notify|=r.c>=a.p+r.out-int(r.out>0);
  }
#ifdef V8_METERS
  if constexpr(Dynamic)if(cut)dyn.cut_ns+=chrono::duration_cast<chrono::nanoseconds>(Clock::now()-cut_start).count();
#endif
  if constexpr(Dynamic)if(s<int(live.size())){
   CLOCK9(auto pause9=(starts&(~uint64_t(0)<<s))?meter9.enter(5):0;)
#ifdef V8_METERS
   auto pause_start=Clock::now();
#endif
   dyn.paused+=int(live.size())-s;
   for(uint64_t mask=starts&(~uint64_t(0)<<s);mask;mask&=mask-1){
    int k=countr_zero(mask);
#ifdef CHUNK_DIAG
    obs.pause_members+=span[k].n;obs.single_pause+=span[k].n==1;obs.small_pause+=span[k].n<=4;
    if(m.steps>=16&&m.steps<32){++obs.target_frozen;obs.target_pause_rows+=span[k].n;}
#endif
    if(cfg.mode==77)detach(k);
    else {
     span[k].pause();
#ifdef REQUEST_OFFSETS
     freeze(k,span[k].n);
     span[k].shift=0;
#endif
    }
    ++dyn.pause_ranges;
   }
   CLOCK9(meter9.leave(5,pause9);)
#ifdef V8_METERS
   dyn.pause_ns+=chrono::duration_cast<chrono::nanoseconds>(Clock::now()-pause_start).count();
#endif
  }
  if(blocked)++m.avoided;
  if(int(live.size())==nr&&!blocked){
   while(room&&int(live.size())<cfg.batch&&!wait.empty()){
    int j=wait.front();auto &r=qs[j];auto &a=in.rows[j];
    auto [h,pinned]=pool.probe(a,r);
    int k=min(min(room,cfg.chunk),a.p+r.out-h*P);
    ++m.checks;
    if(pages(h*P+k)-pinned>pool.freeN){
     ++m.failed;
     if(pure&&cfg.suppress){
      blocked=true;++m.guards;
      if(cfg.gap)this->watch_gap(a,r,h);
     }
     break;
    }
    ++m.admit;m.hits+=h*P;pure=false;
    r.hit=h*P;r.hits+=r.hit;r.entered_h=h*P;
    if(r.admit<0){r.admit=m.now;m.initial_hits+=h*P;}
    else m.reprocessed-=h*P;
    wait.pop_front();live.push_back(j);
    pool.adopt(a,r,h);pool.advance(a,r,k);room-=k;bill.row(r,k);++s;
    if constexpr(Lazy)notify|=r.c>=a.p+r.out-int(r.out>0);
   }
  }
  assert(!live.empty());
  m.observe(live.size(),pool.freeN);
  ++m.steps;m.computed+=cfg.budget-room;m.pure+=pure;m.visits+=s;
  m.group_step+=grouped;m.generated+=grouped;
  bool show=cfg.dump==1||cfg.dump==2||(cfg.dump==3&&(!pure||finishing));
  if(show){
   m.victim_bytes=max(m.victim_bytes,ids.capacity()*sizeof(int));
   cout<<"S "<<m.steps<<" "<<m.now<<" "<<pool.freeN;
   for(int j:ids)cout<<" -"<<j;
   display(0,s);
  }
  m.now=time_after(m.now,cfg.profile?cfg.profile->mixed(cfg.budget-room,bill.db,bill.ctx,bill.pairs):bill.dt);
  CLOCK9(auto st9=cut9?0:meter9.enter(10);)
  // Demand, pause and clock are already committed. With neither a new
  // scalar token nor a due member there are no completion callbacks.
  // Order, budget cuts and transitions into the grouping regime force a scan.
  if constexpr(Lazy){
   if(notify||(nr<8&&live.size()>=8))settle();
   else{
    ++dyn.no_settle;
#ifdef CHUNK_DIAG
    dyn.saved_explicit+=live.size();
    for(auto mask=starts;mask;mask&=mask-1){
     ++dyn.saved_starts;dyn.saved_explicit-=span[countr_zero(mask)].n;
    }
#endif
   }
  }else settle();
  CLOCK9(meter9.leave(10,st9);meter9.leave(6,cut9);)
  if(show)cout<<" F "<<pool.freeN<<" "<<m.now<<"\n";
 }
 // Same pure decode horizon as Engine<...,Histogram,OnFailure>. Every span
 // stops at its first completion, every other row before its next eager page.
 bool jump(int horizon=INT_MAX){
  int b=live.size();
  if(!b)return false;
  bool full=b==cfg.batch;
  if(!full&&!wait.empty()&&!blocked){++m.blocked_rounds;return false;}
  int k=horizon,count[P]{},grouped=0;
  i64 ctx=0,*stop=&m.stop_finish;
  auto bound=[&](int h,i64& why){if(h<k){k=h;stop=&why;}};
  for(int i=0;i<b;){
   if(begins(i)){
    auto &v=span[i];
    bound(int(v.first_due-m.steps-1),m.stop_finish);
    if(k<2){++*stop;return false;}
    for(int p=0;p<P;p++)count[p]+=v.phase[(m.steps+p)&(P-1)];
    ctx+=v.sum(m.steps);grouped+=v.n;i+=v.n;
   }else{
    int j=live[i++];auto &r=qs[j];auto &a=in.rows[j];
    if(!r.out||r.c!=a.p+r.out-1){++m.stop_mixed;return false;}
    bound(target(j)-r.out-1,m.stop_finish);
    int pub=P-r.c%P;
    if(r.c/P<r.eager&&pub<=k){bound(pub-1,m.stop_pub);++m.stops;}
    if(k<2){++*stop;return false;}
    ++count[pub%P];ctx+=r.c;
   }
  }
  auto cost=[&](i64 h)->WideTime{
   if(cfg.profile)return cfg.profile->pure(b,ctx/b,h);
   return h*(5000000+40001LL*b+ctx)+b*h*(h-1)/2;
  };
  if(i64 end=next_read_ns(*this,!full&&wait.empty());end>=0){
   i64 diff=end-m.now;
   // The cumulative cost may reach an arrival and then stay flat.
   if(cost(k)>=diff){
    int l=1,u=k;
    while(l<u){int mid=(l+u)/2;if(cost(mid)>=diff)u=mid;else l=mid+1;}
    bound(l,m.stop_arrival);
   }
  }
  int q=pool.freeN/b,r=pool.freeN%b,s=0;
  while(r>=count[s])r-=count[s++];
  if(i64(q)*P+s<k)bound(q*P+s,m.stop_capacity);
  ++*stop;
  if(k<2)return false;
  auto need=[&](int t){return t/P*b+accumulate(count,count+t%P,0);};
  if(cfg.dump==1)for(int t=1;t<=k;t++){
   int left=pool.freeN-need(t);
   cout<<"S "<<m.steps+t<<" "<<time_after(m.now,cost(t-1))<<" "<<left;
   display(t);cout<<" F "<<left<<" "<<time_after(m.now,cost(t))<<"\n";
  }
#ifdef REQUEST_OFFSETS
  if(asleep)resume(asleep);
#endif
  pool.consume(need(k));
  for(int i=0;i<b;){
   if(begins(i)){i+=span[i].n;continue;}
   auto &v=qs[live[i++]];v.c+=k;v.out+=k;v.computed+=k;
  }
  m.group_jump+=grouped;m.generated+=i64(k)*b;m.computed+=k*b;
  m.now=time_after(m.now,cost(k));m.pure+=k;m.steps+=k;++m.jumps;m.skipped+=k;m.visits+=b;
  if(blocked)m.avoided+=k;
  return true;
 }
#ifdef AUDIT
 void snapshot(){
  auto shadow=*this;
  for(int i=0;i<int(live.size());){
   if(!begins(i)){++i;continue;}
   int end=i+span[i].n;
   for(;i<end;i++)shadow.restore(i);
  }
  audit_state(shadow);
 }
#endif
 void run(){
  while(true){
   if(this->reject_query())return;
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 time=max(m.now,e.first);m.idle_ns+=time-m.now;m.now=time;
   }
   // A span only contains rows with floor(c/P)>=shared at entry.
   // observe_depth's min(shared,c/P) therefore stays exact even before restore.
   drain();
   if(cfg.jump&&cfg.dump!=2&&jump()){m.observe(live.size(),pool.freeN);continue;}
   step();
#ifdef AUDIT
   if(cfg.dump==2)snapshot();
#endif
  }
#ifdef AUDIT
  if(cfg.dump==2||cfg.dump==4)audit_state(*this);
#endif
  assert(m.done==i64(qs.size())&&pool.freeN==cfg.cap);
 }
#undef CHUNK_COUNT
};
