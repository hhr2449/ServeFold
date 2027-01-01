#pragma once
#include "kernel.hpp"

// Indices are the original input ordinals. Python only maps them back to JSON ids.
struct Receipt {
 struct RowLog {
  i64 submitted=-1;
  int first_hit=-1;
  vector<pair<i64,int>> entries;
  vector<i64> tokens;
  vector<uint16_t> script,output;
  void deliver(int offset,i64 end){
   if(offset!=int(output.size()))throw logic_error("Fast decoder cursor mismatch");
   output.push_back(script.at(offset));
   tokens.push_back(end);
  }
 };
 struct Span {
  i64 start;
  int length,pages;
  size_t waiting;
  vector<int> members;
 };
 bool audit,linear;
 i64 base,pre,dec,kv;
 vector<RowLog> rows;
 vector<Span> spans;
 struct Withdrawal {i64 step;int id,tokens,new_blocks;};
 vector<Withdrawal> withdrawals;
 struct Cadence {i64 step,executed,last;bool capacity;};
 Cadence cold;
 vector<Cadence> after_preemption;
 i64 issued=0;
 i64 empty_steps=0,revoked_grants=0,revoked_tokens=0;
 WideTime duration(int p,int d,i64 k)const{
  return base+WideTime(pre)*p+WideTime(dec)*d+WideTime(kv)*k;
 }
 void admit(int id,i64 at,int hit){
  auto& r=rows[id];
  if(r.first_hit<0)r.first_hit=hit;
  if(audit)r.entries.emplace_back(at,hit);
 }
 template<class T>static void array_out(const vector<T>& v){
  cout<<'[';
  for(size_t i=0;i<v.size();++i){if(i)cout<<',';cout<<v[i];}
  cout<<']';
 }
 void begin(){
  cout<<"{\"source_sha256\":\""<<SF29_SOURCE<<"\",\"audit\":"<<(audit?"true":"false");
  if(audit)cout<<",\"steps\":[";
 }
 template<class R>
 void round(i64 n,i64 at,i64 end,const vector<int>& live,const vector<R>& qs,
            int count,int p,int d,i64 k,const vector<int>& victims,bool single=false){
  if(n>1)cout<<',';
  cout<<"{\"step\":"<<n<<",\"start_ns\":"<<at<<",\"end_ns\":"<<end<<",\"grants\":[";
  bool first=true;
  for(int i=0;i<count;++i){
   int j=live[i];
   if(!single&&!qs[j].grant)continue;
   if(!first)cout<<',';
   first=false;
   cout<<'['<<j<<','<<(single?1:qs[j].grant)<<']';
  }
  cout<<']';
  if(linear)cout<<",\"price_shape\":["<<p<<','<<d<<','<<k<<']';
  cout<<",\"victims\":";
  array_out(victims);
 }
 void end_round(i64 allocated,int after_alloc,int after_finish){
  cout<<",\"new_blocks\":"<<allocated<<",\"free_after_alloc\":"<<after_alloc
      <<",\"free_after_finish\":"<<after_finish<<'}';
 }
 template<class R,class Cost>
 void merge(i64 step,i64 start,const vector<int>& live,const vector<R>& qs,int h,
            int need,size_t waiting,int free_at_start,Cost cost){
  spans.push_back({step+1,h,need,waiting,live});
  i64 k=0,now=start;
  for(int j:live)k+=qs[j].c;
  int remaining=free_at_start;
  for(int t=1;t<=h;t++){
   i64 end=time_after(start,cost(t));
   k+=live.size();
   int growth=0;
   for(int j:live){
    const auto& q=qs[j];
    rows[j].deliver(q.out+t-1,end);
    if(audit)growth+=(q.c+t-1)%P==0;
   }
   if(audit){
    remaining-=growth;
    round(step+t,now,end,live,qs,int(live.size()),0,int(live.size()),k,{},true);
    end_round(growth,remaining,remaining);
   }
   now=end;
  }
  if(audit && remaining!=free_at_start-need)throw logic_error("Fast span growth mismatch");
 }
 template<class E> void finish(const E& e,i64 kernel_ns){
  const auto& m=e.m;
  const auto& cfg=e.cfg;
  if(audit){
   cout<<"],\"withdrawals\":[";
   for(size_t i=0;i<withdrawals.size();++i){
    const auto& w=withdrawals[i];
    if(i)cout<<',';
    cout<<"{\"step\":"<<w.step<<",\"id\":"<<w.id<<",\"tokens\":"<<w.tokens
        <<",\"new_blocks\":"<<w.new_blocks<<'}';
   }
   auto state=[&](const Cadence& c,bool with_step){
    cout<<'{';
    if(with_step)cout<<"\"step\":"<<c.step<<',';
    cout<<"\"prefill_capacity_bound\":"<<(c.capacity?"true":"false");
    if(cfg.revision==0)cout<<",\"num_executed_steps\":"<<c.executed<<",\"last_prefill_step\":"<<c.last;
    cout<<'}';
   };
   cout<<"],\"cadence\":{\"start\":";
   state(cold,false);
   cout<<",\"after_preemption\":[";
   for(size_t i=0;i<after_preemption.size();++i){
    if(i)cout<<',';
    state(after_preemption[i],true);
   }
   cout<<"],\"end\":";
   state(e.cadence(),false);
   cout<<'}';
  }
  cout<<",\"fallback\":null,\"local_prefill_interval\":"<<cfg.local_interval()
      <<",\"fast_runtime\":{\"target\":\""<<cfg.revisions[cfg.revision]
      <<"\",\"single_prefill_exempt\":"<<(cfg.single_prefill_exempt()?"true":"false")
      <<",\"queue\":\""<<(cfg.by_priority?"priority_heap":"fcfs_deque")
      <<"\",\"profile\":{";
  if(linear)cout<<"\"kind\":\"linear\",\"base_ns\":"<<base<<",\"prefill_token_ns\":"<<pre
                <<",\"decode_token_ns\":"<<dec<<",\"decode_kv_ns\":"<<kv;
  else cout<<"\"kind\":\"step\",\"step_ns\":"<<base;
  cout<<"},\"config\":{\"page_size\":"<<P<<",\"pages\":"<<cfg.cap
      <<",\"max_seqs\":"<<cfg.batch<<",\"budget\":"<<cfg.budget
      <<",\"apc\":"<<(cfg.apc?"true":"false")<<",\"full_isl\":"<<(cfg.reserve?"true":"false")
      <<",\"policy\":\""<<(cfg.by_priority?"priority":"fcfs")<<"\",\"long_prefill_token_threshold\":"
      <<(cfg.chunk==INT_MAX?0:cfg.chunk)<<",\"prefill_schedule_interval\":"<<cfg.interval<<"}},\"queue_keys\":[";
  vector<int> order(rows.size());
  for(int j=0;j<int(rows.size());++j)order.at(e.qs[j].entry-1)=j;
  for(int j:order){
   auto [priority,entry]=e.queue_key(j);
   if(entry>1)cout<<',';
   cout<<'['<<j<<','<<priority<<','<<entry<<']';
  }
  cout<<']';
  cout<<",\"rows\":[";
  for(size_t j=0;j<rows.size();++j){
   const auto& q=e.qs[j];
   const auto& r=rows[j];
   if(r.tokens.size()!=r.script.size()||q.out!=int(r.tokens.size())||
      r.tokens.front()!=q.first||r.tokens.back()!=q.end||r.first_hit<0)
    throw logic_error("Fast token delivery accounting failed");
   issued+=q.out;
   if(j)cout<<',';
   cout<<"{\"id\":"<<j<<",\"arrival_ns\":"<<q.ts<<",\"submitted_ns\":"<<r.submitted
       <<",\"first_ns\":"<<q.first<<",\"finish_ns\":"<<q.end
       <<",\"hit_tokens\":"<<r.first_hit<<",\"token_ns\":";
   array_out(r.tokens);
   cout<<",\"output_ids\":";
   array_out(r.output);
   if(audit){
    if(int(r.entries.size())!=q.preempt+1)throw logic_error("Fast lost a re-entry");
    cout<<",\"computed_tokens\":"<<q.computed<<",\"admit_ns\":"<<q.admit
        <<",\"preemptions\":"<<q.preempt<<",\"cumulative_hit_tokens\":"<<q.hits
        <<",\"admission_hits\":[";
    for(size_t i=0;i<r.entries.size();++i){
     if(i)cout<<',';
     cout<<'['<<r.entries[i].first<<','<<r.entries[i].second<<']';
    }
    cout<<']';
   }
   cout<<'}';
  }
  if(issued!=m.generated)throw logic_error("Fast generated count mismatch");
  cout<<"],\"spans\":[";
  for(size_t i=0;i<spans.size();++i){
   const auto& s=spans[i];
   if(i)cout<<',';
   cout<<"{\"start\":"<<s.start<<",\"length\":"<<s.length<<",\"pages\":"<<s.pages
       <<",\"waiting\":"<<s.waiting<<",\"members\":";
   array_out(s.members);
   cout<<'}';
  }
  cout<<"],\"counters\":{\"logical_steps\":"<<m.steps<<",\"schedule_calls\":"<<m.steps-m.skipped
      <<",\"empty_steps\":"<<empty_steps<<",\"executed_steps\":"<<m.steps-empty_steps
      <<",\"held_chunks\":"<<e.held_chunks<<",\"held_heads\":"<<e.held_heads
      <<",\"revoked_grants\":"<<revoked_grants<<",\"revoked_tokens\":"<<revoked_tokens
      <<",\"covered_steps\":"<<m.skipped<<",\"macro_steps\":"<<m.jumps
      <<",\"cross_jumps\":"<<m.cross_jumps<<",\"cross_publications\":"<<m.cross_pubs
      <<",\"new_blocks\":"<<e.pool.allocs<<",\"prefix_probes\":"<<e.pool.probes
      <<",\"preemptions\":"<<m.evict<<",\"generated\":"<<issued
      <<",\"min_free\":"<<m.min_free<<",\"peak_live\":"<<m.peak_live
      <<"},\"engine_ns\":"<<kernel_ns;
  rusage usage{};
  if(getrusage(RUSAGE_SELF,&usage)!=0)throw runtime_error("Fast child accounting unavailable");
  auto us=[](timeval t){return 1000000LL*t.tv_sec+t.tv_usec;};
  cout<<",\"child_cpu_ns\":"<<1000LL*(us(usage.ru_utime)+us(usage.ru_stime))
      <<",\"child_peak_rss_kib\":"<<usage.ru_maxrss<<"}\n";
 }
};
