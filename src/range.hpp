#pragma once
#include "kernel.hpp"

// A segment is a range of consecutive prefix keys with the same ordered
// list of physical copies. Each copy has a uniform reference count.
// The free list stores the high end first. Cuts only refine a partition.
struct RangePool: Pool {
 struct Part {int width,next=-1;};
 const Input& input;
 vector<Part> parts;
 deque<Node> storage;
 vector<Node*> releasing;
 vector<int> seen;
 i64 flushes=0,deferred=0;
 i64 cuts=0,recs=0,logical_visits=0;
 RangePool(int cap,const Input& in):Pool(cap,0),input(in){
  keys.resize(in.widths.size());
  parts.reserve(keys.size());
  for(int w:in.widths)parts.push_back({w});
 }
 Node* alloc(int k,int refs){
  Node* b;
  if(spare.empty())b=&storage.emplace_back();
  else {b=spare.back();spare.pop_back();}
  *b=Node{k,refs,parts[k].width};
  auto &v=keys[k];
  if(v.last)v.last->dup=b;
  else v.first=b;
  v.last=b;return b;
 }
 int split(int k,int left){
  int right=parts[k].width-left;
  assert(right>0&&left>0);
  int z=parts.size();
  parts.push_back({right,parts[k].next});parts[k]={left,z};
  keys.emplace_back();cuts++;
  for(auto b=keys[k].first;b;b=b->dup){
   Node* c=alloc(z,b->refs);b->span=left;
   if(!b->refs){ // Queue order ... deeper, shallower ...
    c->prev=b->prev;c->next=b;
    b->prev->next=c;b->prev=c;
   }else{ // Live owners can find their original extent after later cuts.
    c->frag=b->frag;b->frag=c;
   }
  }
  return z;
 }
 void consume(int n){
  assert(n>=0&&n<=freeN);allocs+=n;freeN-=n;
  int u=min(n,unhashed);unhashed-=u;n-=u;
  while(n){
   auto b=head.next;assert(b!=&head);
   if(b->key>=0&&n<b->span){
    split(b->key,b->span-n);
    b=head.next;
   }
   int k=min(n,b->span);n-=k;b->span-=k;dropped+=k;
   if(!b->span){unlink(b);if(b->key>=0)evict(b);else recycle_anon(b);}
  }
 }
 pair<int,int> probe(const Row&a,Req&r){
  probes++;
  int mx=(a.p+r.out-1)/P;
  int n=min(mx,a.shared),j=0,pinned=0;
  for(auto run:a.runs){
   if(j>=n)break;
   for(int k=run.key;k!=-1&&j<n;k=parts[k].next){
    auto b=keys[k].first;visited++;
    if(!b){assert(!r.tail.span);return {j,pinned};}
    int take=min(n-j,b->span);
    logical_visits+=take;
    if(b->refs)pinned+=take;
    j+=take;
   }
  }
  if(r.tail.span){
   assert(j==a.shared&&j+r.tail.span<=mx);
   j+=r.tail.span;
  }
  return {j,pinned};
 }
 // Split only touched endpoints. Every successful acquisition ends
 // at a segment boundary, so the next publish starts on one.
 void acquire(const Row&a,Req&r,int hi,bool hit){
  int j=r.pinned_pages;
  if(j>=hi)return;
  auto it=lower_bound(a.runs.begin(),a.runs.end(),j+1,
    [](Run run,int offset){return run.end<offset;});
  for(;j<hi;++it){
   int k=it->key,x=it==a.runs.begin()?0:(it-1)->end;
   if(x<j){
    // The last pin can itself have been split. Follow only the
    // fragments of that pin, without restarting at the radix root.
    Node* b=r.held.back();int remaining=r.lengths.back();
    while(remaining>b->span){remaining-=b->span;b=b->frag;}
    assert(remaining==b->span);k=parts[b->key].next;x=j;
   }
   assert(x==j);
   for(;j<hi&&k!=-1;k=parts[k].next){
    if(j+parts[k].width>hi)split(k,hi-j);
    Node* b=keys[k].first;
    if(hit){
     assert(b);
     if(!b->refs++){unlink(b);freeN-=b->span;b->frag=nullptr;}
    }else{
     if(b)dups+=parts[k].width;
     b=alloc(k,1);pubs+=b->span;
    }
    r.held.push_back(b);r.lengths.push_back(b->span);
    j+=b->span;recs++;
   }
  }
  r.pinned_pages=j;
 }
 void adopt(const Row&a,Req&r,int m){
  acquire(a,r,min(a.shared,m),true);
  if(r.tail.span){unlink(&r.tail);freeN-=r.tail.span;r.tail.span=0;}
  r.c=m*P;
 }
 // Online alternative: the first issued user of a radix edge may
 // postpone its generated suffix. Before a second user enters the
 // queue, materialize the first user's already computed pages. A
 // released or preempted owner has already materialized its prefix.
 void observe(int j,vector<Req>& qs){
  if(seen.empty())seen.assign(input.widths.size(),-1);
  auto &a=input.rows[j];auto &r=qs[j];
  for(auto run:a.runs){
   int &owner=seen[run.key];
   if(owner>=0){
    auto &q=qs[owner];auto &b=input.rows[owner];
    if(q.eager<b.shared){
     if(q.c/P>q.eager){
      acquire(b,q,min(b.shared,q.c/P),false);flushes++;
     }
     q.eager=b.shared;
    }
    owner=-2;
   }else if(owner==-1){
    owner=-2;
    if(run.end>a.p/P&&r.eager==a.shared){
     r.eager=max(a.p/P,run.end-input.widths[run.key]);
     deferred+=a.shared-r.eager;
     owner=j;
    }
   }
  }
 }
 void advance(const Row&a,Req&r,int k){
  int end=r.c+k,more=pages(end)-pages(r.c);
  if(more)consume(more);
  acquire(a,r,min(r.eager,end/P),false);
  r.grant=k;r.c=end;
 }
 void release(Req&r,bool apc){
  auto& a=input.rows[r.id];
  // Publish all completed, still implicit pages before the reverse
  // release. Preemption is also a release and can be followed by reuse.
  if(r.eager<a.shared)acquire(a,r,min(a.shared,r.c/P),false);
  released+=r.pinned_pages;
  int uncached=apc?(r.c%P!=0):pages(r.c);
  return_unhashed(uncached);
  if(apc){
   r.tail.span=r.c/P-r.pinned_pages;
   if(r.tail.span)append(&r.tail);
   for(int i=int(r.held.size())-1;i>=0;--i){
    auto b=r.held[i];int len=r.lengths[i];
    if(len==b->span){if(!--b->refs)append(b);continue;}
    releasing.clear();
    while(len>0){
     releasing.push_back(b);
     len-=b->span;b=b->frag;
    }
    assert(!len);
    for(auto it=releasing.rbegin();it!=releasing.rend();++it)
     if(!--(*it)->refs)append(*it);
   }
  }
  r.held.clear();r.lengths.clear();r.c=r.pinned_pages=0;
 }
};
