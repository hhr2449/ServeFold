#pragma once
#include "radix16.hpp"
// For nearest rank 90%, retain k=1+floor(N/10) largest latencies.
// Once k retained values are >= the pivot, <= pivot cannot change
// the requested order statistic. Discard only after an exact selection.
struct Rank16 {
 vector<i64> v;
 int k=0;
 i64 pivot=-1,merges=0;
 void start(int n,bool full){
  k=n/10+1;
  v.reserve(full?n:min(n,2*k));
 }
 i64 prune(){
  auto p=v.begin()+k-1;
  nth_element(v.begin(),p,v.end(),greater<i64>());
  pivot=*p;v.resize(k);++merges;
  return pivot;
 }
 void add(i64 x){
  if(x<=pivot)return;
  if(v.size()==v.capacity())prune();
  v.push_back(x);
 }
 size_t bytes()const{return v.capacity()*sizeof(i64);}
};

struct Results16 {
 Rank16 ttft,e2e,wait;
 RankReplay16* replay=nullptr;
 i64 first=INT64_MAX,last=-1,finish=-1,delivered=0;
 bool verdict=false,detail=false;
 double write_s=0;
 size_t bytes_written=0,peak_pending=0;
 vector<pair<i64,int>> tpot;
 struct Done {i64 send,admit,first,finish,hits,work;int preempt,d;};
 deque<Done> pending;
 int base=0;
 ofstream out;
 string buffer;
 void start(int n,Conf c,const string& path,RankReplay16* rr=nullptr){
  if(rr){
   if(c.dump||path!="-"||c.verdict||c.full_rank||c.first_limit!=INT64_MAX||c.end_limit!=INT64_MAX)
    throw invalid_argument("rank replay requires full aggregate output");
   replay=rr;return;
  }
  detail=path!="-";verdict=c.verdict;
  if(verdict){
   if(detail)
    throw invalid_argument("verdict requires no request file");
   return;
  }
  ttft.start(n,c.full_rank);e2e.start(n,c.full_rank);
  if(detail){
   wait.start(n,c.full_rank);
   out.exceptions(ios::badbit|ios::failbit);
   out.open(path,ios::binary);
   buffer.reserve(1<<17);
   buffer="id,send,admit,first,finish,hit,preempt,computed\n";
  }
 }
 void flush(){
  SAMPLE_SCOPE(writing);
  auto begin=Clock::now();
  out.write(buffer.data(),buffer.size());bytes_written+=buffer.size();buffer.clear();
  write_s+=chrono::duration<double>(Clock::now()-begin).count();
 }
 void line(const Done& r){
  auto field=[&](i64 n,char sep=','){
   char raw[32];auto p=to_chars(raw,raw+sizeof raw,n).ptr;
   buffer.append(raw,p);buffer+=sep;
  };
  field(base++);field(r.send);field(r.admit);field(r.first);field(r.finish);
  field(r.hits);field(r.preempt);field(r.work,'\n');
  if(r.d>1)tpot.emplace_back(r.finish-r.first,r.d-1);
  if(buffer.size()>=1<<16)flush();
 }
 void log(const BasicReq& r,int d){
  SAMPLE_SCOPE(rank);
  first=min(first,r.ts);last=max(last,r.ts);finish=r.end;delivered+=d;
  if(verdict)return;
  if(replay){
   replay->ttft.add(r.first-r.ts);replay->e2e.add(r.end-r.ts);return;
  }
  ttft.add(r.first-r.ts);e2e.add(r.end-r.ts);
  if(!detail)return;
  wait.add(r.admit-r.ts);
  MARK(writing);
  Done row{r.ts,r.admit,r.first,r.end,r.hits,r.computed,r.preempt,d};
  if(r.id==base&&pending.empty()){line(row);return;}
  size_t j=r.id-base;
  if(j>=pending.size()){
   pending.resize(j+1,Done{0,0,0,-1,0,0,0,0});
   peak_pending=max(peak_pending,pending.size());
  }
  pending[j]=row;
  while(!pending.empty()&&pending.front().finish>=0){
   line(pending.front());pending.pop_front();
  }
 }
 template<class S>void collect(S& score){
  score.first_send=first;score.last_send=last;score.last_finish=finish;score.delivered=delivered;
  if(verdict)return;
  if(replay){score.p90=replay->ttft.answer;score.late=replay->e2e.answer;return;}
  score.p90=ttft.prune();score.late=e2e.prune();
  if(!detail)return;
  assert(pending.empty());
  flush();out.close();
  score.queue=wait.prune();
  if(!tpot.empty()){
   auto p=tpot.begin()+(tpot.size()*9-1)/10;
   nth_element(tpot.begin(),p,tpot.end(),[](auto a,auto b){
    return __int128(a.first)*b.second<__int128(b.first)*a.second;
   });
   score.tpot_sum=p->first;score.tpot_count=p->second;
  }
 }
 size_t rank_bytes()const{
  size_t bounded=replay?replay->ttft.bytes()+replay->e2e.bytes():0;
  return bounded+ttft.bytes()+e2e.bytes()+wait.bytes()+tpot.capacity()*sizeof(tpot[0]);
 }
 size_t output_bytes()const{
  // The empty string's small buffer is already in sizeof(engine).
  return detail?buffer.capacity()+peak_pending*sizeof(Done):0;
 }
 void report(ostream& o)const{
  o<<",\"rank_passes\":"<<(replay?replay->passes:1)
   <<",\"pending_peak\":"<<peak_pending<<",\"file_write_s\":"<<write_s
   <<",\"rank_selections\":"<<ttft.merges+e2e.merges+wait.merges;
 }
};
