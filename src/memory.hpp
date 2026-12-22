#pragma once
#include "kernel.hpp"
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
struct Footprint{
 size_t input=0,index=0;
 explicit Footprint(const Input&a){
  input=sizeof(a)+a.rows.capacity()*sizeof(Row)+a.arrivals.capacity()*sizeof(int)
     +a.roots.capacity()*sizeof(vector<int>)+a.size.capacity()*sizeof(int);
  for(auto& r:a.rows){
   input+=r.after.capacity()*sizeof(Edge);
   index+=r.path.capacity()*sizeof(u32)+r.runs.capacity()*sizeof(Run);
  }
  for(auto &v:a.roots)input+=v.capacity()*sizeof(int);
  index+=a.widths.capacity()*sizeof(int)+a.merged.capacity();
  index+=(a.group_base.capacity()+a.group_end.capacity())*sizeof(int);
 }
};
template<class E>void describe(ostream&o,const Input&a,E&e){
 auto &m=e.m;
 Footprint bytes(a);
 bytes.index+=e.covers.capacity()*sizeof(typename E::Cover);
 o<<",\"vm_kib\":"<<peak_kib()<<",\"input_bytes\":"<<bytes.input<<",\"index_bytes\":"<<bytes.index
  <<",\"request_bytes\":"<<e.qs.capacity()*sizeof(e.qs.front())
  <<",\"initial_hits\":"<<m.initial_hits<<",\"reprocessed\":"<<m.reprocessed<<",\"redo_tokens\":"<<m.redo_tokens;
 if constexpr(requires{e.pool.pool_bytes();}){
  auto &p=e.pool;
  o<<",\"pool_bytes\":"<<p.pool_bytes()<<",\"buffer_bytes\":"<<p.buffer_bytes()<<",\"peak_holds\":"<<p.peak_holds;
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
