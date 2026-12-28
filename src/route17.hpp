#pragma once
#include "tape17.hpp"
inline Arrival16 arrival17(const Input& a,int i){
 if(a.flat_count)return a.resident[i];
 auto& x=a.rows[i];return {x.ts,x.p,x.d};
}
inline i64 work17(const Arrival16& r){return i64(r.p)+r.d-1;}

// A non-owning external cursor per instance. The inherited request slots
// and lease stack remain local. All public IDs refer to the one global input.
template<class Memory>struct Local17:Window16<Memory>{
 using W=Window16<Memory>;
 using W::qs;using W::retry;using W::m;using W::source;using W::in;
 using W::vacant;using W::cfg;
 Output17* sink=nullptr;
 Tape17 tape;
 int owner=0,stride=0,id=-1,assigned=0;
 i64 outstanding_work=0,delivered_work=0;
 i64 pending_count=0,pending_work=0;
 i64 probes=0,cycles=0;
 i64 until=-1,peak_backlog=0;
 const vector<i64>* released=nullptr;
 Arrival16 current{};
#ifdef SF_ROUTING18
 ReplayClock22 clock22;
#endif
 void set_id(int x){
  id=x;
  if(x>=0){current=arrival17(source,x);if(released)current.ts=(*released)[x];}
 }
 void attach(int i,const Arrival16& row){
  ++assigned;outstanding_work+=work17(row);tape.push(i);
  if(id<0)set_id(i);
  peak_backlog=max(peak_backlog,i64(tape.n)+i64(retry.size()));
 }
 pair<i64,int> next()const{
  // A future assigned head is a tighter bound on *local* admissions
  // than an earlier read. A newly assigned request cannot precede it.
  if(id>=0)return {current.ts,id};
  if(until>=0)return {until,0};
  return {0,-1};
 }
 int admit(){
  int j=this->load_slot(id,current);
  if(stride)set_id(id<source.count()-stride?id+stride:-1);
  else {tape.pop();set_id(tape.first);}
  ++m.client;
  return j;
 }
 struct Ready {
  Local17& s;
  bool visible()const{
   if(s.id<0)return false;
#ifdef SF_ROUTING18
   if(s.cfg.fees&&s.cfg.fees->replay)return s.clock22.reached(s.current.ts);
#endif
   return s.current.ts<=s.m.now;
  }
  bool empty()const{return s.retry.empty()&&!visible();}
  int front(){
   if(s.retry.empty())s.retry.push_back(s.admit());
   return s.retry.back();
  }
  void pop_front(){s.retry.pop_back();}
  void push_front(int j){
   s.retry.push_back(j);
   s.peak_backlog=max(s.peak_backlog,i64(s.tape.n)+i64(s.retry.size()));
  }
  size_t size()const{return s.retry.size()+visible();}
 } wait{*this};
 Local17(const Input& a,Conf c):W(a,c){}
 void complete(int j){
  auto& r=qs[j];const auto& a=in.rows[j];
  sink->emit(owner,r,a.d);
  ++pending_count;pending_work+=i64(a.p)+a.d-1;
  delivered_work+=i64(a.p)+a.d-1;
  vacant.push_back(j);
 }
 i64 unfinished(i64 t)const{return assigned-m.done+(m.now>t?pending_count:0);}
 i64 queued()const{return assigned-m.client+i64(retry.size());}
 i64 backlog(i64 t)const{return outstanding_work-delivered_work+(m.now>t?pending_work:0);}
 int resident(int i){
  if constexpr(!W::shared)return 0;
  else{
   // Routing observes reserved full pages, never an uncomputed token.
   // Releasing a lease changes pins/LRU, not the set of such keys.
#ifdef SF_ROUTING18
   const auto a=source.path22(i);
#else
   const Row& a=source.rows[i];
#endif
   int end=min(a.shared,(a.p-1)/P),k=0;
   const auto& p=this->pool;
   for(auto [g,e]:a.runs){
    if(k>=end)break;
#ifdef SF_ROUTING18
    if(p.shadow)p.shadow->read(g,p.dropped);
#endif
    ++probes;
    int want=min(end,e)-k;
    if(p.first[g]>=0){
     int n=min(want,p.groups[g].R);
     k+=n;if(n<want)break;
    }else{
     const auto& v=p.details[~p.first[g]].pages;
     for(int j=0;j<want;++j){
      if(j>=int(v.size())||!v[j].first)return k;
      ++k;
     }
    }
   }
   return k;
  }
 }
};
