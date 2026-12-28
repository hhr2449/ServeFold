#pragma once
// A grant epoch changes on a logical round, never on a CPU iteration.
struct Policy8 {
 int period=0,b=0,c=0;
 int fair=0,surge=0,surge_budget=0,surge_chunk=0;
 bool feedback()const{return fair||surge;}
 bool once=false,df=false;
 string times;
 void validate(const Conf& x,int mode,bool scan,bool profile)const{
  bool extended=mode==1||mode==2||mode==110||mode==111||mode==112||mode==120||mode==121;
  bool epoch=extended||(mode>=71&&mode<=102);
  if(x.reserve>=2&&(!extended||period||df||feedback()||x.atomic_prefill))
   throw invalid_argument("align and slack require fixed FCFS with reference or exact execution");
  if((period||df||!times.empty())&&!epoch)throw invalid_argument("policy requires 1,71..102 or auto");
  if(feedback()&&(!extended||x.atomic_prefill||period||(fair&&surge)||
      (fair&&x.chunk!=INT_MAX)||(surge&&(surge_budget<x.batch||surge_budget>(profile?4096:65536)))))
   throw invalid_argument("feedback requires one responsive policy, no epoch or atomic prefill, valid budget and exact or reference mode");
  if(once&&!period)throw invalid_argument("--once requires --epoch");
  if(!epoch)return;
  if(x.dump<0||x.dump>2)throw invalid_argument("epoch supports DUMP 0, 1, or audit 2");
#ifndef AUDIT
  if(x.dump==2)throw invalid_argument("DUMP 2 requires bin/audit8 or bin/reference8");
#endif
  if(x.batch<1||x.batch>(extended?MaxBatch:64)||x.budget<x.batch||x.budget>65536||
     (profile&&x.batch>64)||(!extended&&(!x.apc||x.reserve||x.atomic_prefill))||x.fill||x.cross||scan||x.cutoff!=INT64_MAX||x.timeout!=INT64_MAX||
     (period&&(b<x.batch||b>65536))||(profile&&b>4096))throw invalid_argument("invalid epoch, policy or engine dimensions");
  if((mode==1||mode==2)&&(x.registration!=Conf::Immediate||x.suppress))throw invalid_argument("R8 is immediate without guards");
#ifdef V8_ACCOUNT
  if(!times.empty()&&mode!=1)throw invalid_argument("accounting requires reference");
#else
  if(!times.empty())throw invalid_argument("build bin/reference8 for accounting");
#endif
 }
} policy8;
#include "observe9.hpp"
#include "mixed10.hpp"
#include "dispatch11.hpp"
struct EpochClock {
 OBS9(Flow9 flow;)
 int b0,c0;
 i64 edge;
 bool high=false;
 i64 changed=0,unblocked=0,reordered=0;
 explicit EpochClock(Conf c):b0(c.budget),c0(c.chunk),edge(policy8.period?policy8.period:INT64_MAX){}
 template<class E>bool respond(E& e){
  auto& c=e.cfg;
  int n,cut=policy8.surge?policy8.surge:max(2,b0/(policy8.fair+1)+1);
  if constexpr(requires{E::windowed;})n=e.population(cut);
  else{
   n=int(e.live.size()+e.wait.size());
   c.policy_event=n<cut?event_ns(e.next()):-1;
  }
  int budget=b0,chunk=c0;
  if(policy8.fair)chunk=n<=1?INT_MAX:max(policy8.fair,b0/n);
  else if(n>=cut){budget=policy8.surge_budget;chunk=policy8.surge_chunk;}
  if(c.budget==budget&&c.chunk==chunk)return false;
  c.budget=budget;c.chunk=chunk;
  ++changed;unblocked+=e.blocked;e.blocked=false;
  return true;
 }
 int update(i64 t,Conf& c,bool& blocked){
  if(t==edge){
   high=!high;
   c.budget=high?policy8.b:b0;c.chunk=high?policy8.c:c0;
   ++changed;unblocked+=blocked;blocked=false;
   if(policy8.once)edge=INT64_MAX;
   else edge+=policy8.period;
  }
  return int(min<i64>(INT_MAX,edge-t));
 }
 void report(ostream&o)const{
  OBS9(flow.report(o);)
  CLOCK9(meter9.report(o);)
  o<<",\"period\":"<<policy8.period<<",\"alt_b\":"<<policy8.b<<",\"alt_c\":"<<policy8.c
   <<",\"df\":"<<policy8.df<<",\"changes\":"<<changed<<",\"invalidated\":"<<unblocked
   <<",\"reorders\":"<<reordered;
 }
};
#ifdef V8_ACCOUNT
struct First8 {
 i64 initial=0,reentry=0,redo=0,busy=0,retry=0,last=-1;
 int pre=0,front=0;
};
#endif
// The oracle uses the original page pool, the V7 scalar scheduling loop
// and immediate registration. Measure misses from the actual survivor list.
struct Reference8 : Engine<Pool,Binary,OnFailure> {
 OBS9(Cuts9 cuts9;)
 using Parent=Engine<Pool,Binary,OnFailure>;
 EpochClock tick;
 i64 active=0,risk=0,cheap=0,eligible=0,zero=0,pause=0,pauser=0,cut=0,cut_width=0;
 i64 frozen=0,cut_live=0,paused_groups=0,paused_max=0;
 i64 resumed=0,paused_drop=0,paused_dec=0;
 vector<unsigned char> was;
#ifdef V8_ACCOUNT
 vector<First8> ft;
#endif
 Reference8(const Input&a,Conf c):Parent(a,c),tick(c),was(a.rows.size()){
#ifdef V8_ACCOUNT
  if(!policy8.times.empty())ft.resize(qs.size());
#endif
 }
 vector<i64> canceled;
 size_t cancels=0;
 void process_cancellations(){
  while(cancels<cfg.cancel->size()&&(*cfg.cancel)[cancels].first<=m.now){
   auto [at,j]=(*cfg.cancel)[cancels++];
   auto &r=qs[j];
   if(r.end>=0)continue; // A completion at this boundary wins.
   auto it=find(live.begin(),live.end(),j);
   if(it!=live.end()){
    live.erase(it);m.end_lease(r);pool.release(r,cfg.apc);
   }else{
    auto pending=find(wait.begin(),wait.end(),j);
    if(pending==wait.end())throw invalid_argument("cancellation before arrival or duplicate cancellation");
    wait.erase(pending);
   }
   canceled[j]=m.now;
  }
 }
 bool caught(int j)const{return qs[j].out&&qs[j].c==in.rows[j].p+qs[j].out-1;}
 void v8(ostream&o)const{
  tick.report(o);
  OBS9(cuts9.report(o);)
#define FIELD8(x) o<<",\"" #x "\":"<<x
  FIELD8(active);FIELD8(risk);FIELD8(cheap);FIELD8(eligible);FIELD8(zero);FIELD8(pause);FIELD8(pauser);
  FIELD8(cut);FIELD8(cut_width);FIELD8(cut_live);FIELD8(frozen);FIELD8(paused_groups);FIELD8(paused_max);
  FIELD8(resumed);FIELD8(paused_drop);FIELD8(paused_dec);
#undef FIELD8
 }
 void run(){

  while(true){
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   drain();
   if(cfg.cancel){if(canceled.empty())canceled.resize(qs.size(),-1);process_cancellations();if(live.empty()&&wait.empty())continue;}
   tick.update(m.steps,cfg,blocked);
   if(cfg.flow)cfg.flow->order(*this);
   if(policy8.feedback())tick.respond(*this);
   if(policy8.df){
    auto pred=[&](int j){return caught(j);};
    if(!is_partitioned(live.begin(),live.end(),pred)){
     stable_partition(live.begin(),live.end(),pred);++tick.reordered;
    }
   }
   int n=live.size(),old[MaxBatch],d=0;
   OBS9(tick.flow.start(*this);int requested[MaxBatch];i64 admit0=m.admit;)
   i64 sum=0;bool dec[MaxBatch],ok[MaxBatch];
   for(int i=0;i<n;i++){
    int j=old[i]=live[i];auto &q=qs[j];auto &a=in.rows[j];
    dec[i]=caught(j);ok[i]=dec[i]&&q.c/P>=a.shared;
    OBS9(requested[i]=min(cfg.chunk,a.p+q.out-q.c);)
    if(i<n-1){d+=!dec[i];sum+=min(cfg.chunk,a.p+q.out-q.c);}
    eligible+=ok[i];
   }
   risk+=sum>=cfg.budget;cheap+=n&&i64(d)*(cfg.chunk-1)<=cfg.budget-n;
   active+=n;
   DIAG11(diag11.active+=n;diag11.full+=n==cfg.batch;diag11.peak=max<i64>(diag11.peak,n);++diag11.width[n];)
   i64 g=m.visits,e=m.evict;
#ifdef V8_ACCOUNT
   just_admitted.clear();i64 base=m.now;
#endif
   Parent::step();
   int left=n-int(m.evict-e),s=min(left,int(m.visits-g));
   OBS9(tick.flow.end(*this);cuts9.row(m.steps,cfg,n,left,s,old,ok,requested,admit0!=m.admit);)
   if(s<left){
    assert(sum>=cfg.budget);
    zero+=left-s;++pauser;paused_max=max<i64>(paused_max,left-s);
    int l=s,h=s;
    while(l&&ok[l-1])--l;
    while(h<left&&ok[h])++h;
    if(l<s&&s<h){++cut;cut_width+=h-l;cut_live+=s-l;}
   }
   for(int i=0;i<n;i++){
    int j=old[i];
    if(i>=left){paused_drop+=was[j];was[j]=0;continue;}
    if(i<s){resumed+=was[j];was[j]=0;continue;}
    was[j]=1;pause+=ok[i];paused_dec+=dec[i];
    if(ok[i]&&(!i||!ok[i-1]))++paused_groups;
    if(ok[i]&&i&&ok[i-1])++frozen;
   }
#ifdef V8_ACCOUNT
   if(!ft.empty()){
    for(int i=left;i<n;i++){
     auto&f=ft[old[i]];f.last=base;
     if(qs[old[i]].first<0)++f.pre;
    }
    for(int j:just_admitted){
     auto &r=qs[j];auto&f=ft[j];
     if(!r.preempt)f.initial=r.hit;
     else {f.reentry+=r.hit;if(r.first<0||r.first==m.now)f.retry+=base-f.last;}
    }
    auto account=[&](int j){
     auto &r=qs[j];auto &f=ft[j];
     if(r.first<0||r.first==m.now){f.busy+=m.now-base;f.front+=r.grant;}
    };
    for(int i=0;i<s;i++)account(old[i]);
    for(int j:just_admitted)account(j);
   }
#endif
#ifdef AUDIT
   if(cfg.dump==2)audit_state(*this);
#endif
  }
#ifdef AUDIT
  if(cfg.dump==2)audit_state(*this);
#endif
#ifdef V8_ACCOUNT
  if(!ft.empty()){
   ofstream o(policy8.times);o.exceptions(ios::badbit|ios::failbit);
   o<<"id,arrival,wait,retry,busy,ttft,initial,reentry,pre_first,all_preempt,front_tokens,all_tokens\n";
   for(auto&r:qs){
    auto &f=ft[r.id];
    o<<r.id<<','<<r.ts<<','<<r.admit-r.ts<<','<<f.retry<<','<<f.busy<<','<<r.first-r.ts<<','<<f.initial<<','<<f.reentry<<','<<f.pre<<','<<r.preempt<<','<<f.front<<','<<r.computed<<'\n';
   }
  }
#endif
  assert(m.done+(cfg.flow?cfg.flow->skipped:0)+count_if(canceled.begin(),canceled.end(),[](i64 t){return t>=0;})==i64(qs.size())&&pool.freeN==cfg.cap);
 }
};

