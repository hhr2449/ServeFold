#pragma once
#include "strong.hpp"
#include "../src/ledger.hpp"

// Exact path-prefix representation. On a single-copy path the union of
// live holds is [0,H), all residents are [0,R). Only H and R are needed
// for a probe. A list of live endpoints reconstructs the reference counts.
// A prefix may end at a branch in a heavy path, not just at its last page.
template<bool Redo=false>
struct FrontPoolT: StrongPool<true>{
 using Base=StrongPool<true>;
 struct State {int R=0,H=0,list=0;};
 struct End {int g,len,prev,next;};
#ifndef SF_ROUTING18
 vector<State> groups;
#else
 Directory18<State> groups;
 PageWatch18* watch=nullptr;
 Shadow18* shadow=nullptr;
 int worker=0;
#endif
 vector<End> ends{{}};
 int vacant=0;
 i64 blocks=0,thaws=0,scans=0,materialized=0,active_hits=0;
 i64 retired_pages=0,appended_to_gap=0,joined_gaps=0;
 FrontPoolT(int cap,const Input& in):Base(cap,in),groups(in.widths.size()){
  BOOK(book.init(0,in.rows.size()));
  if(block!=16384&&block!=32768&&block!=65536)throw invalid_argument("endpoint method requires --width=16384, 32768 or 65536");
#ifndef SF_ROUTING18
  for(int w:in.widths)if(w>block)throw invalid_argument("path too wide");
#endif
  vector<int>().swap(offset);
 }
#ifdef SF_ROUTING18
 size_t pool_bytes()const{return Base::pool_bytes()+groups.bytes();}
#else
 size_t pool_bytes()const{return Base::pool_bytes()+sizeof(State)*groups.capacity();}
#endif
 size_t buffer_bytes()const{return Base::buffer_bytes()+sizeof(End)*ends.capacity();}
 void v3_stats(ostream&o)const{
  Base::v3_stats(o);
  o<<",\"lru_pieces\":"<<blocks<<",\"repin_pieces\":"<<thaws<<",\"end_scans\":"<<scans
   <<",\"materialized\":"<<materialized<<",\"active_hit_pages\":"<<active_hits;
  o<<",\"retired_pages\":"<<retired_pages<<",\"appended_to_gap\":"<<appended_to_gap<<",\"joined_gaps\":"<<joined_gaps;
 }
 // No future lookup can refer to a completed request's private pages.
 // Preserve the queue distance to every shared or resumable run.
 void append_gap(int n){
  int b=cell[0].prev;
  if(cell[b].key==INT32_MIN){cell[b].refs+=n;++appended_to_gap;}
  else insert_before(create(INT32_MIN,n),0);
 }
 // Removing a named run can expose two adjacent anonymous intervals.
 // The sentinel's key is zero. No request holds a handle to a gap.
 void remove_named(int b){
  int left=cell[b].prev,right=cell[b].next;
  unlink(b);
  if(cell[left].key==INT32_MIN&&cell[right].key==INT32_MIN){
   cell[left].refs+=cell[right].refs;
   unlink(right);recycle(right);
   ++joined_gaps;
  }
 }
 // Handles are ~endpoint for a held prefix, or a positive page-copy id.
 int hold(int g,int n){
  auto &s=groups[g];int id=vacant;
  if(id)vacant=ends[id].next;
  else{id=ends.size();ends.emplace_back();}
  ends[id]={g,n,0,s.list};
  if(s.list)ends[s.list].prev=id;
  s.list=id;s.H=max(s.H,n);
  return ~id;
 }
 // The free suffix may be interleaved with unrelated keys in the LRU.
 // first[g] names its shallowest run. Older pieces lie deeper. Stop at R,
 // since a pointer beyond that limit may already have been recycled.
 void take(int g,int n){
  PART(queue);
  auto &s=groups[g];
  while(s.H<n){
   int b=first[g],w=-cell[b].pos;
   assert(b>0&&w>0&&s.H+w<=s.R);
   thaws++;
   if(s.H+w>n){cell[b].pos+=n-s.H;s.H=n;break;}
   s.H+=w;first[g]=s.H<s.R?cell[b].refs:0;
   remove_named(b);recycle(b);
  }
 }
 void drop(int id){
  auto e=ends[id];int g=e.g;
  auto &s=groups[g];
  if(first[g]<0){
   auto &d=details[~first[g]];
   // At materialization all old endpoints referred to the first copies.
   // A first copy cannot be evicted until these old holds have left.
   for(int i=e.len-1;i>=0;--i)unpin(d.pages[i].first);
  }else{
   if(e.prev)ends[e.prev].next=e.next;else s.list=e.next;
   if(e.next)ends[e.next].prev=e.prev;
   if(e.len==s.H){
    PART(maximum);
    int n=0;
    for(int i=s.list;i;i=ends[i].next){
     ++scans;n=max(n,ends[i].len);
     if(n==s.H)break;
    }
    if(n<s.H){
     int b=create(g,first[g],n-s.H);
     first[g]=b;insert_before(b,0);blocks++;freeN+=s.H-n;s.H=n;
    }
   }
  }
  ends[id].next=vacant;vacant=id;
 }
 void consume(int n){
  PART(allocate);
  assert(n>=0&&n<=freeN);
  allocs+=n;freeN-=n;
  int u=min(n,unhashed);unhashed-=u;n-=u;dropped+=n;
  while(n){
   int b=cell[0].next,g=cell[b].key;assert(b);
   if(g<0){
    int w=cell[b].refs;
    if(w>n){cell[b].refs-=n;break;}
    n-=w;
   }else if(cell[b].pos<0){
    auto &s=groups[g];int w=-cell[b].pos;
#ifdef SF_ROUTING18
    if(shadow)shadow->lost(g,dropped-max(0,n-w));
    if(watch)watch->change(worker,g,s.R-min(n,w),s.R,false);
#endif
    s.R-=min(n,w);assert(s.R>=s.H);
    if(s.H==s.R)first[g]=0;
    if(n<w){cell[b].pos+=n;++partial_drops;break;}
    n-=w;
   }else{
#ifdef SF_ROUTING18
    if(shadow)shadow->lost(g,dropped-n+1);
    if(watch){
     int pos=cell[b].pos;
     auto &link=details[~first[g]].pages[pos];
     if(link.first==link.last)watch->change(worker,g,pos,pos+1,false);
    }
#endif
    evict_page(b,g);--n;
   }
   unlink(b);recycle(b);
  }
 }
 // Multiplicity is the sole escape. Reconstruct refs by a suffix sum
 // and splice each idle run at exactly its former queue position.
 void materialize(int g){
  PART(exception);
  auto &s=groups[g];
  int id;
  if(unused.empty()){id=details.size();details.emplace_back();}
  else{id=unused.back();unused.pop_back();++reused;}
  auto &d=details[id];
  d.copies=s.R;d.pages.resize(s.R);d.inherited=0;
  for(int p=0;p<s.R;p++){
   int b=create(g,0,p);d.pages[p]={b,b};
  }
  for(int x=s.list;x;x=ends[x].next)++cell[d.pages[ends[x].len-1].first].refs;
  int refs=0;
  for(int p=s.H-1;p>=0;--p){
   auto &b=cell[d.pages[p].first];refs+=b.refs;b.refs=refs;
  }
  int b=first[g];
  for(int pos=s.H;pos<s.R;){
   int bound=pos-cell[b].pos,older=cell[b].refs;
   assert(b>0&&pos<bound&&bound<=s.R);
   for(int p=bound-1;p>=pos;--p)insert_before(d.pages[p].first,b);
   unlink(b);recycle(b);pos=bound;b=older;
  }
  ++expansions;cuts+=input.widths[g]-1;materialized+=s.R;
  peak_expanded=max(peak_expanded,++expanded);first[g]=~id;s={};
 }
 template<bool Save> pair<int,int> lookup(const Row&a,Req&r){
  int mx=(a.p+r.out-1)/P,n=min(mx,a.shared),j=0,pinned=0;
  if(a.shared){
   if(idle.empty()){idle.push_back(slots.size());slots.emplace_back();}
   auto &s=slots[idle.back()];s.pins.clear();s.cursor=0;
   for(auto [g,end]:a.runs){
    if(j>=n)break;
#ifdef SF_ROUTING18
    if(shadow)shadow->read(g,dropped);
#endif
    int want=min(n,end)-j;
    if(first[g]<0){
     auto &v=details[~first[g]].pages;
     for(int p=0;p<want;++p){
      ++visited;
      if(p==int(v.size())||!v[p].first)goto done;
      int b=v[p].first;if constexpr(Save)s.pins.push_back(b);
      pinned+=cell[b].refs>0;++j;
     }
    }else{
     ++visited;auto &q=groups[g];int len=min(q.R,want);
     if constexpr(Save)if(len)s.pins.push_back(~g);
     j+=len;pinned+=min(q.H,len);
     if(len<want)break;
    }
   }
  }
  done:
  logical_visits+=j;to_pin=j-pinned;
  int t=tail_span(r);assert(!t||(j==a.shared&&j+t<=mx));
  return {j+t,pinned};
 }
 pair<int,int> probe(const Row&a,Req&r){++probes;return lookup<!Redo>(a,r);}
 bool absent(const Row&a,const Req&r)const{
  int j=r.pinned_pages,i=slots[r.slot].cursor;
  while(a.runs[i].end<=j)++i;
  int g=a.runs[i].key,pos=j-(i?a.runs[i-1].end:0);
  if(first[g]>=0)return pos>=groups[g].R;
  const auto &v=details[~first[g]].pages;
  return pos>=int(v.size())||!v[pos].first;
 }
 void adopt(const Row&a,Req&r,int m){
  [[maybe_unused]] i64 before=recs;
  BOOK(book.finish(true));
  if constexpr(Redo){auto d=lookup<true>(a,r);assert(d.first==m);}
  if(a.shared){
   int len=min(a.shared,m);r.pinned_pages=len;
   r.slot=idle.back();idle.pop_back();
   auto &s=slots[r.slot];int pos=0;
   for(int &pin:s.pins){
    if(pin>0){if(!cell[pin].refs++)remove_named(pin);++pos;}
    else{
     while(a.runs[s.cursor].end<=pos)++s.cursor;
     int g=~pin,n=min(a.runs[s.cursor].end,len)-pos;
     assert(a.runs[s.cursor].key==g&&n>0&&n<=groups[g].R);
     take(g,n);pin=hold(g,n);pos+=n;
    }
   }
   assert(pos==len);add_records(s.pins.size());freeN-=to_pin;active_hits+=len-to_pin;
  }
  if(int t=tail_span(r)){int b=r.tail.key;remove_named(b);recycle(b);freeN-=t;}
  r.tail.key=-1;r.c=m*P;
  BOOK(book.commit(0,r.id,0,r.pinned_pages,recs-before));
 }
 void publish_to(const Row&a,Req&r,int hi){
  PART(publish);
  int j=r.pinned_pages;
  if(j>=hi)return;
  auto &s=slots[r.slot];auto &v=s.pins;
  int before=v.size();
  while(j<hi){
   while(a.runs[s.cursor].end<=j)++s.cursor;
   auto [g,end]=a.runs[s.cursor];
   int start=s.cursor?a.runs[s.cursor-1].end:0;
   int pos=j-start,len=min(end,hi)-start;
   auto &q=groups[g];
#ifdef SF_ROUTING18
   if(shadow)shadow->read(g,dropped);
   if(watch)watch->change(worker,g,pos,len,true);
#endif
   if(first[g]>=0&&pos==q.R){
    if(!pos)v.push_back(hold(g,len));
    else{
     auto &endpoint=ends[~v.back()];
     assert(endpoint.g==g&&endpoint.len==pos&&q.H==pos);
     endpoint.len=len;++extensions;
    }
    q.H=q.R=len;
   }else{
    if(first[g]>=0){assert(pos<q.R);materialize(g);}
    auto &d=details[~first[g]];
    if(int(d.pages.size())<len)d.pages.resize(len);
    d.copies+=len-pos;
    for(int p=pos;p<len;p++){
     int x=create(g,1,p);auto &k=d.pages[p];
     if(k.last){cell[k.last].dup=x;++dups;}else k.first=x;
     k.last=x;v.push_back(x);
    }
   }
   pubs+=len-pos;j=start+len;
  }
  BOOK(book.commit(1,r.id,r.pinned_pages,hi,int(v.size())-before));
  add_records(int(v.size())-before);r.pinned_pages=hi;
 }
 void advance(const Row&a,Req&r,int k){
  int end=r.c+k,more=pages(end)-pages(r.c);
  if(more)consume(more);
  if(r.pinned_pages<r.eager)publish_to(a,r,min(r.eager,end/P));
  r.grant=k;r.c=end;
 }
 void observe(int j,vector<Req>& qs){observe_with(*this,j,qs);}
 void release(Req&r,bool apc){release(r,apc,input.rows[r.id]);}
 void release(Req&r,bool apc,const Row& a){
  assert(apc);
  int uncached=r.c%P!=0;freeN+=uncached;
#ifdef TAIL_LRU
  if(uncached)append_gap(uncached);
#else
  unhashed+=uncached;
#endif
  if(r.eager<a.shared)publish_to(a,r,min(a.shared,r.c/P));
  released+=r.pinned_pages;
  int tail=r.c/P-r.pinned_pages;
  if(tail){
   // The optional internal audit contract also prints retired owner IDs.
#ifndef AUDIT
   if(r.end>=0){append_gap(tail);retired_pages+=tail;}
   else
#endif
   {int b=create(~r.id,tail);r.tail.key=b;insert_before(b,0);}
   freeN+=tail;
  }
  if(r.slot>=0){
   auto &v=slots[r.slot].pins;
   for(auto it=v.rbegin();it!=v.rend();++it){
    if(*it<0)drop(~*it);else unpin(*it);
   }
   holds-=v.size();idle.push_back(r.slot);r.slot=-1;
  }
  r.c=r.pinned_pages=0;
 }
#ifdef AUDIT
 vector<int> ids()const{
  vector<int> k(groups.size()+1);
  partial_sum(input.widths.begin(),input.widths.end(),k.begin()+1);return k;
 }
 template<class Fn>void for_each_copy(Fn fn)const{
  auto key=ids();
  for(int g=0;g<(int)groups.size();g++){
   if(first[g]<0){
    int p=0;
    for(auto q:details[~first[g]].pages){
     for(int b=q.first;b;b=cell[b].dup)fn(key[g]+p,b,cell[b].refs);
     ++p;
    }
   }else{
    auto &q=groups[g];int hi=0;
    for(int p=0;p<q.R;++p){
     int refs=0;
     for(int x=q.list;x;x=ends[x].next)refs+=ends[x].len>p;
     if(refs)hi=p+1;
     fn(key[g]+p,0,refs);
    }
    assert(q.H==hi);
   }
  }
 }
 template<class Fn>void for_each_hold(const Req&r,Fn fn)const{
  if(r.slot<0)return;
  auto key=ids();
  for(int h:slots[r.slot].pins){
   if(h>0)fn(key[cell[h].key]+cell[h].pos,h);
   else{
    auto e=ends[~h];
    for(int p=0;p<e.len;p++)fn(key[e.g]+p,first[e.g]<0?details[~first[e.g]].pages[p].first:0);
   }
  }
 }
 template<class Fn>void for_each_free(Fn fn)const{
  auto key=ids();
  vector<int> rem;for(auto &s:groups)rem.push_back(s.R);
  for(int b=cell[0].next;b;b=cell[b].next){
   int g=cell[b].key;
   if(g<0){for(int i=cell[b].refs-1;i>=0;--i)fn(-1,b,~g,i);}
   else if(cell[b].pos<0){for(int i=0;i<-cell[b].pos;i++)fn(key[g]+--rem[g],0,-1,-1);}
   else fn(key[g]+cell[b].pos,b,-1,-1);
  }
  for(int i=0;i<(int)groups.size();++i)assert(rem[i]==groups[i].H);
 }
#endif
};
using FrontPool=FrontPoolT<>;
