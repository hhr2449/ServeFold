#pragma once
// Private ABI for python/replay22.py. Callbacks are synchronous, output
// storage is valid for one cell only. One process runs one grid at a time.
namespace {
using Word22=std::int64_t;
using Receive22=int(*)(int,const Word22*,const Word22*);
template<class M>
void cell22(const Input& data, Conf c, const Options& opt, Direct22& cost,
            int i, Receive22 receive, Word22* rows){
 vector<Conf> cfg(1,c);
 Fleet<M> cluster(data,opt,cfg,"-");
 cluster.out.rows22=rows;
 cluster.run();
 auto& x=*cluster.actors[0];
 auto& m=x.m;
 auto& out=cluster.out;
 Word22 stats[]={
  out.done,out.delivered,m.computed-out.delivered+out.done+x.prefill_delta22,
  m.hits,m.initial_hits,m.evict,out.finish,m.steps,m.computed,m.skipped,
  cost.queries,cost.calls,cost.decode_calls,cost.pages,
  c.fees?c.fees->clipped_steps:0,c.fees?c.fees->recovery_grants:0,
  c.fees?c.fees->empty_forwards:0,cost.factor.mixed_calls,
  Word22(cost.factor.prefixes.size()),Word22(cost.by_key.size()),cost.native_calls,
  cost.memo.hits,cost.memo.fills,cost.memo.replaced,m.jumps,
  c.fees?c.fees->rounds22():0
 };
 if(receive(i,rows,stats))throw runtime_error("output rejected by caller");
}
}

#include "reuse22.hpp"

static int grid22_impl(const char* path,int n,const char* manifest,int algorithm,
                       int count,const int* triples,Direct22::Quote quote,
                       Factor22::Parts parts,Receive22 receive,const char* table=nullptr,int mode=0)try{
 if(n<1||count<1||algorithm<0||algorithm>WheelCover22||!receive)
  throw invalid_argument("invalid grid arguments");
 if(algorithm>=Wheel22&&manifest)
  throw invalid_argument("reuse22 requires the fixed stages clock");
 strong_width=32768;
 Input data;
 if(!flat16(data,path,true,true))data=Input(path,true,true);
 if(data.count()!=n||!data.size.empty())throw invalid_argument("expected external arrivals");
 for(int w:data.widths)if(w>strong_width)throw invalid_argument("path too wide");
 int need=0;
 i64 last=0;
 for(int i=0;i<n;i++){
  auto r=arrival17(data,i);
  if(r.ts<last||r.p<=0||r.d<=0||work17(r)>40960)
   throw invalid_argument("expected ordered positive Qwen lengths with context <=40960");
  last=r.ts;need=max(need,pages(work17(r)));
 }
 Direct22 rate(quote,algorithm==2);
 rate.factor.parts=parts;
 if(table){
  if(!manifest||mode<1||mode>7)throw invalid_argument("native H200 TP2 requires both table and manifest");
  rate.native=std::make_unique<Native22>(table);rate.mode=mode;
 }
 unique_ptr<Fees18> fees;
 if(manifest){
  if(!quote&&!parts&&!table)throw invalid_argument("missing estimator");
  fees=make_unique<Fees18>(manifest,"offline");
  fees->replay=true;fees->direct=&rate;
 }
 Options opt{RR,"step",0,0,{},"","-"};
 if(algorithm>=Wheel22)
  return fixed_grid22(data,opt,algorithm,need,count,triples,receive);
 vector<Word22> rows(std::size_t(n)*7);
 for(int i=0;i<count;i++){
  Conf c{};
  c.apc=c.reserve=1;c.mode=120;
  c.batch=triples[3*i];c.budget=triples[3*i+1];c.cap=triples[3*i+2];
  if(c.batch<1||c.batch>MaxBatch||c.budget<c.batch||c.budget>65536||c.cap<need)
   throw invalid_argument("invalid batch, token budget or page count");
  c.fees=fees.get();c.fixed=!fees;
  c.suppress=c.gap=c.trim=true;c.calendar=0;c.gate=false;
  c.jump=(c.fixed&&algorithm>0)||mode==5||mode==7;c.mixed_jump=c.fixed&&algorithm==2;
  if(data.ids)cell22<FrontPool>(data,c,opt,rate,i,receive,rows.data());
  else cell22<Private15>(data,c,opt,rate,i,receive,rows.data());
 }
 return 0;
}catch(const exception& e){
 fprintf(stderr,"grid22: %s\n",e.what());return 2;
}

extern "C" int sf_grid22(const char* path,int n,const char* manifest,int algorithm,
                        int count,const int* triples,Direct22::Quote quote,Receive22 receive){
 return grid22_impl(path,n,manifest,algorithm,count,triples,quote,nullptr,receive);
}

extern "C" int sf_factor22(const char* path,int n,const char* manifest,int algorithm,
                          int count,const int* triples,Factor22::Parts parts,Receive22 receive){
 if(!manifest||!parts)return 2;
 return grid22_impl(path,n,manifest,algorithm,count,triples,nullptr,parts,receive);
}

extern "C" int sf_native22(const char* path,int n,const char* manifest,int mode,
                          int count,const int* triples,const char* table,Receive22 receive){
 if(!table)return 2;
 return grid22_impl(path,n,manifest,mode==3?2:1,count,triples,nullptr,nullptr,receive,table,mode);
}
