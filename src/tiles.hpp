#pragma once
// Private FCFS traces only. A proposal is accepted only if the previous
// subtrace drained before the next arrival. A failed cut replays the whole
// candidate. Never cache a copied observation as a new execution.
namespace tiles {
struct Result {
 int id,out;
 i64 ts,admit,first,end,hits,preempt,computed;
 Result(const Req& q,int offset):id(q.id+offset),out(q.out),ts(q.ts),admit(q.admit),
     first(q.first),end(q.end),hits(q.hits),preempt(q.preempt),computed(q.computed){}
};
struct Piece {
 int cap,batch,chunk;
 i64 source;
 Stats m;
 vector<Result> rows;
 bool covers(const Conf& c,bool width,bool capacity)const{
  if(chunk!=c.chunk)return false;
  if(batch!=c.batch&&!(width&&m.peak_live<=c.batch&&c.batch<batch))return false;
  return cap==c.cap||(capacity&&cap<c.cap&&!m.failed&&!m.evict);
 }
};
struct Slice {
 Input part;
 int offset;
 i64 next;
 deque<Piece> cache;
 Slice(const Input& a,int begin,int end):offset(begin),
     next(end<int(a.rows.size())?a.rows[end].ts:INT64_MAX){
  part.rows.assign(a.rows.begin()+begin,a.rows.begin()+end);
  part.arrivals.resize(end-begin);
  iota(part.arrivals.begin(),part.arrivals.end(),0);
 }
};
struct Index {
 bool width,capacity;
 deque<Slice> slices;
 Index(const Input& a,bool w,bool c):width(w),capacity(c){
  int begin=0,n=a.rows.size();
  for(int i=256;i+96<n;i+=256){
   i64 largest=10000000000LL;
   int cut=0;
   for(int j=i-96;j<=i+96;++j){
    i64 gap=a.rows[j].ts-a.rows[j-1].ts;
    if(gap>largest){cut=j;largest=gap;}
   }
   if(cut){slices.emplace_back(a,begin,cut);begin=cut;}
  }
  slices.emplace_back(a,begin,n);
 }
};

struct Replay {
 const Input& input;
 Conf c;
 Index& index;
 i64 ordinal;
 vector<Result> qs;
 Stats m;
 i64 actual=0,reused=0,cross=0,rolled_back=0,physical=0;
 size_t peak_rows=0,peak_index=0,peak_pool=0;
 void observe(const Array8& e){
  peak_rows=max(peak_rows,capacity_bytes(e.qs));
  peak_index=max(peak_index,capacity_bytes(e.live)+e.peak_wait*sizeof(int));
  peak_pool=max(peak_pool,e.pool.pool_bytes()+e.pool.buffer_bytes());
 }
 ostringstream proof;
 Replay(const Input& a,Conf config,Index& ix,i64 id):input(a),c(config),index(ix),ordinal(id){
  qs.reserve(a.rows.size());
 }
 void charge(const Stats& s){
  actual+=s.done;
  physical+=s.steps-s.skipped+s.jumps;
  m.jumps+=s.jumps;m.skipped+=s.skipped;m.fill_rounds+=s.fill_rounds;
  m.fill_runs+=s.fill_runs;m.fill_visits+=s.fill_visits;m.fill_mixed+=s.fill_mixed;
 }
 void fallback(){
  ++rolled_back;
  Array8 full(input,c);
  full.run();observe(full);
  auto wasted=m;
  m=full.m;
  actual+=m.done;
  physical+=m.steps-m.skipped+m.jumps;
  m.fill_rounds+=wasted.fill_rounds;
  m.fill_runs+=wasted.fill_runs;
  m.fill_visits+=wasted.fill_visits;
  m.skipped+=wasted.skipped;m.jumps+=wasted.jumps;
  qs.clear();
  if(!m.rejected)for(auto& r:full.qs)qs.emplace_back(r,0);
 }
 void run(){
  m.failed=-1; // probes do not transfer to smaller batch limits
  for(auto& slice:index.slices){
   const Piece* piece=nullptr;
   for(auto& prior:slice.cache)if(prior.covers(c,index.width,index.capacity)){
    piece=&prior;
    break;
   }
   if(piece){
    reused+=piece->rows.size();
    if(piece->cap!=c.cap)cross+=piece->rows.size();
   }else{
    auto config=c;
    // A piece has a local N. Only global late counts justify rejecting.
    config.first_limit=config.end_limit=INT64_MAX;
    Array8 e(slice.part,config);
    e.run();observe(e);
    charge(e.m);
    if(e.m.now>slice.next){fallback();return;}
    if(slice.cache.size()==8)slice.cache.pop_front();
    auto& v=slice.cache.emplace_back(Piece{c.cap,c.batch,c.chunk,ordinal,e.m,{}});
    v.rows.reserve(e.qs.size());
    for(auto& r:e.qs)v.rows.emplace_back(r,slice.offset);
    piece=&v;
   }
   const auto& v=*piece;
   const auto& s=v.m;
   proof<<(slice.offset?",":"")<<"["<<slice.offset<<","<<v.rows.size()<<","<<v.source
        <<","<<s.peak_live<<","<<s.min_free<<","<<s.failed<<","<<s.evict<<","<<s.now<<"]";
   qs.insert(qs.end(),v.rows.begin(),v.rows.end());
   m.steps+=s.steps;m.admit+=s.admit;m.computed+=s.computed;m.done+=s.done;
   m.initial_hits+=s.initial_hits;m.hits+=s.hits;m.generated+=s.generated;
   m.client+=s.client;m.redo_tokens+=s.redo_tokens;m.reprocessed+=s.reprocessed;
   m.evict+=s.evict;m.now=s.now;
   if(c.first_limit!=INT64_MAX)
    for(auto& r:v.rows)m.misses+=r.first-r.ts>c.first_limit;
   if(m.misses>i64(input.rows.size()/10)||m.now>c.end_limit){
    m.rejected=true;return;
   }
  }
 }
};
inline void describe(ostream& o,Footprint& bytes,Replay& r){
 bytes.state=capacity_bytes(r.qs)+r.peak_rows;
 bytes.request_index=r.peak_index;
 bytes.cache=r.peak_pool;
 if(r.actual)bytes.work=sizeof(Array8);
 bytes.request_index+=sizeof(Index);
 for(const auto& slice:r.index.slices){
  bytes.input+=sizeof(Slice)+capacity_bytes(slice.part.rows)+capacity_bytes(slice.part.arrivals);
  for(const auto& part:slice.cache)bytes.state+=sizeof(Piece)+capacity_bytes(part.rows);
 }
 o<<",\"physical_iterations\":"<<r.physical<<",\"simulated_requests\":"<<r.actual
  <<",\"reused_requests\":"<<r.reused<<",\"capacity_requests\":"<<r.cross
  <<",\"rollbacks\":"<<r.rolled_back<<",\"proof\":["<<r.proof.str()<<"]"
  <<",\"initial_hits\":"<<r.m.initial_hits<<",\"reprocessed\":"<<r.m.reprocessed
  <<",\"redo_tokens\":"<<r.m.redo_tokens;
}
} // namespace tiles
