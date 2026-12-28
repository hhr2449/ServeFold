#pragma once
#include "kernel.hpp"

// No shared keys. Unhashed and dropped preserve the reference diagnostics,
// including the distinction between untouched slots and anonymous returns.
template<class Derived> struct PrivateBase15 {
 int freeN,unhashed;
 i64 allocs=0,dropped=0,flushes=0,deferred=0;
 static constexpr i64 visited=0,pubs=0,dups=0,released=0,peak_holds=0;
 PrivateBase15(int cap,const Input& in):freeN(cap),unhashed(cap){
  if(in.ids)throw invalid_argument("private pool requires no shared keys");
 }
 // Both objects are inline. Anon15 uses the existing fields of Req::tail.
 size_t pool_bytes()const{return 0;}
 size_t buffer_bytes()const{return 0;}
 bool absent(const Row&,const BasicReq&)const{return true;}
 void publish_to(const Row&,BasicReq&,int hi){assert(hi==0);}
 int debit(int n){
  assert(n>=0&&n<=freeN);
  freeN-=n;allocs+=n;
  int u=min(n,unhashed);
  unhashed-=u;dropped+=n-u;
  return n-u;
 }
 void advance(const Row&,BasicReq&r,int k){
  int end=r.c+k,n=pages(end)-pages(r.c);
  if(n)static_cast<Derived&>(*this).consume(n);
  r.c=end;r.grant=k;
 }
#ifdef AUDIT
 template<class Fn>void for_each_copy(Fn)const{}
 template<class Fn>void for_each_hold(const BasicReq&,Fn)const{}
#endif
};

// Only the waiting head can have an observable run. Select *before* the
// first grant. With APC this requires head-of-line reentry, no waiter
// cancellation, and demand allocation. With FCFS or decode-first, a chunk
// cap >= budget in every epoch is safe for either return policy. Otherwise
// TAIL allows fixed budget and chunk or at most two added pages per grant.
// HEAD allows at most one.
struct Private15:PrivateBase15<Private15>{
 using PrivateBase15::PrivateBase15;
 int lead=0,len=0;
#ifdef AUDIT
 int owner=-1;
#endif
 void consume(int n){
  debit(n);
  if(!len)return;
  int gap=min(n,lead);
  lead-=gap;len=max(0,len-(n-gap));
 }
 pair<int,int> probe(const Row&a,BasicReq&r)const{
  assert(len<=(a.p+r.out-1)/P);
#ifdef AUDIT
  assert(!len||owner==r.id);
#endif
  return {len,0};
 }
 void adopt(const Row&,BasicReq&r,int h){
  assert(h==len);
  freeN-=h;len=0;r.c=h*P;
 }
 void release(BasicReq&r,bool apc){
  int total=pages(r.c),full=apc?r.c/P:0;
  freeN+=total;
#ifndef TAIL_LRU
  unhashed+=total-full;
  if(len)lead+=total-full;
#endif
  if(r.end<0){
   // A victim becomes the waiting head even when it has no full pages.
   len=full;lead=freeN-full;
#ifdef AUDIT
   owner=r.id;
#endif
  }
  r.c=0;
 }
 void v3_stats(ostream&o)const{o<<",\"private_pool\":\"single\"";}
#ifdef AUDIT
 // The audit stream exposes the quotient. Discarded identities appear as U.
 template<class Fn>void for_each_free(Fn fn)const{
  for(int i=unhashed;i<freeN;++i){
   if(i>=lead&&i<lead+len)fn(-1,0,owner,lead+len-1-i);
   else fn(-1,0,INT_MAX,0);
  }
 }
#endif
};

// Strong simple baseline. Only preempted requests retain their own run.
// refs is the anonymous gap preceding a run, or the final gap on the
// sentinel. A canceled waiter can leave its run here until ordinary eviction.
struct Anon15:PrivateBase15<Anon15>{
 Node end;
 Anon15(int cap,const Input& in):PrivateBase15(cap,in){
  end.next=end.prev=&end;
 }
 static void erase(Node*b){
  b->next->prev=b->prev;b->prev->next=b->next;b->span=0;
 }
 void consume(int n){
  n=debit(n);
  while(n){
   Node*b=end.next;
   if(n<=b->refs){b->refs-=n;break;}
   assert(b!=&end);
   n-=b->refs;b->refs=0;
   if(n<b->span){b->span-=n;break;}
   n-=b->span;erase(b);
  }
 }
 pair<int,int> probe(const Row&a,TailReq&r)const{
  assert(r.tail.span<=(a.p+r.out-1)/P);
  return {r.tail.span,0};
 }
 void adopt(const Row&,TailReq&r,int h){
  if(h){
   Node*b=&r.tail;
   b->next->refs+=b->refs;
   erase(b);freeN-=h;
  }
  r.c=h*P;
 }
 void release(TailReq&r,bool apc){
  int total=pages(r.c),full=apc?r.c/P:0;
  freeN+=total;
#ifdef TAIL_LRU
  end.refs+=total-full;
#else
  unhashed+=total-full;
#endif
  if(full&&r.end<0){
   Node*b=&r.tail;
   b->span=full;b->refs=end.refs;end.refs=0;
   b->prev=end.prev;b->next=&end;
   end.prev->next=b;end.prev=b;
#ifdef AUDIT
   b->key=r.id;
#endif
  }else end.refs+=full;
  r.c=0;
 }
 void v3_stats(ostream&o)const{o<<",\"private_pool\":\"anonymous\"";}
#ifdef AUDIT
 template<class Fn>void for_each_free(Fn fn)const{
  for(Node*b=end.next;;b=b->next){
   for(int i=0;i<b->refs;++i)fn(-1,0,INT_MAX,0);
   if(b==&end)break;
   for(int i=b->span-1;i>=0;--i)fn(-1,0,b->key,i);
  }
 }
#endif
};
