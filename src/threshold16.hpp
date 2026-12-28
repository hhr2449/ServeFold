#pragma once
#include "private15.hpp"

// Both pools require TAIL and strict head reentry. No waiter may be
// skipped or canceled. Instantiate before the first grant. Completed
// rows have no future private readers. No pointers into the request array.
struct TailStack16:PrivateBase15<TailStack16>{
 using PrivateBase15::PrivateBase15;
 struct Entry{int distance,full;};
 vector<Entry> stack;
 int right=0;
 size_t pool_bytes()const{return stack.capacity()*sizeof(Entry);}
 void consume(int n){
  debit(n);
  right=max(0,right-n);
  if(!right)stack.clear();
 }
 pair<int,int> probe(const Row&,BasicReq&)const{
  return {right?min(right,stack.back().full):0,0};
 }
 void adopt(const Row&,BasicReq&r,int h){
  if(right){
   right=max(0,right-stack.back().distance);
   if(right)stack.pop_back();else stack.clear();
  }
  freeN-=h;r.c=h*P;
 }
 void release(BasicReq&r,bool apc,int=0){
  freeN+=pages(r.c);
  if(apc&&r.end<0){
   stack.push_back({freeN-right,r.c/P});
   right=freeN;
  }
  r.c=0;
 }
 void v3_stats(ostream&o)const{o<<",\"private_pool\":\"tail_stack\"";}
};

// Additionally requires FCFS active order and a common chunk cap.
// A record covers a contiguous suffix returned on a shortage. cap is
// either infinite or a full-page threshold plus one residual flag.
// Coordinates are measured from a virtual origin: a FIFO allocation
// moves allocs, a successful adoption removes slots *after* every older
// live record. Thus no other record needs relabeling.
struct Threshold16:PrivateBase15<Threshold16>{
 static constexpr int infinity=INT_MAX;
 struct Block{i64 right;int cap,count;};
 vector<Block> ring;
 size_t first=0,nblocks=0;
 bool merging=false;
 const Input* source;
 Threshold16(int c,const Input& in):PrivateBase15(c,in),source(&in){}
 size_t pool_bytes()const{return ring.capacity()*sizeof(Block);}
 static int tag(int z){return 2*(z/P)+(z%P!=0);}
 Block& at(size_t i){return ring[(first+i)&(ring.size()-1)];}
 const Block& at(size_t i)const{return ring[(first+i)&(ring.size()-1)];}
 void grow(){
  vector<Block> next(ring.empty()?2:2*ring.size());
  for(size_t i=0;i<nblocks;++i)next[i]=at(i);
  first=0;ring.swap(next);
 }
 void trim(){
  if(!nblocks)return;
  if(at(nblocks-1).right<=allocs){nblocks=0;return;}
  // At most one stale record must be reclaimed per insertion.
  if(at(0).right<=allocs){++first;--nblocks;}
 }
 void consume(int n){
  debit(n);
  merging=false;
  trim();
 }
 pair<int,int> probe(const Row&a,BasicReq&r)const{
  if(!nblocks)return {0,0};
  auto &b=at(nblocks-1);
  int t=min((a.p+r.out-1)/P,b.cap/2);
  return {min(t,int(b.right-allocs)),0};
 }
 void adopt(const Row&a,BasicReq&r,int h){
  if(nblocks){
   auto &b=at(nblocks-1);
   if(!--b.count)--nblocks;
   else {
    int x=min(tag(a.p+r.out-1),b.cap);
    b.right-=(x+1)/2;
   }
   trim();
  }
  merging=false;
  freeN-=h;r.c=h*P;
 }
 void release(BasicReq&r,bool apc,int prompt){
  freeN+=pages(r.c);
  if(apc&&r.end<0){
   int z=tag(r.c),u=tag(prompt+r.out-1);
   assert(z<=u);
   i64 y=allocs+freeN;
   if(merging){
    auto &b=at(nblocks-1);
    if(z==min(u,b.cap)){
     b.right=y;++b.count;r.c=0;return;
    }
   }
   trim();
   if(nblocks==ring.size())grow();
   int cap=!merging&&z==u?infinity:z;
   at(nblocks++)={y,cap,1};
   merging=true;
  }else merging=false;
  r.c=0;
 }
 // Flat/streaming engines pass the current prompt via the overload above.
 void release(BasicReq&r,bool apc){
  release(r,apc,r.end<0&&apc?source->rows[r.id].p:0);
 }
 void v3_stats(ostream&o)const{o<<",\"private_pool\":\"threshold\"";}
};
