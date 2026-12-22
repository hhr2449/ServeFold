#pragma once
#include "kernel.hpp"
#include "ledger.hpp"

// D: full ordered copies. C: split a wide conflict into singleton exceptions.
// F: coalesce consecutive absent parts. G: recover ordinary pins on release.
// Leftmost slot for each static edge is stable. prev of its first part is
// the rightmost slot. Only the forward direction ends at -1.
// Opt 1 reuses successful probes. 2 continues publication from a cursor.
// 3 also joins freshly adjacent idle runs. 4/5 use eight-byte pin records
// with/without the join. All five share the slideP layout and semantics.
template<bool Simple=false,bool Recycle=false,bool Recover=false,bool Slide=false,int Opt=0>
struct Segments: Pool {
 static_assert(!Slide||(Recycle&&Simple&&!Recover));
 static_assert(!Opt||Slide);
 static constexpr bool reuse=Opt>0,cursor=Opt>=2,stitch=Opt==3||Opt==4,small=Opt>=4;
 i64 stitches=0;
 i64 grows=0,grown_pages=0,shrinks=0,shrunk_pages=0;
 void v3_stats(ostream&o)const{
  if constexpr(Opt)o<<",\"stitches\":"<<stitches<<",\"pin_size\":"<<sizeof(Token);
  if constexpr(Slide)o<<",\"grows\":"<<grows<<",\"grown_pages\":"<<grown_pages
   <<",\"shrinks\":"<<shrinks<<",\"shrunk_pages\":"<<shrunk_pages;
 }
 static constexpr bool recover=Recover;
 struct Part {int width,next,prev,base;};
 struct Pin {Node* b; int width;};
 using Token=conditional_t<small,uintptr_t,Pin>;
 struct Lease {vector<Token> pins; Pin last{}; int extra=0,cursor=0;};
 // A first copy stays first while pinned. Only a secondary copy needs
 // its own pointer, and the simple-conflict rule makes it one page wide.
 Token encode(Pin p,bool extra=false)const{
  if constexpr(!small)return p;
  else{
   static_assert(sizeof(uintptr_t)==8&&alignof(Node)>=2);
   if(extra){assert(p.width==1);return reinterpret_cast<uintptr_t>(p.b);}
   assert(p.width>0&&p.width<=32768);
   return (uintptr_t(p.b->key)<<17)|(p.width<<1)|1;
  }
 }
 Pin decode(Token x)const{
  if constexpr(!small)return x;
  else{
   if(!(x&1))return {reinterpret_cast<Node*>(x),1};
   return {keys[x>>17].first,int((x&131071)>>1)};
  }
 }
 const Input& input;
 vector<Part> parts;
 deque<Node> storage;
 vector<Node*> releasing;
 vector<int> seen,unused,available;
 vector<Lease> leases;
 i64 flushes=0,deferred=0,cuts=0,recs=0,logical_visits=0;
 i64 peak_holds=0,outstanding=0,peak_exceptions=0,exceptions=0,active_ex=0;
 i64 wide_dups=0,wide_splits=0,merged=0,reused=0,rebuilt=0,release_ns=0;
 i64 peak_parts=0;
 int roots;
 Segments(int n,const Input& in):Pool(n,0),input(in),roots(in.widths.size()){
  BOOK(book.init(roots,in.rows.size()));
  keys.resize(roots);parts.reserve(roots);
  for(int i=0;i<roots;i++)parts.push_back({in.widths[i],-1,i,i});
  peak_parts=roots;
 }
 size_t pool_bytes()const{
  return parts.capacity()*sizeof(Part)+keys.capacity()*sizeof(Chain)+storage.size()*sizeof(Node)
    +spare.capacity()*sizeof(Node*)+(seen.capacity()+unused.capacity())*sizeof(int);
 }
 size_t buffer_bytes()const{
  size_t n=leases.capacity()*sizeof(Lease)+available.capacity()*sizeof(int)+releasing.capacity()*sizeof(Node*);
  for(auto&s:leases)n+=s.pins.capacity()*sizeof(Token);
  return n;
 }
 int active_parts()const{return int(parts.size()-unused.size());}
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
 // The original left endpoint never goes away. A stale pin cannot
 // target either piece: both chains have to be empty.
 void join(int left,int right){
  assert(right>=roots&&!keys[left].first&&!keys[right].first&&parts[left].next==right);
  absorb_gap(left,right);
 }
 void absorb_gap(int left,int right){
  assert(right>=roots&&!keys[right].first&&parts[left].next==right);
  BOOK(book.death(right));
  parts[left].width+=parts[right].width;
  int next=parts[right].next;
  parts[left].next=next;
  if(next>=0)parts[next].prev=left;
  else {
   int root=parts[left].base;
   parts[root].prev=left;
  }
  unused.push_back(right);merged++;
  BOOK(book.touch(*this,left));
 }
 void coalesce(int k){
  if(keys[k].first)return;
  int t=parts[k].next;
  if(t>=0&&!keys[t].first)join(k,t);
  if(k>=roots&&!keys[parts[k].prev].first)join(parts[k].prev,k);
 }
 int split(int k,int left,[[maybe_unused]] const char* reason){
  int right=parts[k].width-left;
  assert(right>0&&left>0);
  int z;
  if(Recycle&&!unused.empty()){
   z=unused.back();unused.pop_back();reused++;
   assert(!keys[z].first&&!keys[z].last);
  }else{
   z=parts.size();parts.emplace_back();keys.emplace_back();
  }
  parts[z]={right,parts[k].next,k,parts[k].base};
  if(parts[z].next>=0)parts[parts[z].next].prev=z;
  else {
   int root=parts[k].base;
   parts[root].prev=z;
  }
  parts[k].width=left;parts[k].next=z;cuts++;
  peak_parts=max<i64>(peak_parts,active_parts());
  if(keys[k].first&&keys[k].first->dup)wide_splits++;
  for(auto b=keys[k].first;b;b=b->dup){
   if constexpr(Simple)assert(!b->dup);
   Node* c=alloc(z,b->refs);b->span=left;
   if(!b->refs){
    c->prev=b->prev;c->next=b;
    b->prev->next=c;b->prev=c;
   }else{
    c->frag=b->frag;b->frag=c;
   }
   if constexpr(Simple)break;
  }
  BOOK(book.split(*this,k,z,left,reason));
  return z;
 }
 void consume(int n,[[maybe_unused]] const Req* current=nullptr){
  PART(allocate);
  BOOK(book.begin(current,"evict"));
  assert(n>=0&&n<=freeN);allocs+=n;freeN-=n;
  int u=min(n,unhashed);unhashed-=u;n-=u;
  while(n){
   auto b=head.next;assert(b!=&head);
   // Eviction moves the boundary between the last resident run and
   // the absent suffix. No handle names an unpinned sole copy.
   if constexpr(Slide)if(b->key>=0&&n<b->span){
    int k=b->key,t=parts[k].next;
    if(t>=0&&!keys[t].first&&keys[k].first==keys[k].last){
     assert(!b->refs&&parts[k].width==b->span);
     parts[k].width-=n;parts[t].width+=n;b->span-=n;
     BOOK(book.moved(t,-n,"shrink"));
     dropped+=n;shrinks++;shrunk_pages+=n;break;
    }
   }
   if(b->key>=0&&n<b->span){split(b->key,b->span-n,"evict");b=head.next;}
   int take=min(n,b->span);n-=take;b->span-=take;dropped+=take;
   if(!b->span){
    unlink(b);
    if(b->key>=0){
     int k=b->key;evict(b);
     BOOK(book.touch(*this,k));
     if constexpr(Recycle)coalesce(k);
    }else recycle_anon(b);
   }
  }
  BOOK(book.settle(*this));
 }
 pair<int,int> probe(const Row&a,Req&r){
  BOOK(book.begin(&r,"probe"));
  probes++;
  int mx=(a.p+r.out-1)/P;
  int n=min(mx,a.shared),j=0,pinned=0;
  Lease* s=nullptr;
  if constexpr(reuse){
   if(available.empty()){available.push_back(leases.size());leases.emplace_back();}
   s=&leases[available.back()];s->pins.clear();s->cursor=0;
  }
  int i=0;
  for(auto run:a.runs){
   if(j>=n)break;
   if constexpr(cursor)s->cursor=i++;
   int end=min(n,run.end);
   for(int k=run.key;k!=-1&&j<end;k=parts[k].next){
    auto b=keys[k].first;visited++;
    BOOK(book.visit(*this,k,b));
    if(!b){assert(!r.tail.span);return {j,pinned};}
    int take=min(end-j,b->span);
    if constexpr(reuse)s->pins.push_back(encode({b,take}));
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
 static Node* endpoint(Pin p){
  while(p.width>p.b->span){p.width-=p.b->span;p.b=p.b->frag;}
  assert(p.width==p.b->span);return p.b;
 }
 bool absent(const Row&a,const Req&r)const{
  int j=r.pinned_pages;
  auto it=lower_bound(a.runs.begin(),a.runs.end(),j+1,[](Run run,int x){return run.end<x;});
  int start=it==a.runs.begin()?0:(it-1)->end;
  int k=start==j?it->key:parts[endpoint(leases[r.slot].last)->key].next;
  assert(k>=0);
  return !keys[k].first;
 }
 void acquire(const Row&a,Req&r,int hi,bool hit){
  int j=r.pinned_pages;
  if(j>=hi)return;
  [[maybe_unused]] i64 before=recs;
  BOOK(if(!hit){book.begin(&r,"publish");book.pub_search+=!cursor;});
  auto &s=leases[r.slot];
  auto it=a.runs.begin();
  if constexpr(cursor){
   it+=s.cursor;
   while(it->end<=j)++it;
  }else it=lower_bound(it,a.runs.end(),j+1,[](Run run,int offset){return run.end<offset;});
  for(;j<hi;++it){
   if constexpr(cursor)s.cursor=it-a.runs.begin();
   int k=it->key,x=it==a.runs.begin()?0:(it-1)->end;
   if(x<j)k=parts[endpoint(s.last)->key].next;
   int stop=min(it->end,hi);
   for(;j<stop&&k!=-1;k=parts[k].next){
    // A sole owner appends pages to the same unsplit, single-copy pin.
    // Publish immediately. A new reader still sees each completed page.
    if constexpr(Slide)if(!hit&&k>=roots&&!keys[k].first){
     auto b=s.last.b;
     int l=parts[k].prev;
     if(b&&b->key==l&&b->refs==1&&b->span==s.last.width&&keys[l].first==keys[l].last){
      int add=min(stop-j,parts[k].width);
      assert(decode(s.pins.back()).b==b&&decode(s.pins.back()).width==b->span);
      b->span+=add;s.last.width+=add;
      if constexpr(small)s.pins.back()=encode(s.last);
      else s.pins.back().width+=add;
      j+=add;pubs+=add;grows++;grown_pages+=add;
      if(add==parts[k].width)absorb_gap(l,k);
      else{parts[k].width-=add;parts[l].width+=add;BOOK(book.moved(k,add,"grow"));}
      break; // The gap ends at the edge boundary, or j reached hi.
     }
    }
    if(j+parts[k].width>stop)split(k,stop-j,hit?"adopt":"publish");
    Node* b=keys[k].first;
    bool extra=!hit&&b;
    if(hit){
     assert(b);
     if(!b->refs++){unlink(b);freeN-=b->span;b->frag=nullptr;}
    }else{
     if(extra){
      PART(exception);
      if(parts[k].width>1){
       wide_dups++;
       if constexpr(Simple)split(k,1,"duplicate");
      }
      dups+=parts[k].width;exceptions++;s.extra++;
      peak_exceptions=max(peak_exceptions,++active_ex);
     }
     b=alloc(k,1);pubs+=b->span;
    }
    s.last={b,b->span};
    BOOK(book.pin(*this,k,hit));
    if(!Recover||extra){
     s.pins.push_back(encode(s.last,extra));peak_holds=max(peak_holds,++outstanding);
    }
    j+=b->span;recs++;
   }
  }
  BOOK(if(!hit){book.commit(1,r.id,r.pinned_pages,j,recs-before);book.settle(*this);});
  r.pinned_pages=j;
 }
 void adopt(const Row&a,Req&r,int m){
  [[maybe_unused]] i64 before=recs;
  if(available.empty()){r.slot=leases.size();leases.emplace_back();}
  else{r.slot=available.back();available.pop_back();}
  BOOK(book.finish(true);book.open(r));
  if constexpr(reuse){
   // No writes to the pool between probe and adopt. A partial hit
   // splits only its own last part in a group. Later groups are disjoint.
   auto &s=leases[r.slot];
   for(auto token:s.pins){
    auto p=decode(token);auto b=p.b;
    if(p.width<b->span)split(b->key,p.width,"adopt");
    assert(p.width==b->span);
    BOOK(book.pin(*this,b->key,true));
    if(!b->refs++){unlink(b);freeN-=b->span;b->frag=nullptr;}
   }
   if(!s.pins.empty())s.last=decode(s.pins.back());
   recs+=s.pins.size();outstanding+=s.pins.size();
   peak_holds=max(peak_holds,outstanding);
   r.pinned_pages=min(a.shared,m);
  }else acquire(a,r,min(a.shared,m),true);
  BOOK(book.commit(0,r.id,0,r.pinned_pages,recs-before);book.settle(*this));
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
  int from=0;
  for(auto run:a.runs){
   int &owner=seen[run.key];
   if(owner>=0){
    auto &q=qs[owner];auto &b=input.rows[owner];
    if(q.eager<b.shared){
     if(min(b.shared,q.c/P)>q.pinned_pages){
      acquire(b,q,min(b.shared,q.c/P),false);flushes++;
     }
     q.eager=b.shared;
    }
    owner=-2;
   }else if(owner==-1){
    owner=-2;
    if(run.end>a.p/P&&r.eager==a.shared){
     r.eager=max(a.p/P,from);
     deferred+=a.shared-r.eager;
     owner=j;
    }
   }
   from=run.end;
  }
 }
 void advance(const Row&a,Req&r,int k){
  int end=r.c+k,more=pages(end)-pages(r.c);
  if(more)consume(more,&r);
  PART(publish);
  acquire(a,r,min(r.eager,end/P),false);
  r.grant=k;r.c=end;
 }
 void unpin(Node*b){
  assert(b&&b->refs>0);
  BOOK(book.unpin(*this,b->key));
  if(--b->refs)return;
  append(b);
  if constexpr(stitch){
   // In descending release order the deeper part must be immediately
   // before b. No live handle can name a zero-ref sole copy.
   int k=b->key,t=parts[k].next;
   if(t<0||keys[k].first!=b||b->dup)return;
   Node* c=b->prev;
   if(c==&head||c->key!=t||keys[t].first!=c||c->dup)return;
   assert(!c->refs&&parts[t].base==parts[k].base);
   unlink(c);b->span+=c->span;b->frag=nullptr;
   keys[t]={};spare.push_back(c);absorb_gap(k,t);++stitches;
  }
 }
 void release(Req&r,bool apc){
  #ifdef CHARGE
  auto tick=Clock::now();
  #endif
  auto& a=input.rows[r.id];auto&s=leases[r.slot];
  if(r.eager<a.shared)acquire(a,r,min(a.shared,r.c/P),false);
  BOOK(book.begin(&r,"release"));
  released+=r.pinned_pages;
  int uncached=apc?(r.c%P!=0):pages(r.c);
  return_unhashed(uncached);
  if(apc){
   r.tail.span=r.c/P-r.pinned_pages;
   if(r.tail.span)append(&r.tail);
   if constexpr(Recover){
    static_assert(Simple);
    if(r.pinned_pages){
     // While pinned, a first copy stays first. An extra copy
     // may have become first in the meantime: use its own pointer.
     int k=endpoint(s.last)->key;
     auto edge=lower_bound(a.runs.begin(),a.runs.end(),r.pinned_pages,
       [](Run run,int end){return run.end<end;});
     int remaining=r.pinned_pages,count=s.pins.size();
     while(true){
      auto b=keys[k].first;
      if(count&&s.pins[count-1].b->key==k)b=s.pins[--count].b;
      unpin(b);rebuilt++;remaining-=parts[k].width;
      if(k>=roots){k=parts[k].prev;continue;}
      assert(edge->key==k);
      if(edge==a.runs.begin())break;
      k=parts[(--edge)->key].prev;
     }
     assert(!remaining&&!count);
    }
   }else{
    for(auto it=s.pins.rbegin();it!=s.pins.rend();++it){
     auto [b,len]=decode(*it);
     if(len==b->span){unpin(b);continue;}
     releasing.clear();
     while(len>0){
      releasing.push_back(b);
      len-=b->span;b=b->frag;
     }
     assert(!len);
     for(auto z=releasing.rbegin();z!=releasing.rend();++z)unpin(*z);
    }
   }
  }
  BOOK(book.close();book.settle(*this));
  outstanding-=s.pins.size();active_ex-=s.extra;s.extra=0;
  s.pins.clear();s.last={};available.push_back(r.slot);
  r.slot=-1;r.c=r.pinned_pages=0;
  if constexpr(Recycle)assert(active_parts()<=roots+2*(int)storage.size());
  #ifdef CHARGE
  release_ns+=chrono::duration_cast<chrono::nanoseconds>(Clock::now()-tick).count();
  #endif
 }
};
