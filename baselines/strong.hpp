#pragma once
#include "../src/kernel.hpp"

inline int strong_width=64;

// A group is fixed at construction. A compact group has a single copy
// of [0,span), with one common reference count and one LRU position.
// Only a conflict requires an array of per-page chains.
template<bool Restore,bool Trim=false,bool Layout=false,bool Direct=false> struct StrongPool {
 struct Cell {
  int key,refs,prev,next;
  int pos,dup; // pos = -span for a compact group, page offset after expansion
 };
 struct Chain {int first=0,last=0;};
 struct Detail {
  vector<Chain> pages;
  int inherited=0,copies=0;
 };
 struct Slot {vector<int> pins;int cursor=0;};
 const Input& input;
 const int block=strong_width;
 int freeN,unhashed,spare=0;
#ifdef SF_ROUTING18
 vector<int> offset,seen;
 Directory18<int> first;
#else
 vector<int> offset,first,seen;
#endif // first[g] = 0, cell id, or ~detail id
 vector<Cell> cell;
 vector<Detail> details;
 vector<int> unused;
 vector<Slot> slots;
 vector<int> idle;
 int partial=0,partial_width=0,to_pin=0;
 // A branch in a fused path may leave several partially read groups
 // before the final pin. A failed probe must never materialize them.
 struct Partial {int at,len,width,key;};
 vector<Partial> partials;
 i64 probes=0,visited=0,logical_visits=0,allocs=0,dropped=0;
 i64 pubs=0,dups=0,released=0,deferred=0,flushes=0;
 i64 recs=0,holds=0,peak_holds=0,precuts=0,cuts=0,restored=0;
 i64 expansions=0,extensions=0,partial_drops=0,expanded=0,peak_expanded=0,reused=0;
 i64 shrunk=0;
 i64 implicit=0;
#ifdef EVENTS
 struct Event {
  int edge,group,id,out,preempt,width,span,refs,pos,peak;
  const char* cause;
  i64 born,end=0,probes=0,visits=0,writes=0,unpins=0;
 };
 vector<Event> history;
 vector<int> active,edge;
 i64 tick=0;
 int partial_edge=0;
 void note(int g,int w,int e,const Req&r,int pos,const char* why){
  int b=first[g],span=-cell[b].pos;
  active[g]=history.size();
  history.push_back({e,g,r.id,r.out,r.preempt,w,span,cell[b].refs,pos,span,why,++tick});
 }
 ~StrongPool(){
  cerr<<"edge,group,id,out,preempt,width,span,refs,pos,peak,cause,born,end,probes,visits,writes,unpins\n";
  for(auto &v:history)cerr<<v.edge<<','<<v.group<<','<<v.id<<','<<v.out<<','<<v.preempt<<','<<v.width
    <<','<<v.span<<','<<v.refs<<','<<v.pos<<','<<v.peak<<','<<v.cause<<','<<v.born<<','<<v.end
    <<','<<v.probes<<','<<v.visits<<','<<v.writes<<','<<v.unpins<<'\n';
 }
#endif

 StrongPool(int cap,const Input& in):input(in),freeN(cap),unhashed(cap){
  if constexpr(Layout){
   first.resize(in.group_end.size());
#ifdef EVENTS
   active.resize(first.size());
#endif
   precuts=int(first.size())-int(in.widths.size());
   cell.push_back({});
   return;
  }
  if(block<1)throw invalid_argument("group width must be positive");
#ifdef SF_ROUTING18
  // FrontPool uses one physical group per input segment.
  first.resize(in.widths.size());cell.push_back({});return;
#endif
  int n=0;
  offset.reserve(in.widths.size());
  for(int w:in.widths){
   offset.push_back(n);
   n+=(w-1)/block+1;
  }
  precuts=n-int(offset.size());
  first.resize(n);
#ifdef EVENTS
  active.resize(first.size());
#endif
  cell.push_back({}); // LRU sentinel
 }
 size_t pool_bytes()const{
  size_t n=cell.capacity()*sizeof(Cell)+details.capacity()*sizeof(Detail)
    +(offset.capacity()+seen.capacity()+unused.capacity())*sizeof(int);
#ifdef SF_ROUTING18
  n+=first.bytes();
#else
  n+=first.capacity()*sizeof(int);
#endif
  for(auto &d:details)n+=d.pages.capacity()*sizeof(Chain);
  return n+partials.capacity()*sizeof(Partial);
 }
 size_t buffer_bytes()const{
  size_t n=slots.capacity()*sizeof(Slot)+idle.capacity()*sizeof(int);
  for(auto &s:slots)n+=s.pins.capacity()*sizeof(int);
  return n;
 }
 void v3_stats(ostream&o)const{
  if constexpr(Direct)o<<",\"implicit_holds\":"<<implicit;
  size_t reserved=0,length=0;
  for(const auto&d:details){reserved+=d.pages.capacity();length+=d.pages.size();}
  o<<",\"chain_capacity\":"<<reserved<<",\"chain_length\":"<<length<<",\"trim_count\":"<<shrunk;
  o<<",\"expansions\":"<<expansions<<",\"extensions\":"<<extensions
   <<",\"partial_drops\":"<<partial_drops<<",\"expanded\":"<<expanded
   <<",\"peak_expanded\":"<<peak_expanded<<",\"expanded_slots\":"<<details.size()
   <<",\"reused\":"<<reused;
 }
 int create(int key,int refs,int pos=0){
  int b=spare;
  if(b)spare=cell[b].next;
  else{b=cell.size();cell.emplace_back();}
  cell[b]={key,refs,0,0,pos,0};
  return b;
 }
 void recycle(int b){
  cell[b].key=0;cell[b].next=spare;spare=b;
 }
 void unlink(int b){
  cell[cell[b].prev].next=cell[b].next;
  cell[cell[b].next].prev=cell[b].prev;
 }
 void insert_before(int b,int at){
  int l=cell[at].prev;
  cell[b].prev=l;cell[b].next=at;
  cell[l].next=b;cell[at].prev=b;
 }
 int tail_span(const Req&r)const{
  int b=r.tail.key;
  return b>0&&cell[b].key==~r.id?cell[b].refs:0;
 }
 // Only materialise offsets that are already resident or about to be
 // published. All pre-existing handles (~g) cover exactly 'inherited'
 // pages. Their copies stay first on their chains until the last unpin.
 Detail& expand(int g,int w){
  int b=first[g],span=-cell[b].pos,refs=cell[b].refs;
  int id;
  if(unused.empty()){
   id=details.size();details.emplace_back();
  }else{
   id=unused.back();unused.pop_back();++reused;
  }
  auto &d=details[id];
  d.inherited=d.copies=span;
  d.pages.resize(span);
  first[g]=~id;
  cell[b].pos=0;d.pages[0]={b,b};
  int prev=b;
  for(int p=1;p<span;p++){
   int x=create(g,refs,p);
   d.pages[p]={x,x};
   if(!refs)insert_before(x,prev);
   prev=x;
  }
  ++expansions;cuts+=w-1;
  peak_expanded=max(peak_expanded,++expanded);
  return d;
 }
 void evict_page(int b,int g){
  int id=~first[g];
  auto &d=details[id];auto &v=d.pages[cell[b].pos];
  int prev=0,x=v.first;
  while(x!=b){prev=x;x=cell[x].dup;}
  if(prev)cell[prev].dup=cell[b].dup;
  else v.first=cell[b].dup;
  if(v.last==b)v.last=prev;
  --d.copies;
  if constexpr(Trim){
   // The empty suffix may disappear even while older inherited pins
   // still protect the beginning of a group. Keep indices, not pointers.
   auto &a=d.pages;
   while(!a.empty()&&!a.back().first)a.pop_back();
   if(a.size()*4<a.capacity()){
    vector<Chain>(a).swap(a);++shrunk;
   }
  }
  if constexpr(Restore){
   if(!d.copies){
#ifdef EVENTS
    history[active[g]].end=++tick;
#endif
    first[g]=0;d.pages.clear();unused.push_back(id);
    --expanded;++restored;
   }
  }
 }
 void consume(int n){
  assert(n>=0&&n<=freeN);
  allocs+=n;freeN-=n;
  int u=min(n,unhashed);unhashed-=u;n-=u;dropped+=n;
  while(n){
   int b=cell[0].next,g=cell[b].key;
   assert(b);
   if(g<0){
    int w=cell[b].refs;
    if(w>n){cell[b].refs-=n;break;}
    n-=w;
   }else if(cell[b].pos<0){
    // Eviction is deepest first, so a partially evicted compact group
    // remains a compact prefix at exactly the same queue position.
    int w=-cell[b].pos;
    if(w>n){cell[b].pos+=n;++partial_drops;break;}
    n-=w;first[g]=0;
   }else{
    evict_page(b,g);--n;
   }
   unlink(b);recycle(b);
  }
 }
 void add_records(int n){
  recs+=n;holds+=n;peak_holds=max(peak_holds,holds);
 }
 // Failed admissions never change group boundaries, copies or LRU order.
 // A positive pin names one exact copy. A negative pin names a whole
 // resident prefix, which can later be recovered through the group id.
 pair<int,int> probe(const Row&a,Req&r){
#ifdef EVENTS
  ++tick;
#endif
  ++probes;
  int mx=(a.p+r.out-1)/P,n=min(mx,a.shared),j=0,pinned=0;
  partial=0;partials.clear();
  if(a.shared){
   if(idle.empty()){idle.push_back(slots.size());slots.emplace_back();}
   auto &s=slots[idle.back()];s.pins.clear();s.cursor=0;
   int prev=0;
   for(auto run:a.runs){
    if(j>=n)break;
    int g,end=min(n,run.end);
    if constexpr(Direct)if(prev>=a.direct){
     int b=first[run.key];++visited;
     if(!b)goto done;
     int span=-cell[b].pos;assert(b>0&&span>0&&j+span<=end);
     if(cell[b].refs)pinned+=span;
     j+=span;
     if(j<end)goto done;
     prev=run.end;continue;
    }
    if constexpr(Layout)g=input.group_base[run.key];else g=offset[run.key];
    while(j<end){
     int b=first[g],w;
     if constexpr(Layout)w=prev+input.group_end[g]-j;
     else w=min(block,prev+input.widths[run.key]-j);
     int want=min(w,end-j);
     if(b<0){
      auto &v=details[~b].pages;
#ifdef EVENTS
      auto &ev=history[active[g]];++ev.probes;
#endif
      for(int p=0;p<want;p++){
#ifdef EVENTS
       ++ev.visits;
#endif
       ++visited;
       if(p==int(v.size())||!v[p].first)goto done;
       int x=v[p].first;
       s.pins.push_back(x);pinned+=cell[x].refs>0;++j;
      }
     }else{
      ++visited;
      if(!b)goto done;
      int span=-cell[b].pos,take=min(span,want);
      s.pins.push_back(~g);
      if(cell[b].refs)pinned+=take;
      j+=take;
      if(take<span){
       if(j<n)partials.push_back({int(s.pins.size())-1,take,w,run.key});
       else {partial=take;partial_width=w;}
      }
#ifdef EVENTS
      if(take<span)partial_edge=run.key;
#endif
      if(take<want)goto done;
     }
     ++g;
    }
    prev=run.end;
   }
   done:
   logical_visits+=j;
  }
  int t=tail_span(r);
  assert(!t||(j==a.shared&&j+t<=mx));
  to_pin=j-pinned;
  return {j+t,pinned};
 }
 void adopt(const Row&a,Req&r,int m){
  if(a.shared){
   r.slot=idle.back();idle.pop_back();
   auto &v=slots[r.slot].pins;
   r.pinned_pages=min(m,a.shared);
   if(partial){
    int g=~v.back();v.pop_back();
#ifdef EVENTS
    note(g,partial_width,partial_edge,r,partial,"partial");
#endif
    auto &d=expand(g,partial_width);
    for(int p=0;p<partial;p++)v.push_back(d.pages[p].first);
   }
   for(auto it=partials.rbegin();it!=partials.rend();++it){
    int g=~v[it->at];
#ifdef EVENTS
    note(g,it->width,it->key,r,it->len,"partial");
#endif
    auto &d=expand(g,it->width);
    v.insert(v.begin()+it->at,it->len-1,0);
    for(int p=0;p<it->len;p++)v[it->at+p]=d.pages[p].first;
   }
   for(int pin:v){
    int b=pin<0?first[~pin]:pin;
    if(!cell[b].refs++)unlink(b);
   }
   add_records(v.size());freeN-=to_pin;
   if constexpr(Direct)if(r.pinned_pages>a.direct){
    auto &s=slots[r.slot];s.cursor=a.solo;
    for(;;++s.cursor){
     auto run=a.runs[s.cursor];int b=first[run.key];
     if(!cell[b].refs++)unlink(b);
     ++implicit;if(run.end>=r.pinned_pages)break;
    }
   }
  }
  if(int t=tail_span(r)){
   int b=r.tail.key;
   unlink(b);recycle(b);freeN-=t;
  }
  r.tail.key=-1;r.c=m*P;
 }
 void publish_to(const Row&a,Req&r,int hi){
  int j=r.pinned_pages;
  if(j>=hi)return;
  pubs+=hi-j;
  auto &s=slots[r.slot];auto &v=s.pins;
  int before=v.size();
  while(j<hi){
   while(a.runs[s.cursor].end<=j)++s.cursor;
   auto run=a.runs[s.cursor];
   int start=s.cursor?a.runs[s.cursor-1].end:0,end=min(hi,run.end);
   if constexpr(Direct)if(s.cursor>=a.solo){
    int &b=first[run.key];
    if(!b){assert(j==start);b=create(run.key,1,start-end);++implicit;}
    else{
     assert(b>0&&cell[b].refs==1&&cell[b].pos==start-j);
     cell[b].pos=start-end;++extensions;
    }
    j=end;continue;
   }
   int g,pos;
   if constexpr(Layout){
    int lo=input.group_base[run.key],hi=input.group_base[run.key+1];
    g=lo;pos=j-start;
    if(pos>=input.group_end[g]){
     auto b=input.group_end.begin();
     g=upper_bound(b+lo+1,b+hi,pos)-b;
     pos-=input.group_end[g-1];
    }
   }else{g=offset[run.key]+(j-start)/block;pos=(j-start)%block;}
   while(j<end){
    int w;
    if constexpr(Layout)w=start+input.group_end[g]-j+pos;
    else w=min(block,start+input.widths[run.key]-j+pos);
    int take=min(w-pos,end-j);
    int b=first[g];
    if(!b){
     assert(!pos);
     first[g]=create(g,1,-take);v.push_back(~g);
    }else if(b>0&&pos==-cell[b].pos&&cell[b].refs==1&&v.back()==~g){
     cell[b].pos-=take;++extensions;
    }else{
#ifdef EVENTS
     if(b>0)note(g,w,run.key,r,pos,pos==-cell[b].pos?"append":"duplicate");
     auto &ev=history[active[g]];ev.writes+=take;ev.peak=max(ev.peak,pos+take);
#endif
     auto &d=b<0?details[~b]:expand(g,w);
     if(int(d.pages.size())<pos+take)d.pages.resize(pos+take);
     d.copies+=take;
     for(int p=pos;p<pos+take;p++){
      int x=create(g,1,p);auto &q=d.pages[p];
      if(q.last){cell[q.last].dup=x;++dups;}
      else q.first=x;
      q.last=x;v.push_back(x);
     }
    }
    j+=take;pos=0;++g;
   }
  }
  add_records(int(v.size())-before);r.pinned_pages=hi;
 }
 void observe(int j,vector<Req>& qs){observe_with(*this,j,qs);}
 template<class T>void observe_with(T& pool,int j,vector<Req>& qs){
  if(seen.empty())seen.assign(input.widths.size(),-1);
  auto &a=input.rows[j];auto &r=qs[j];
  int from=0;
  for(auto run:a.runs){
   int &owner=seen[run.key];
   if(owner>=0){
    auto &q=qs[owner];auto &b=input.rows[owner];
    if(q.eager<b.shared){
     if(min(b.shared,q.c/P)>q.pinned_pages){pool.publish_to(b,q,min(b.shared,q.c/P));++flushes;}
     q.eager=b.shared;
    }
    owner=-2;
   }else if(owner==-1){
    owner=-2;
    if(run.end>a.p/P&&r.eager==a.shared){
     r.eager=max(a.p/P,from);
     deferred+=a.shared-r.eager;owner=j;
    }
   }
   from=run.end;
  }
 }
 void advance(const Row&a,Req&r,int k){
  int end=r.c+k,more=pages(end)-pages(r.c);
  if(more)consume(more);
  if(r.pinned_pages<r.eager)publish_to(a,r,min(r.eager,end/P));
  r.grant=k;r.c=end;
 }
 void unpin(int b){
  assert(b&&cell[b].refs>0);
#ifdef EVENTS
  if(cell[b].pos>=0)++history[active[cell[b].key]].unpins;
#endif
  if(!--cell[b].refs){
   insert_before(b,0);freeN+=cell[b].pos<0?-cell[b].pos:1;
  }
 }
 void release(Req&r,bool apc){
  int uncached=apc?(r.c%P!=0):pages(r.c);
  freeN+=uncached;
#ifdef TAIL_LRU
  if(uncached)insert_before(create(INT32_MIN,uncached),0);
#else
  unhashed+=uncached;
#endif
  if(apc){
   auto &a=input.rows[r.id];
   if(r.eager<a.shared)publish_to(a,r,min(a.shared,r.c/P));
   released+=r.pinned_pages;
   int tail=r.c/P-r.pinned_pages;
   if(tail){
    int t=create(~r.id,tail);
    r.tail.key=t;insert_before(t,0);freeN+=tail;
   }
   if(r.slot>=0){
    auto &v=slots[r.slot].pins;
    if constexpr(Direct)if(r.pinned_pages>a.direct)
     for(int k=slots[r.slot].cursor;k>=a.solo;--k)unpin(first[a.runs[k].key]);
    for(auto it=v.rbegin();it!=v.rend();++it){
     int b=*it;
     if(b<0){
      b=first[~b];
      if(b<0){
       auto &d=details[~b];
       for(int p=d.inherited-1;p>=0;--p)unpin(d.pages[p].first);
       continue;
      }
     }
     unpin(b);
    }
    holds-=v.size();idle.push_back(r.slot);r.slot=-1;
   }
  }
  r.c=r.pinned_pages=0;
 }
#ifdef AUDIT
 vector<int> logical_keys()const{
  vector<int> keys(first.size());
  int g=0,j=0;
  if constexpr(Layout){
   for(int i=0;i<(int)input.widths.size();++i){
    int at=0;
    while(g<input.group_base[i+1]){
     keys[g]=j+at;at=input.group_end[g++];
    }
    j+=at;
   }
   return keys;
  }
  for(int width:input.widths)while(width>0){
   int w=min(block,width);
   keys[g++]=j;j+=w;width-=w;
  }
  return keys;
 }
 template<class Fn> void for_each_copy(Fn fn)const{
  auto keys=logical_keys();
  for(int g=0;g<int(first.size());g++){
   int b=first[g];
   if(b<0){
    int p=0;
    for(auto q:details[~b].pages){
     for(int x=q.first;x;x=cell[x].dup)fn(keys[g]+p,x,cell[x].refs);
     ++p;
    }
   }else if(b){
    for(int p=0;p<-cell[b].pos;p++)fn(keys[g]+p,b,cell[b].refs);
   }
  }
 }
 template<class Fn> void for_each_hold(const Req&r,Fn fn)const{
  if(r.slot<0)return;
  auto keys=logical_keys();
  for(int pin:slots[r.slot].pins){
   if(pin>0)fn(keys[cell[pin].key]+cell[pin].pos,pin);
   else{
    int g=~pin,b=first[g];
    if(b<0){
     auto &d=details[~b];
     for(int p=0;p<d.inherited;p++)fn(keys[g]+p,d.pages[p].first);
    }else for(int p=0;p<-cell[b].pos;p++)fn(keys[g]+p,b);
   }
  }
  if constexpr(Direct){
   auto &a=input.rows[r.id];
   if(r.pinned_pages>a.direct)for(int i=a.solo;i<=slots[r.slot].cursor;++i){
    int g=a.runs[i].key,b=first[g];
    for(int p=0;p<-cell[b].pos;++p)fn(keys[g]+p,b);
   }
  }
 }
 template<class Fn> void for_each_free(Fn fn)const{
  auto keys=logical_keys();
  for(int b=cell[0].next;b;b=cell[b].next){
   int g=cell[b].key;
   if(g<0){
    for(int p=cell[b].refs-1;p>=0;--p)fn(-1,b,~g,p);
   }else if(cell[b].pos<0){
    for(int p=-cell[b].pos-1;p>=0;--p)fn(keys[g]+p,b,-1,-1);
   }else fn(keys[g]+cell[b].pos,b,-1,-1);
  }
 }
#endif
};
