#pragma once
#include <bit>
// A memory cap for exact nearest ranks when replay is permitted.
// The first partition uses exponent plus seven leading fraction bits.
// Later partitions cut the surviving range by 13 bits per pass.
struct RadixRank16 {
 struct Bin {i64 lo=INT64_MAX,hi=-1; int n=0;};
 static constexpr int bins=8192,limit=32768;
 vector<Bin> hist;
 vector<i64> values;
 i64 lo=0,hi=INT64_MAX,answer=-1;
 int k,shift=-1;
 bool small=false;

 void prepare(int n){
  small=n<=limit;
  if(small){values.reserve(n);return;}
  hist.assign(bins,Bin{});
 }
 void start(int n){k=n/10+1;prepare(n);}
 void add(i64 x){
  if(answer>=0||x<lo||x>hi)return;
  if(small){values.push_back(x);return;}
  int j;
  if(shift<0){
   int s=max(0,int(bit_width(uint64_t(x)))-8);
   j=(s<<7)+int(x>>s);
  }else j=int((x-lo)>>shift);
  auto& b=hist[j];
  ++b.n;b.lo=min(b.lo,x);b.hi=max(b.hi,x);
 }
 void select(){
  if(answer>=0)return;
  if(small){
   auto p=values.begin()+k-1;
   nth_element(values.begin(),p,values.end(),greater<i64>());
   answer=*p;return;
  }
  for(int i=bins;i-->0;){
   auto b=hist[i];
   if(k>b.n){k-=b.n;continue;}
   lo=b.lo;hi=b.hi;
   if(lo==hi||k==1||k==b.n)answer=k==b.n?lo:hi;
   else{
    shift=max(0,int(bit_width(uint64_t(hi-lo)))-13);
    prepare(b.n);
   }
   return;
  }
  throw logic_error("rank changed during replay");
 }
 size_t bytes()const{return hist.capacity()*sizeof(Bin)+values.capacity()*sizeof(i64);}
};
struct RankReplay16 {
 RadixRank16 ttft,e2e;
 int passes=0;
 i64 blocks=0;
 double input_s=0;
 void start(int n){ttft.start(n);e2e.start(n);}
 bool refine(){
  ++passes;
  ttft.select();e2e.select();
  return ttft.answer<0||e2e.answer<0;
 }
};
