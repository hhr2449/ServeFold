#pragma once
// Flat, physical-page oracle. Each live request owns a block table in
// Req::lengths. After release it retains only its private cache entries.
// The pointers are stable since Engine allocates the request array once.
struct PhysicalPool {
 struct Slot {
  int prev,next,refs=0,key=-1,older=0,newer=0;
  vector<int>* owner=nullptr;
 };
 struct Copies {int first=0,last=0;};
 vector<Slot> slots;
 vector<Copies> copies;
 int freeN;
 i64 allocs=0,visited=0,pubs=0,dups=0,released=0,dropped=0;
 i64 held=0,peak_holds=0,table_bytes=0,peak_tables=0,pins=0,private_pubs=0;
 PhysicalPool(int cap,const Input& in):slots(size_t(cap)+1),copies(in.ids),freeN(cap){
  for(int i=1;i<=cap;++i){slots[i].prev=i-1;slots[i].next=i==cap?0:i+1;}
  slots[0].next=1;slots[0].prev=cap;
 }
 size_t pool_bytes()const{return slots.capacity()*sizeof(Slot)+copies.capacity()*sizeof(Copies);}
 size_t buffer_bytes()const{return peak_tables;}
 void v3_stats(ostream&o)const{
  o<<",\"private_publications\":"<<private_pubs<<",\"repins\":"<<pins;
 }
 void take(int i){
  auto &b=slots[i];
  slots[b.prev].next=b.next;slots[b.next].prev=b.prev;--freeN;
 }
 void put(int i,bool cached){
  auto &b=slots[i];
  int before=0;
#ifndef TAIL_LRU
  if(!cached)before=slots[0].next;
#else
  (void)cached;
#endif
  b.next=before;b.prev=slots[before].prev;
  slots[b.prev].next=i;slots[before].prev=i;++freeN;
 }
 // A private suffix is returned deep to shallow. Its deepest remaining
 // entry is always the first of that request to be evicted.
 int allocate(){
  int i=slots[0].next;assert(i);
  auto &b=slots[i];
  take(i);++allocs;
  if(b.owner){
   assert(b.owner->back()==i);
   b.owner->pop_back();b.owner=nullptr;++dropped;
  }else if(b.key>=0){
   auto &v=copies[b.key];
   if(b.older)slots[b.older].newer=b.newer;else v.first=b.newer;
   if(b.newer)slots[b.newer].older=b.older;else v.last=b.older;
   ++dropped;
  }else if(b.key<-1)++dropped;
  b.refs=1;b.key=-1;
  return i;
 }
 int lookup(const Row&a,const Req&r,int j)const{
  if(j<a.shared)return copies[a.path[j]].first;
  return j<int(r.lengths.size())?r.lengths[j]:0;
 }
 pair<int,int> probe(const Row&a,Req&r){
  int s=0,active=0,limit=(a.p+r.out-1)/P;
  for(;s<limit;++s){
   int i=lookup(a,r,s);++visited;
   if(!i)break;
   active+=slots[i].refs>0;
  }
  return {s,active};
 }
 void adopt(const Row&a,Req&r,int h){
  auto &t=r.lengths;
  size_t cap=t.capacity();
  for(int j=0;j<h;++j){
   int i=lookup(a,r,j);
   if(!slots[i].refs++)take(i);
   if(j==int(t.size()))t.push_back(i);else t[j]=i;
  }
  table_bytes+=(t.capacity()-cap)*sizeof(int);
  t.resize(h);held+=h;pins+=h;r.c=h*P;
 }
 void advance(const Row&a,Req&r,int k){
  int end=r.c+k,more=pages(end)-pages(r.c);
  auto &t=r.lengths;
  if(more){
   size_t cap=t.capacity();
   for(int j=0;j<more;++j)t.push_back(allocate());
   table_bytes+=(t.capacity()-cap)*sizeof(int);held+=more;
  }
  peak_holds=max(held,peak_holds);peak_tables=max(table_bytes,peak_tables);
  for(int j=r.c/P;j<end/P;++j){
   int i=t[j];auto &b=slots[i];
   if(j>=a.shared){b.owner=&t;b.key=-2-r.id;b.older=j;++private_pubs;continue;}
   b.key=a.path[j];++pubs;
   auto &v=copies[b.key];b.older=v.last;b.newer=0;
   if(v.last){slots[v.last].newer=i;++dups;}else v.first=i;
   v.last=i;
  }
  r.c=end;r.grant=k;
 }
 void release(Req&r,bool apc){
  auto &t=r.lengths;
  released+=t.size();held-=t.size();
  for(int j=int(t.size())-1;j>=0;--j){
   int i=t[j];auto &b=slots[i];
   bool cached=apc&&j<r.c/P;
   if(!cached)b.key=-1;
   if(!cached||r.end>=0)b.owner=nullptr;
   if(!--b.refs)put(i,cached);
   if(!b.owner)t[j]=0;
  }
  // Finished private pages keep their physical key and depth. The
  // request will never read its block table again.
  if(r.end>=0){
   table_bytes-=t.capacity()*sizeof(int);
   vector<int>().swap(t);
  }else t.resize(apc?r.c/P:0);
  r.c=0;
 }
};

// Same scalar step as the reference, with diagnostic scans removed.
struct Physical : Engine<PhysicalPool,Binary,OnFailure>{
 using Base=Engine<PhysicalPool,Binary,OnFailure>;
 using Base::Base;
 void run(){
  EpochClock tick(cfg);
  while(true){
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   drain();
   tick.update(m.steps,cfg,blocked);
   if(cfg.flow)cfg.flow->order(*this);
   if(policy8.feedback())tick.respond(*this);
   if(policy8.df)stable_partition(live.begin(),live.end(),[&](int j){
    return qs[j].out&&qs[j].c==in.rows[j].p+qs[j].out-1;
   });
   step();
  }
  assert(!pool.held&&m.done+(cfg.flow?cfg.flow->skipped:0)==int(qs.size())&&pool.freeN==cfg.cap);
 }
};