template<class PoolType,int Width,class State=Engine<PoolType,Histogram,OnFailure>>
struct ArrayEngine : HotEngine<PoolType,Histogram,OnFailure,Plain,Width,State> {
 using Parent=HotEngine<PoolType,Histogram,OnFailure,Plain,Width,State>;
 using typename Parent::Hot;
 using Parent::hot;using Parent::live;using Parent::wait;using Parent::m;
 using Parent::cfg;using Parent::qs;using Parent::pool;using Parent::next;
 using Parent::spare11;using Parent::blocked;using Parent::jump;using Parent::drain;
 using Parent::reject_query;
 static constexpr bool exact=Width>64;
 EpochClock tick;
 ArrayEngine(const Input&a,Conf c):Parent(a,c),tick(c){}
 void v8(ostream&o)const{tick.report(o);}
 bool mixed(int h){
  if constexpr(requires{State::windowed;}){
   if(!this->may_mix)return false;
   ++this->eligible;
   const bool gate=cfg.mode==121&&cfg.gate;
   if(gate&&(this->skip16>0||(spare11&&!blocked&&int(live.size())+this->calendar.count<cfg.batch&&!wait.empty()))){
    if(this->skip16>0)--this->skip16;
    ++this->omitted;
    if(cfg.audit_gate){
     int window=0;
     auto saved=m;
     if(scan11<false,true,true>(*this,h,&window)){
      ++this->missed16;this->missed_work+=window;
      auto end=m.steps+window;
      this->coalesced+=max<i64>(0,end-max(m.steps,this->miss_end));
      this->miss_end=max(end,this->miss_end);
     }
     m=saved;
    }
    return false;
   }
   auto start=cfg.audit_gate?Clock::now():Clock::time_point{};
   ++this->proposals;
   i64 before=m.steps;
   bool ok=scan11<false,true,true>(*this,h);
   if(cfg.audit_gate)(ok?this->success_ns:this->failed_ns)+=chrono::duration_cast<chrono::nanoseconds>(Clock::now()-start).count();
   if(ok){this->saved+=m.steps-before-1;this->partial+=m.steps-before<=3;}
   if(gate){
    if(ok)this->misses16=0;
    else if((this->misses16=min(18,this->misses16+1))>=4)this->skip16=this->misses16-3;
   }
   return ok;
  }
  else if constexpr(exact)return this->may_mix&&scan11<false,true,true>(*this,h);
  else return attempt11(*this,h);
 }
 void partition(){
  int first=0,n=live.size();
  while(first<n&&!hot[first].gap)++first;
  int stop=n-1;
  while(stop>first&&hot[stop].gap)--stop;
  if(stop<=first)return;
  int w=first,k=0,ids[Width]; Hot tmp[Width];
  for(int i=first;i<=stop;i++){
   if(hot[i].gap){tmp[k]=hot[i];ids[k++]=live[i];}
   else {hot[w]=hot[i];live[w++]=live[i];}
  }
  copy_n(tmp,k,hot+w);copy_n(ids,k,live.begin()+w);++tick.reordered;
 }
 bool idle()const{
  if constexpr(requires{State::windowed;})if(this->calendar.count)return false;
  return live.empty()&&wait.empty();
 }
 void run(){
  while(true){
   MARK(client);
   if(idle()){
    auto e=next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   CLOCK9(auto begin9=meter9.start();)
   PHASE(client);drain();
   if(reject_query())return;
   if(m.steps==tick.edge)spare11=false;
   int h=tick.update(m.steps,cfg,blocked);
   if constexpr(!requires{State::windowed;})if(cfg.flow)cfg.flow->order(*this);
   if(policy8.feedback()&&tick.respond(*this))spare11=false;
   if constexpr(exact)if(policy8.df)partition();
   if constexpr(requires{State::windowed;}){
    if(this->calendar.minimum&&this->calendar.advance(*this,h))continue;
   }
   PHASE(scheduler);MARK(jump);
   OBS9(i64 at=m.steps+1;)
   // Every fully paid row without a miss is a decoder. No new row
   // becomes active between steps. Paused rows leave this undecided.
   if(cfg.jump&&h>=2&&((cfg.mixed_jump&&mixed(h))||(cfg.pure_jump&&jump(h)))){
    PHASE(outside);m.observe(live.size(),pool.freeN);CLOCK9(meter9.close(begin9,m.steps,true);)OBS9(tick.flow.jump(*this,at);)continue;}
   if constexpr(!exact)if(policy8.df)partition();
   OBS9(tick.flow.start(*this);)
   PHASE(scheduler);
   if(cfg.dump)this->template step<true>();else this->template step<false>();
   PHASE(outside);
   CLOCK9(meter9.close(begin9,m.steps,false);)
   OBS9(tick.flow.end(*this);)
#ifdef AUDIT
   if(cfg.dump==2)this->snapshot();
#endif
  }
#ifdef AUDIT
  if(cfg.dump==2)audit_state(*this);
#endif
  assert(m.done+(cfg.flow?cfg.flow->skipped:0)==this->in.count()&&pool.freeN==cfg.cap);
 }
};
using Array8=ArrayEngine<FrontPool,64>;
#ifdef SPAN8
#include "grant.hpp"
#include "head.hpp"
#endif
