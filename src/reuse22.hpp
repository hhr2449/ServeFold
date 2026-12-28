#pragma once
#include <memory>

// Private extension of the A06 grid ABI. All five modes are single-pool,
// fixed stages, HEAD, P16, reserve=1 and exogenous arrivals only.
namespace {
enum FixedMode22 { Wheel22=3, Width22, Budget22, Cover22, WheelCover22 };

struct FixedPoint22 {int batch,budget,cap;};

struct FixedProof22 {
 int source;
 FixedPoint22 from;
 int peak_live,budget_floor,cap_limit;
 Word22 logical[10];
 Word22 failed,dropped,paid,revoked,shadow_reads,shadow_updates;
 bool allows(FixedPoint22 to)const{
  return peak_live<=to.batch&&to.batch<=from.batch
      &&budget_floor<=to.budget&&to.budget<=from.budget
      &&from.cap<=to.cap&&to.cap<=cap_limit;
 }
};

template<class M>
FixedProof22 fixed_cell22(const Input& data,const Options& opt,FixedPoint22 p,
                          int mode,int i,Word22* rows){
 const bool wheel=mode==Wheel22||mode==WheelCover22;
 const bool budget=mode>=Budget22;
 const bool cover=mode>=Cover22;
 Conf c{};
 c.apc=c.reserve=1;c.mode=120;
 c.batch=p.batch;c.budget=p.budget;c.cap=p.cap;c.fixed=true;
 c.suppress=c.gap=c.trim=true;c.gate=false;
 c.jump=true;c.mixed_jump=false;c.calendar=wheel?1:0;c.wheel=wheel;
 c.envelope=budget;
 vector<Conf> cfg(1,c);
 Shadow18 sh;
 Fleet<M> cluster(data,opt,cfg,"-");
 auto& x=*cluster.actors[0];
 if constexpr(Local17<M>::shared)if(cover){
  sh.last.resize(data.widths.size());
  x.pool.shadow=&sh;
 }
 cluster.out.rows22=rows;
 cluster.run();
 auto& m=x.m;
 auto& out=cluster.out;
 // A failed pure-decode attempt can evict itself without consuming its
 // token. In that case the paid maximum alone may be one short.
 int floor=budget?min(c.budget,x.certificate.q+int(m.evict!=0)):c.budget;
 int limit=c.cap;
 if(cover&&!m.failed&&!m.evict){
  if constexpr(Local17<M>::shared)
   limit=int(min<i64>(INT_MAX,i64(c.cap)+sh.bound));
  else limit=INT_MAX;
 }
 return {i,p,max(1,m.peak_live),floor,limit,
         {out.done,out.delivered,m.computed-out.delivered+out.done+x.prefill_delta22,
          m.hits,m.initial_hits,m.evict,out.finish,m.steps,m.computed,m.skipped},
         m.failed,x.pool.dropped,x.calendar.paid,x.calendar.revoked,sh.reads,sh.updates};
}

struct FixedSaved22 {
 FixedProof22 proof;
 int next;
 unique_ptr<Word22[]> rows;
};

static int fixed_grid22(const Input& data,const Options& opt,int mode,int need,
                        int count,const int* triples,Receive22 receive){
 vector<FixedPoint22> grid;
 grid.reserve(count);
 for(int i=0;i<count;++i){
  auto v=triples+size_t(i)*3;
  if(v[0]<1||v[0]>MaxBatch||v[1]<v[0]||v[1]>65536||v[2]<need)
   throw invalid_argument("invalid batch, token budget or page count");
  grid.push_back({v[0],v[1],v[2]});
 }
 const auto words=size_t(data.count())*7;
 const auto bytes=words*sizeof(Word22);
 // Reserve one working array and one synchronous Python copy before
 // budgeting source arrays. Oversize cells still execute individually.
 const size_t buffers=(size_t(60)<<20)/bytes;
 const size_t maximum=mode==Wheel22||buffers<3?0:buffers-2;
 vector<FixedSaved22> saved;
 unique_ptr<Word22[]> fresh;
 Word22 physical=0,peak_bytes=0,evictions=0;
 auto next_use=[&](const FixedProof22& proof,int i){
  for(++i;i<count;++i)if(proof.allows(grid[i]))break;
  return i;
 };
 auto deliver=[&](int i,const FixedProof22& p,const Word22* rows){
  bool ran=i==p.source;
  physical+=ran;
  auto& m=p.logical;
  Word22 counters[]={
   m[0],m[1],m[2],m[3],m[4],m[5],m[6],m[7],m[8],m[9],
   0,0,0,0,0,0,0, // no FPM queries or FPM-only diagnostics
   p.source,p.peak_live,p.budget_floor,p.cap_limit,
   ran?m[7]:0,ran?m[9]:0,physical,i+1-physical,peak_bytes,evictions,
   p.failed,p.dropped,p.paid,p.revoked,p.shadow_reads,p.shadow_updates
  };
  if(receive(i,rows,counters))throw runtime_error("output rejected by caller");
 };
 for(int i=0;i<count;++i){
  bool hit=false;
  for(auto& s:saved)if(s.next==i){
   if(!hit){deliver(i,s.proof,s.rows.get());hit=true;}
   s.next=next_use(s.proof,i);
  }
  if(hit){
   saved.erase(remove_if(saved.begin(),saved.end(),
     [count](const FixedSaved22& s){return s.next==count;}),saved.end());
   continue;
  }
  if(!fresh)fresh.reset(new Word22[words]());
  auto p=data.ids?fixed_cell22<FrontPool>(data,opt,grid[i],mode,i,fresh.get())
                 :fixed_cell22<Private15>(data,opt,grid[i],mode,i,fresh.get());
  deliver(i,p,fresh.get());
  if(!maximum)continue;
  int next=next_use(p,i);
  if(next==count)continue;
  if(saved.size()<maximum){
   saved.push_back({p,next,move(fresh)});
   peak_bytes=max(peak_bytes,Word22(saved.size()*bytes));
  }else{
   // Only the declared grid and completed proofs inform cache retention.
   auto farthest=max_element(saved.begin(),saved.end(),
     [](const FixedSaved22& l,const FixedSaved22& r){return l.next<r.next;});
   ++evictions;
   if(farthest->next<=next)continue;
   farthest->proof=p;farthest->next=next;fresh.swap(farthest->rows);
  }
 }
 return 0;
}
}
