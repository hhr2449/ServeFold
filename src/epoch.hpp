#pragma once
// A grant epoch changes on a logical round, never on a CPU iteration.
struct Policy8 {
 int period=0,b=0,c=0;
 bool once=false,df=false;
 string times;
 void validate(const Conf& x,int mode,bool scan,bool profile)const{
  bool epoch=mode==1||(mode>=71&&mode<=102);
  if((period||df||!times.empty())&&!epoch)throw invalid_argument("policy requires 1,71..102 or auto");
  if(once&&!period)throw invalid_argument("--once requires --epoch");
  if(!epoch)return;
  if(x.dump<0||x.dump>2)throw invalid_argument("epoch supports DUMP 0, 1, or audit 2");
#ifndef AUDIT
  if(x.dump==2)throw invalid_argument("DUMP 2 requires bin/audit8 or bin/reference8");
#endif
  if(x.batch>64||!x.apc||x.reserve||x.fill||x.cross||scan||x.cutoff!=INT64_MAX||x.timeout!=INT64_MAX||
     (period&&b<x.batch)||(profile&&b>4096))throw invalid_argument("epoch requires full APC, demand, <=64, budgets >= batch");
  if(mode==1&&(x.registration!=Conf::Immediate||x.suppress))throw invalid_argument("R8 is immediate without guards");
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
   drain();tick.update(m.steps,cfg,blocked);
   if(policy8.df){
    auto pred=[&](int j){return caught(j);};
    if(!is_partitioned(live.begin(),live.end(),pred)){
     stable_partition(live.begin(),live.end(),pred);++tick.reordered;
    }
   }
   int n=live.size(),old[64],d=0;
   OBS9(tick.flow.start(*this);int requested[64];i64 admit0=m.admit;)
   i64 sum=0;bool dec[64],ok[64];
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
  assert(m.done==i64(qs.size())&&pool.freeN==cfg.cap);
 }
};

struct Array8 : HotEngine<FrontPool,Histogram,OnFailure> {
 using Parent=HotEngine<FrontPool,Histogram,OnFailure>;
 EpochClock tick;
 Array8(const Input&a,Conf c):Parent(a,c),tick(c){}
 void v8(ostream&o)const{tick.report(o);}
 void partition(){
  int first=0,n=live.size();
  while(first<n&&!hot[first].gap)++first;
  int stop=n-1;
  while(stop>first&&hot[stop].gap)--stop;
  if(stop<=first)return;
  int w=first,k=0,ids[64]; Hot tmp[64];
  for(int i=first;i<=stop;i++){
   if(hot[i].gap){tmp[k]=hot[i];ids[k++]=live[i];}
   else {hot[w]=hot[i];live[w++]=live[i];}
  }
  copy_n(tmp,k,hot+w);copy_n(ids,k,live.begin()+w);++tick.reordered;
 }
 void run(){
  while(true){
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   CLOCK9(auto begin9=meter9.start();)
   drain();
   if(m.steps==tick.edge)spare11=false;
   int h=tick.update(m.steps,cfg,blocked);
   OBS9(i64 at=m.steps+1;)
   if(cfg.jump&&h>=2&&((cfg.mixed_jump&&attempt11(*this,h))||(cfg.pure_jump&&jump(h)))){
    m.observe(live.size(),pool.freeN);CLOCK9(meter9.close(begin9,m.steps,true);)OBS9(tick.flow.jump(*this,at);)continue;}
   if(policy8.df)partition();
   OBS9(tick.flow.start(*this);)
   if(cfg.dump)step<true>();else step<false>();
   if(m.misses>i64(qs.size()/10)||m.now>cfg.end_limit){m.rejected=true;return;}
   CLOCK9(meter9.close(begin9,m.steps,false);)
   OBS9(tick.flow.end(*this);)
#ifdef AUDIT
   if(cfg.dump==2)snapshot();
#endif
  }
#ifdef AUDIT
  if(cfg.dump==2)audit_state(*this);
#endif
  assert(m.done==i64(qs.size())&&pool.freeN==cfg.cap);
 }
};
#ifdef SPAN8
#include "grant.hpp"
#include "head.hpp"
#endif
