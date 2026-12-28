#pragma once
#include "input16.hpp"
#include "results16.hpp"
#include "calendar16.hpp"
#include "envelope16.hpp"

// External FCFS: first probes have monotonically increasing IDs. Only
// interrupted leases and the last failed head precede the input cursor.
// live[] and retry[] hold local slot numbers, never public request IDs.
template<class Memory>
struct Window16 {
 static constexpr bool windowed=true;
 static constexpr bool shared=is_same_v<Memory,FrontPool>;
 static constexpr bool linked=is_same_v<Memory,Anon15>;
 using Request=conditional_t<shared,Req,conditional_t<linked,TailReq,BasicReq>>;
 // Anon15 links tail nodes by address. A deque keeps them stable on growth.
 using Slots=conditional_t<linked,deque<Request>,vector<Request>>;
 const Input& source;
 Flat16 flat;
 Slots qs;
 vector<int> live,vacant,retry;
 Conf cfg;
 Stats m;
 Memory pool;
 Results16 result;
 Calendar16 calendar;
 Envelope16 certificate;
 int misses16=0,skip16=0;
 i64 coalesced=0,miss_end=0;
 i64 missed16=0,missed_work=0,success_ns=0,failed_ns=0;
 i64 proposals=0,saved=0,partial=0,omitted=0,eligible=0;
 struct View {
  const Window16& w;
  struct Rows {
   const Window16& w;
   vector<Row> local;
   const Row& operator[](int j)const{
    if constexpr(shared)if(!w.source.flat_count)return w.source.rows[w.qs[j].id];
    return local[j];
   }
  } rows;
  int ids;
  int count()const{return w.source.count();}
 } in;
 bool blocked=false;
 int gap_depth=-1,gap_key=-1;
 static int edge_at(const Row& a,int pos){return Engine<>::edge_at(a,pos);}
 void watch_gap(const Row& a,const BasicReq& r,int h){
  gap_depth=h;gap_key=h<(a.p+r.out-1)/P?edge_at(a,h):-1;
 }
 int cursor=0;
 Arrival16 head{};
 // Once the control response saturates, later arrivals are invisible to
 // this decision. Keep at most cut-1 extra arrivals, not the full queue.
 deque<Arrival16> ahead;
 size_t look_peak=0;
 Arrival16 read(int i){
  if(source.flat_count)return source.resident.empty()?flat.pull():source.resident[i];
  const auto& x=source.rows[i];
  return {x.ts,x.p,x.d};
 }
 int population(int cut){
  int n=live.size()+retry.size()+calendar.count;
  cfg.policy_event=-1;
  if(n>=cut||cursor==source.count())return n;
  if(head.ts>m.now){cfg.policy_event=head.ts;return n;}
  int backlog=1+int(ahead.size());
  if(!ahead.empty()&&ahead.back().ts>m.now){
   cfg.policy_event=ahead.back().ts;
   return n+backlog-1;
  }
  while(n+backlog<cut&&backlog<source.count()-cursor){
   auto t=read(cursor+backlog);
   ahead.push_back(t);
   look_peak=max(look_peak,ahead.size());
   if(t.ts>m.now){cfg.policy_event=t.ts;break;}
   ++backlog;
  }
  return n+backlog;
 }
 void read_head(){
  if(cursor==source.count())return;
  if(ahead.empty())head=read(cursor);
  else{head=ahead.front();ahead.pop_front();}
  if(pages(head.p+head.d-1)>cfg.cap)throw invalid_argument("sequence larger than pool");
  if(cfg.atomic_prefill&&(head.p+head.d-1>cfg.budget||cfg.chunk!=INT_MAX))
   throw invalid_argument("insufficient atomic prefill budget");
 }
 pair<i64,int> next()const{
  return {head.ts,cursor<source.count()?cursor:-1};
 }
 int external_id(int slot)const{return qs[slot].id;}
 int load_slot(int id,Arrival16 item){
  int j;
  if(vacant.empty()){
   j=qs.size();qs.emplace_back();
   in.rows.local.emplace_back();
  }else{
   j=vacant.back();vacant.pop_back();
   qs[j]=Request{};
  }
  auto& r=qs[j];
  r.ts=item.ts;r.id=id;
  auto& x=in.rows.local[j];
  x.ts=item.ts;x.p=item.p;x.d=item.d;
  if constexpr(shared){
#ifdef SF_ROUTING18
   if(!source.offsets22.empty()){
    auto path=source.path22(id);
    x.runs.assign(path.runs.begin(),path.runs.end());
    x.shared=path.shared;
   }else
#endif
   if(source.direct_paths){
    flat.take(x);
   }else if(!source.terminal.empty()){
    x.runs.clear();
    for(int e=source.terminal[id];e>=0;){
     auto [above,depth,key,cut,suffix]=source.forest[e];
     if(suffix>=0)x.runs.push_back({suffix,depth});
     if(key>=0)x.runs.push_back({key,cut});
     e=above;
    }
    reverse(x.runs.begin(),x.runs.end());
    x.shared=x.runs.empty()?0:x.runs.back().end;
   }
   r.eager=in.rows[j].shared;
  }
  return j;
 }
 int make_head(){
  int j=load_slot(cursor,head);
  ++cursor;++m.client;read_head();
  return j;
 }
 struct Pending {
  Window16& w;
  bool empty()const{return w.retry.empty()&&(w.cursor==w.source.count()||w.head.ts>w.m.now);}
  int front(){
   if(w.retry.empty())w.retry.push_back(w.make_head());
   return w.retry.back();
  }
  void pop_front(){w.retry.pop_back();}
  void push_front(int j){w.retry.push_back(j);}
  size_t size()const{return w.retry.size()+(w.cursor<w.source.count()&&w.head.ts<=w.m.now);}
 } wait;
 explicit Window16(const Input& a,Conf c):source(a),flat(a),cfg(c),pool(c.cap,a),
  in{*this,{*this,{}},a.ids},wait{*this}{
  if(!a.size.empty()||c.registration!=Conf::Immediate||c.target[0]||c.cancel||c.priority)
   throw invalid_argument("stream needs an external, immediate, ordered workload");
  if(c.jump&&c.pure_jump&&c.retry!=3)
   calendar.minimum=c.calendar>=0?c.calendar:(c.mode==121?32:0);
  calendar.wheel=c.wheel;
  live.reserve(c.batch);
  read_head();
 }
 void complete(int j){
  result.log(qs[j],in.rows[j].d);
  vacant.push_back(j);
 }
 bool reject_query(){
  if(m.misses>source.count()/10||m.now>cfg.end_limit)m.rejected=true;
  return m.rejected;
 }
 size_t dynamic_bytes()const{
  size_t n=qs.size();
  if constexpr(!linked)n=qs.capacity();
  size_t paths=0;
  if constexpr(shared)for(const auto& r:in.rows.local)paths+=r.runs.capacity()*sizeof(Run);
  return paths+n*sizeof(Request)+in.rows.local.capacity()*sizeof(Row)
    +(live.capacity()+vacant.capacity()+retry.capacity())*sizeof(int);
 }
 void report16(ostream& o)const{
  result.report(o);calendar.report(o);
  if(cfg.envelope)certificate.report(o);
  o<<",\"lookahead_records\":"<<look_peak<<",\"lookahead_bytes\":"<<look_peak*sizeof(Arrival16);
  o<<",\"missed_union\":"<<coalesced;
  o<<",\"missed_mixed\":"<<missed16<<",\"missed_candidate_rounds\":"<<missed_work
   <<",\"mixed_ok_ns\":"<<success_ns<<",\"mixed_fail_ns\":"<<failed_ns;
  o<<",\"mixed_opportunities\":"<<eligible<<",\"mixed_trials\":"<<proposals
   <<",\"mixed_skips\":"<<omitted<<",\"mixed_net\":"<<saved<<",\"mixed_short\":"<<partial;
  o<<",\"state_slots\":"<<qs.size()<<",\"input_buffer_bytes\":"<<flat.bytes.capacity()
   <<",\"path_read_bytes\":"<<flat.path_bytes<<",\"input_blocks\":"<<flat.blocks<<",\"input_read_s\":"<<flat.seconds
   <<",\"resident\":"<<!source.resident.empty()<<",\"verdict\":"<<cfg.verdict
   <<",\"pass\":"<<!m.rejected;
 }
};
