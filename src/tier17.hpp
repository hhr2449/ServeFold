#pragma once
#include <utility>
#include "kernel.hpp"
#include "ledger.hpp"
#include "sampling.hpp"
#include "sim.hpp"
#include "memory.hpp"
#include "hot.hpp"
struct FrontPool;
#include "window16.hpp"
#include "route17.hpp"

namespace tier17 {

enum Policy { Async, Sync, Prefix };
enum Route { Least, RoundRobin, Work };
struct Instance {
 int cap,host,batch,budget,chunk,known,link;
 Policy policy;
};
struct Rate {
 i64 at,units,delta;
};

// At 1 GiB/s a KiB takes 1953125/2048 ns. A page in progress
// carries the unserved numerator across rate boundaries. Rounding
// happens at page completion only, preserving the fixed-rate model.
struct Link {
 vector<Rate> rates;
 i64 setup,work;
 i64 tail=0,busy=0,commands=0;
 size_t phase=0;
 i64 period=0,skip_ns=0,residual=0;
 void repeat(i64 ns){
  if(!ns)return;
  if(ns<=rates.back().at)throw invalid_argument("repeat_ns must exceed the final rate timestamp");
  if(rates.size()==1)return;
  period=ns;
  WideTime service=0;
  for(size_t i=0;i<rates.size();++i){
   i64 until=i+1==rates.size()?period:rates[i+1].at;
   service+=WideTime(until-rates[i].at)*rates[i].units;
  }
  // A whole period serves the same amount at any starting phase.
  // Leave at least one unit to locate completion inside the final cycle.
  i64 cycles=(work-1)/service;
  skip_ns=cycles*period;residual=work-cycles*service;
 }
 template<bool Page,class Emit>
 i64 send(i64 start,int count,Emit emit){
  ++commands;
  i64 t=time_after(start,setup);
  i64 cursor=period?t%period:t;
  if(period)phase=upper_bound(rates.begin(),rates.end(),cursor,
             [](i64 at,const Rate& r){return at<r.at;})-rates.begin()-1;
  while(count){
   i64 left=work;
   if(skip_ns){t=time_after(t,skip_ns);left=residual;}
   for(;;){
    if(period&&cursor==period){cursor=0;phase=0;}
    while(phase+1<rates.size()&&rates[phase+1].at<=cursor)++phase;
    const auto& r=rates[phase];
    i64 duration=left==work?r.delta:(left+r.units-1)/r.units;
    i64 budget=phase+1<rates.size()?rates[phase+1].at-cursor:
               (period?period-cursor:INT64_MAX);
    if(duration<=budget){
     int n=1;
     if constexpr(!Page)if(!skip_ns){
      // This first completion may straddle several rates. Subsequent
      // ones are equally spaced until the next boundary.
      n=count;
      if(budget!=INT64_MAX)n=min<i64>(n,1+(budget-duration)/r.delta);
      duration+=(n-1)*r.delta;
     }
     t=time_after(t,duration);cursor+=duration;
     emit(t,n,r.delta);count-=n;
     break;
    }
    left-=budget*r.units;
    t=time_after(t,budget);cursor+=budget;
   }
  }
  busy+=t-start;
  return tail=t;
 }
};

struct Metrics {
 i64 out_pages=0,in_pages=0,writes=0,drop_pages=0,peak_host=0;
 i64 space_ns=0,sync_ns=0,read_queue_ns=0,read_ns=0;
 i64 compute_ns=0,busy_ns=0,foreign_ns=0,pending_compute_ns=0,overlap_ns=0;
 i64 updates=0,peak_records=0;
 i64 stall()const{return space_ns+sync_ns+read_queue_ns+read_ns;}
};

struct PageRelease {
 i64 start,end;
 int count()const{return 1;}
};
struct SpanRelease {
 i64 start,end,delta;
 int n;
 int count()const{return n;}
};

// Logical admission counts promised D2H source releases. Physical
// reuse waits for the required FIFO completion. No grant observes
// the intermediate host releases during a blocking H2D command.
template<bool Page>
struct Tier {
 using Record=conditional_t<Page,PageRelease,SpanRelease>;
 int freeN;
 const Instance* spec;
 Link* link;
 i64* now;
 int id;
 ostream* trace;
 Metrics d;
 int host=0,pending=0;
 i64 tail=0;
 deque<Record> queue;
 Tier(int cap,const Input&):freeN(cap){}
 template<class... Args>void log(char kind,Args... args)const{
  if(!trace)return;
  *trace<<kind<<' '<<id<<' '<<*now;
  ((*trace<<' '<<args),...);
  *trace<<'\n';
 }
 void clear(){pending=0;queue.clear();}
 void require(){
  i64 at=0;
  while(pending>freeN){
   auto& b=queue.front();
   at=b.end;
   if constexpr(!Page){
    if(pending-b.n<freeN){
     b.n-=pending-freeN;
     b.start=at=b.end-b.delta*b.n;
     pending=freeN;
     break;
    }
   }
   pending-=b.count();
   queue.pop_front();
  }
  assert(at>*now);
  log('S',freeN,at);
  d.space_ns+=at-*now;*now=at;
 }
 // Clip each reserved write to this compute interval. A foreign
 // reservation is never counted as local DMA service.
 void compute(i64 begin){
  d.compute_ns+=*now-begin;
  d.pending_compute_ns+=max<i64>(0,min(*now,tail)-begin);
  while(pending){
   auto& b=queue.front();
   d.overlap_ns+=max<i64>(0,min(b.end,*now)-max(b.start,begin));
   if(b.end>*now){
    if constexpr(!Page){
     int remain=min<i64>(b.n,1+(b.end-*now-1)/b.delta);
     pending-=b.n-remain;b.n=remain;
    }
    break;
   }
   pending-=b.count();queue.pop_front();
  }
 }
 template<bool Write>i64 reserve(int j,int n){
  i64 start=max(link->tail,*now);
  d.foreign_ns+=start-max(tail,*now);
  i64 prior=start;
  tail=link->send<Page>(start,n,[&](i64 end,int count,i64 delta){
   ++d.updates;
   if constexpr(Write){
    if constexpr(Page)queue.push_back({prior,end});
    else queue.push_back({prior,end,delta,count});
    prior=end;
   }else host-=count;
  });
  d.busy_ns+=tail-start;
  log(Write?'W':'R',j,n,start,tail);
  return start;
 }
 void release(BasicReq& r,bool){
  int full=r.c/P;
  freeN+=pages(r.c);
  log(r.end<0?'V':'F',r.id,r.c,freeN);
  r.c=0;
  if(r.end>=0||!full)return;
  int room=spec->host-host;
  int n=spec->policy==Prefix?min(full,room):(full<=room?full:0);
  d.drop_pages+=full-n;
  if(!n)return;
  r.pinned_pages=n;
  host+=n;d.peak_host=max<i64>(d.peak_host,host);
  ++d.writes;d.out_pages+=n;
  reserve<true>(r.id,n);
  pending+=n;
  d.peak_records=max<i64>(d.peak_records,queue.size());
  if(spec->policy==Sync){
   d.sync_ns+=tail-*now;*now=tail;clear();
  }
 }
 pair<int,int> probe(const Row&,BasicReq& r)const{return {r.pinned_pages,0};}
 void adopt(const Row&,BasicReq& r,int h){
  if(!h)return;
  assert(h==r.pinned_pages&&h<=host&&h<=freeN);
  // All earlier writes finish before read start, so even a head
  // whose own write has not started can reserve its destination.
  i64 start=reserve<false>(r.id,h);
  d.read_queue_ns+=start-*now;d.read_ns+=tail-start;
  clear();*now=tail;d.in_pages+=h;freeN-=h;
  r.pinned_pages=0;r.c=h*P;
 }
 void consume(int n){
  freeN-=n;
  assert(freeN>=0);
  if(pending>freeN)require();
 }
 void advance(const Row&,BasicReq& r,int k){
  consume(pages(r.c+k)-pages(r.c));
  r.c+=k;
 }
 void publish_to(const Row&,BasicReq&,int){throw logic_error("private pages cannot publish");}
 size_t pool_bytes()const{return d.peak_records*sizeof(Record);}
 size_t buffer_bytes()const{return 0;}
};

template<bool Page>
struct Actor:HotEngine<Tier<Page>,Histogram,OnFailure,Plain,MaxBatch,Local17<Tier<Page>>> {
 using Base=HotEngine<Tier<Page>,Histogram,OnFailure,Plain,MaxBatch,Local17<Tier<Page>>>;
 using Base::m;using Base::cfg;using Base::pool;using Base::live;using Base::wait;
 Actor(const Input& input,Conf c,const Instance& spec,Link& link,int id,Output17& sink,ostream* trace)
 :Base(input,c){
  this->sink=&sink;this->owner=id;
  pool.spec=&spec;pool.link=&link;pool.now=&m.now;pool.id=id;pool.trace=trace;
 }
 bool idle()const{return live.empty()&&wait.empty();}
 void dispatch(i64 incoming){
  this->pending_count=this->pending_work=0;
  this->until=incoming;
  i64 start=m.now,stall=pool.d.stall();
  bool jumped=false;
  if(cfg.jump&&!live.empty()){
   // Discount every source still in flight. The jump never writes,
   // observes host contents, or finishes a request. Any stall would
   // violate this envelope, so hot.consume() gets only physical space.
   int hold=exchange(pool.pending,0);
   pool.freeN-=hold;
   jumped=this->jump();
   pool.freeN+=hold;
   pool.pending=hold;
  }
  if(!jumped){
   if(cfg.dump)this->template step<true>();
   else this->template step<false>();
  }
  i64 begin=start+(pool.d.stall()-stall);
  pool.compute(begin);
  assert(begin<m.now&&pool.pending<=pool.freeN);
  pool.log('E',begin,pool.freeN,pool.host,pool.pending);
 }
 void check()const{
  auto& d=pool.d;
  assert(!pool.host&&!pool.pending&&d.in_pages==d.out_pages&&pool.freeN==cfg.cap);
  assert(m.done==this->assigned&&this->qs.size()<=size_t(cfg.batch+1));
  assert(m.now==m.idle_ns+d.compute_ns+d.stall());
  assert(d.busy_ns+d.foreign_ns==d.pending_compute_ns+d.stall());
  assert(d.overlap_ns<=d.pending_compute_ns&&d.overlap_ns<=d.busy_ns);
 }
};

} // namespace tier17
