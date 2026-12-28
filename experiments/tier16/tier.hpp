#pragma once
#include "../../src/kernel.hpp"
#include "../../src/sampling.hpp"
#include "../../src/sim.hpp"

namespace tier16 {

enum Track { Page, Span, Reverse };
enum Policy { Sync, Async, Prefix, Profit };
enum Route { One, RoundRobin, Least, Separate };

struct Options {
 int host;
 i64 delta;
 Policy policy;
 Route route;
 bool shared()const{return route==RoundRobin||route==Least;}
 static constexpr i64 setup=5000;
};

struct Bus { i64 end=0; };
struct Meter {
 i64 out=0,in=0,writes=0,drop=0;
 i64 space=0,sync=0,readq=0,read=0,busy=0;
 i64 compute=0,overlap=0,foreign=0;
 i64 updates=0,scanned=0,peak_records=0;
 int peak_host=0;
 i64 stall()const{return space+sync+readq+read;}
};
struct Burst { i64 end; int n; };
struct NoQueue {};

// freeN is the logical admission budget, including future write releases.
// Every physical debit independently waits for enough source releases.
// A preempted private request lends pinned_pages to its host reservation.
// The shared-link reverse index also uses ready after its arrival was drained.
template<Track track>
struct Tier {
 int freeN;
 const Options* opt;
 Bus* bus;
 i64* time;
 const deque<int>* waiting;
 const vector<Req>* rows;
 int id;
 ostream* trace;
 Meter m;
 int host=0,upper=0;
 i64 tail=0;
 using Queue=conditional_t<track==Reverse,NoQueue,
             conditional_t<track==Span,deque<Burst>,deque<i64>>>;
 [[no_unique_address]] Queue queue;
 Tier(int cap,const Input&):freeN(cap){}
 template<class... Args> void log(const char* kind,Args... a)const{
  if(trace){
   *trace<<kind<<' '<<id<<' '<<*time;
   ((*trace<<' '<<a),...);
   *trace<<'\n';
  }
 }
 void forget(){
  upper=0;
  if constexpr(track!=Reverse)queue.clear();
 }
 // The suffix of at most upper most recent page writes contains all
 // outstanding releases. Some may already have completed.
 int bound(){
  if(upper&&tail<=*time)forget();
  return upper;
 }
 void record(Req& r,int n,i64 start){
  upper+=n;
  if constexpr(track==Reverse){
   if(opt->shared())r.ready=tail;
   ++m.updates;
  }else{
   if constexpr(track==Page){
    i64 t=start+Options::setup;
    for(int i=0;i<n;i++)queue.push_back(t+=opt->delta);
    m.updates+=n;
   }else{
    queue.push_back({tail,n});
    ++m.updates;
   }
   m.peak_records=max(m.peak_records,i64(queue.size()));
  }
 }
 // At most left pages may remain in flight. The newest left pages
 // are irrelevant. We need the (left+1)-st newest completion.
 void require(int left){
  assert(left>=0);
  if(bound()<=left)return;
  i64 at=0;
  if constexpr(track==Page){
   while(upper>left){
    at=queue.front();queue.pop_front();--upper;
   }
  }else if constexpr(track==Span){
   while(upper>left){
    auto& b=queue.front();
    int k=min(upper-left,b.n);
    upper-=k;b.n-=k;
    at=b.end-opt->delta*b.n;
    if(!b.n)queue.pop_front();
   }
  }else{
   i64 end=tail;
   int skip=left;
   for(int j:*waiting){
    ++m.scanned;
    const auto& r=(*rows)[j];
    int n=r.pinned_pages;
    if(!n)continue;
    if(skip<n){
     at=(opt->shared()?r.ready:end)-skip*opt->delta;
     break;
    }
    skip-=n;
    end-=Options::setup+n*opt->delta;
   }
   assert(at>0);
   upper=left;
  }
  if(at>*time){
   log("S",left,at);
   m.space+=at-*time;*time=at;
  }
 }
 i64 reserve(const char* dir,int j,int n){
  i64 t=max(bus->end,*time);
  if(t>max(tail,*time))m.foreign+=t-max(tail,*time);
  i64 cost=Options::setup+opt->delta*n;
  bus->end=tail=t+cost;
  m.busy+=cost;
  log(dir,j,n,t,tail);
  return t;
 }
 void release(Req& r,bool){
  int full=r.c/P;
  freeN+=pages(r.c);
  log(r.end<0?"V":"F",r.id,r.c,freeN);
  r.c=0;
  if(r.end>=0||!full)return;
  int room=opt->host-host;
  int n=opt->policy==Prefix?min(full,room):(full<=room?full:0);
  if(opt->policy==Profit&&n){
   i64 k=i64(n)*P;
   if(2*(Options::setup+n*opt->delta)>=40000*k+k*(k+1)/2)n=0;
  }
  m.drop+=full-n;
  if(!n)return;
  bound();
  r.pinned_pages=n;
  host+=n;m.peak_host=max(m.peak_host,host);
  ++m.writes;m.out+=n;
  i64 start=reserve("W",r.id,n);
  record(r,n,start);
  if(opt->policy==Sync){
   m.sync+=tail-*time;*time=tail;forget();
  }
 }
 pair<int,int> probe(const Row&,Req& r)const{return {r.pinned_pages,0};}
 void adopt(const Row&,Req& r,int h){
  if(!h)return;
  assert(h==r.pinned_pages&&h<=host&&h<=freeN);
  // This row has already been popped. Its read is ordered after all
  // outstanding writes, so no intermediate release can be queried.
  i64 start=reserve("R",r.id,h);
  m.readq+=start-*time;
  m.read+=tail-start;
  forget();
  if constexpr(track==Page){
   *time=start+Options::setup;
   for(int i=0;i<h;i++){
    *time+=opt->delta;
    --host;
   }
   m.updates+=h;
  }else{
   *time=tail;host-=h;++m.updates;
  }
  assert(*time==tail);
  m.in+=h;freeN-=h;
  r.pinned_pages=0;r.c=h*P;
 }
 void advance(const Row&,Req& r,int k){
  int n=pages(r.c+k)-pages(r.c);
  if(n){freeN-=n;require(freeN);}
  r.c+=k;r.grant=k;
  log("G",r.id,k,r.c,r.hit,freeN);
 }
 // Only Engine::jump calls consume. Its temporary debit excludes
 // all possible pending writes and therefore never needs a stall.
 void consume(int n){freeN-=n;assert(freeN>=0);}
};

template<Track track>
struct Actor:Engine<Tier<track>,Histogram,OnFailure> {
 using Base=Engine<Tier<track>,Histogram,OnFailure>;
 using Base::m;using Base::pool;using Base::wait;using Base::live;using Base::cfg;
 i64 assigned=0,previous_done=0;
 Actor(const Input& input,Conf c,const Options& opt,Bus& bus,int id,ostream* trace)
  :Base(input,c){
  pool.opt=&opt;pool.bus=&bus;pool.id=id;pool.time=&m.now;pool.trace=trace;
  pool.waiting=&wait;pool.rows=&this->qs;
 }
 bool idle()const{return live.empty()&&wait.empty();}
 i64 outstanding(i64 t)const{return assigned-(m.now<=t?m.done:previous_done);}
 void dispatch(i64 incoming=INT64_MAX){
  previous_done=m.done;
  i64 start=m.now,stall=pool.m.stall();
  bool jumped=false;
  if(cfg.jump&&!live.empty()){
   int hold=pool.bound();
   pool.freeN-=hold;
   if(wait.empty()&&live.size()<size_t(cfg.batch))cfg.timeout=incoming;
   jumped=this->jump();
   cfg.timeout=INT64_MAX;
   pool.freeN+=hold;
  }
  if(!jumped)this->step();
  i64 compute_start=start+pool.m.stall()-stall;
  assert(compute_start<m.now&&pool.upper<=pool.freeN);
  pool.m.compute+=m.now-compute_start;
  pool.m.overlap+=max<i64>(0,min(m.now,pool.tail)-compute_start);
  pool.log("E",compute_start,pool.freeN,pool.host);
 }
 void check()const{
  auto& s=pool.m;
  assert(!pool.host&&s.in==s.out&&pool.freeN==cfg.cap&&m.done==assigned);
  assert(m.now==s.compute+m.idle_ns+s.stall());
  assert(pool.opt->shared()||s.overlap+s.stall()==s.busy);
 }
};

} // namespace tier16
