#pragma once
#include "profile.hpp"
long peak_kib(){
#ifdef _WIN32
 PROCESS_MEMORY_COUNTERS m{};
 if(!GetProcessMemoryInfo(GetCurrentProcess(),&m,sizeof m))throw runtime_error("process counters");
 return m.PeakWorkingSetSize/1024;
#else
 ifstream f("/proc/self/status");
 string k;
 while(f>>k){
  if(k=="VmHWM:"){long n;f>>n;return n;}
  string rest;getline(f,rest);
 }
 return 0;
#endif
}
template<class T>size_t capacity_bytes(const vector<T>& v){return v.capacity()*sizeof(T);}
// Disjoint component capacities. Deques have no capacity API, so use the
// high-water count of owned records. Their block slack belongs to VmHWM.
struct Footprint{
 size_t input=0,index=0;
 size_t legacy_request=0,legacy_pool=0,legacy_buffer=0;
 size_t state=0,request_index=0,cache=0,calendar=0,work=0,diagnostics=0;
 size_t ranks=0,output_buffer=0,output=0;
 void inspect(const Input&a){
  input=sizeof(a)+a.resident.capacity()*sizeof(Arrival16)+a.rows.capacity()*sizeof(Row)+a.arrivals.capacity()*sizeof(int)
     +a.roots.capacity()*sizeof(vector<int>)+a.size.capacity()*sizeof(int);
  index+=a.terminal.capacity()*sizeof(int)+a.forest.capacity()*sizeof(Path16);
#ifdef SF_ROUTING18
  index+=capacity_bytes(a.offsets22)+capacity_bytes(a.runs22);
#endif
  for(auto& r:a.rows){
   input+=r.after.capacity()*sizeof(Edge);
   index+=r.path.capacity()*sizeof(u32)+r.runs.capacity()*sizeof(Run);
  }
  for(auto &v:a.roots)input+=v.capacity()*sizeof(int);
  index+=a.widths.capacity()*sizeof(int)+a.merged.capacity();
  index+=(a.group_base.capacity()+a.group_end.capacity())*sizeof(int);
 }
 template<class E> void runtime(const E& e){
  const auto& p=e.pool;
  request_index=capacity_bytes(e.live);
  work=e.m.victim_bytes;
  if constexpr(requires{E::windowed;}){
   request_index+=capacity_bytes(e.retry)+capacity_bytes(e.vacant);
   legacy_request=e.dynamic_bytes();
   state=legacy_request-request_index+e.look_peak*sizeof(Arrival16);
   state+=e.flat.peak_paths-e.flat.assigned;
   calendar=e.calendar.bytes();
   work+=capacity_bytes(e.flat.bytes)+capacity_bytes(e.flat.keys);
   ranks=e.result.rank_bytes();
   if(e.result.replay)diagnostics+=sizeof(*e.result.replay);
   output_buffer=e.result.output_bytes();
   output=e.result.bytes_written;
  }else{
   legacy_request=state=capacity_bytes(e.qs);
   request_index+=max(e.peak_wait,e.wait.size())*sizeof(int)+capacity_bytes(e.by_rank)+capacity_bytes(e.remaining);
   calendar=e.events.bytes();
   work+=capacity_bytes(e.prior)+capacity_bytes(e.successor);
   cache+=capacity_bytes(e.covers);
   if constexpr(requires{e.canceled;})state+=capacity_bytes(e.canceled);
   if constexpr(requires{e.was;})diagnostics+=capacity_bytes(e.was);
  }
  if constexpr(requires{p.pool_bytes();}){
   // pins, endpoint lists and physical block tables persist across rounds.
   legacy_pool=p.pool_bytes();legacy_buffer=p.buffer_bytes();
   cache+=legacy_pool+legacy_buffer;
  }else{
   cache+=capacity_bytes(p.keys)+capacity_bytes(p.nodes)+capacity_bytes(p.spare);
   for(const auto& r:e.qs)cache+=capacity_bytes(r.held);
  }
  if constexpr(requires{p.anonymous;})cache+=p.anonymous.size()*sizeof(Node)+capacity_bytes(p.free_anon);
 }
 void report(ostream& o,const Conf& c,size_t engine){
  size_t immutable=input+(c.profile?sizeof(*c.profile):0);
  if(c.priority)immutable+=capacity_bytes(*c.priority);
  if(c.cancel)immutable+=capacity_bytes(*c.cancel);
  if(c.flow){
   immutable+=capacity_bytes(c.flow->tools.specs);
   calendar+=capacity_bytes(c.flow->tools.tails);
   output_buffer+=capacity_bytes(c.flow->tools.results);
   immutable+=capacity_bytes(c.flow->roots);
   for(const auto& t:c.flow->tasks)immutable+=capacity_bytes(t.next);
   state+=sizeof(*c.flow)+capacity_bytes(c.flow->tasks);
   work+=c.flow->resolved_bytes;
  }
  size_t dynamic=state+request_index+cache+calendar;
  size_t stats=ranks+diagnostics;
  size_t accounted=dynamic+immutable+index+work+stats+output_buffer+engine;
  o<<",\"request_state_bytes\":"<<state<<",\"request_index_bytes\":"<<request_index
   <<",\"cache_state_bytes\":"<<cache<<",\"calendar_bytes\":"<<calendar<<",\"dynamic_bytes\":"<<dynamic
   <<",\"static_input_bytes\":"<<immutable<<",\"cache_index_bytes\":"<<index<<",\"work_buffer_bytes\":"<<work
   <<",\"rank_bytes\":"<<ranks<<",\"stats_bytes\":"<<stats<<",\"output_buffer_bytes\":"<<output_buffer
   <<",\"engine_bytes\":"<<engine<<",\"accounted_bytes\":"<<accounted<<",\"vm_kib\":"<<peak_kib()
   <<",\"source_bytes\":"<<c.source_bytes<<",\"auxiliary_bytes\":"<<c.auxiliary_bytes<<",\"output_bytes\":"<<output;
 }
};
template<class E>void describe(ostream&o,Footprint& bytes,E&e){
 auto &m=e.m;
 bytes.runtime(e);
 // Retain the old fields for historical scripts. These overlap the new
 // categories and never enter the sum a second time.
 size_t index=bytes.index;
 if constexpr(requires{E::windowed;})e.report16(o);
 else index+=capacity_bytes(e.covers);
 o<<",\"input_bytes\":"<<bytes.input<<",\"index_bytes\":"<<index
  <<",\"request_bytes\":"<<bytes.legacy_request
  <<",\"initial_hits\":"<<m.initial_hits<<",\"reprocessed\":"<<m.reprocessed<<",\"redo_tokens\":"<<m.redo_tokens;
 if constexpr(requires{e.pool.pool_bytes();}){
  auto &p=e.pool;
  o<<",\"pool_bytes\":"<<bytes.legacy_pool<<",\"buffer_bytes\":"<<bytes.legacy_buffer<<",\"peak_holds\":"<<p.peak_holds;
  if constexpr(requires{p.precuts;})o<<",\"precuts\":"<<p.precuts<<",\"restored\":"<<p.restored;
#ifdef TAIL_LRU
  if constexpr(requires{p.anonymous;})o<<",\"anon_bytes\":"<<(p.anonymous.size()*sizeof(Node)+p.free_anon.capacity()*sizeof(Node*));
#endif
  if constexpr(requires{p.wide_dups;}){
   o<<",\"peak_parts\":"<<p.peak_parts<<",\"parts_end\":"<<p.active_parts()<<",\"slots\":"<<p.parts.size()
    <<",\"peak_exceptions\":"<<p.peak_exceptions<<",\"exceptions\":"<<p.exceptions
    <<",\"wide_dups\":"<<p.wide_dups<<",\"wide_splits\":"<<p.wide_splits
    <<",\"merged\":"<<p.merged<<",\"reused\":"<<p.reused<<",\"rebuilt\":"<<p.rebuilt
    <<",\"release_ns\":"<<p.release_ns;
   if(!m.rejected)assert(p.outstanding==0&&p.active_ex==0);
  }
 }
}
