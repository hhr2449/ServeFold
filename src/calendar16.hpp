#pragma once

// Stable decoders form a paid prefix. Their completion time is a logical
// round, not a wall-clock deadline. A persistent list keeps service order.
// The heap breaks equal due rounds by insertion order, including reentries.
struct Calendar16 {
 struct Link{int prev,next; i64 due;};
 struct Event{
  i64 due,sequence;int slot;
  bool operator<(const Event& e)const{return due!=e.due?due>e.due:sequence>e.sequence;}
 };
 vector<Link> rows;
 vector<Event> heap;
 int first=-1,last=-1,count=0;
 i64 serial=0,sum=0;
 int phase[P]={};
 i64 retry_at=0,entries=0,exits=0,moved=0,paid=0,rounds=0,conflicts=0;
 int minimum=0;
 // Optional 1024-round timing wheel. Large distances go into the heap.
 // At a tie, any overflow entry arrived before a wheel entry for that due.
 static constexpr int period=1024;
 struct Bucket{int head,tail;};
 vector<Bucket> buckets;
 // A bucket is only popped at the head or canceled at the tail.
 // XOR of neighboring slot numbers (zero for a missing link) supports
 // both operations in one word, even for slot zero. Ends are explicit.
 vector<int> adjacent;
 i64 revoked=0,heap_moves=0;
 vector<uint64_t> occupied;
 i64 soonest=INT64_MAX,wheel_ops=0,heap_ops=0;
 bool wheel=false;
 i64 due()const{return heap.empty()?soonest:min(soonest,heap.front().due);}
 // An overflow slot has no wheel neighbors. Store the complemented
 // heap position in the same word so withdrawing a tail costs O(log B).
 void put(int i,Event value){
  heap[i]=value;adjacent[value.slot]=~i;++heap_moves;
 }
 void place(int i,Event value){
  if(i&&heap[(i-1)/2]<value){
   do{int parent=(i-1)/2;put(i,heap[parent]);i=parent;}
   while(i&&heap[(i-1)/2]<value);
  }else{
   int n=heap.size();
   while(2*i+1<n){
    int child=2*i+1;
    if(child+1<n&&heap[child]<heap[child+1])++child;
    if(!(value<heap[child]))break;
    put(i,heap[child]);i=child;
   }
  }
  put(i,value);
 }
 void remove_heap(int i){
  auto last_event=heap.back();heap.pop_back();
  if(i<int(heap.size()))place(i,last_event);
 }
 void schedule(int j,i64 t){
  auto end=rows[j].due;
  if(wheel&&end-t<=period){
   ++wheel_ops;
   if(buckets.empty()){
    buckets.resize(period);occupied.resize(period/64);
   }
   int z=end&(period-1);
   auto& b=buckets[z];auto& mask=occupied[z/64];
   uint64_t bit=uint64_t(1)<<(z&63);
   if(mask&bit){adjacent[b.tail]^=j;adjacent[j]=b.tail;}
   else{mask|=bit;b.head=j;adjacent[j]=0;soonest=min(soonest,end);}
   b.tail=j;
  }else{
   ++heap_ops;
   heap.push_back({end,serial++,j});
   place(int(heap.size())-1,heap.back());
  }
 }
 int pop(){
  if(!heap.empty()&&heap.front().due<=soonest){
   int j=heap.front().slot;
   remove_heap(0);
   return j;
  }
  int z=soonest&(period-1);
  auto& b=buckets[z];
  int j=b.head;
  if(b.tail!=j){b.head=adjacent[j];adjacent[b.head]^=j;}
  else empty_bucket(z,soonest);
  return j;
 }
 void empty_bucket(int z,i64 end){
   occupied[z/64]&=~(uint64_t(1)<<(z&63));
   if(end!=soonest)return;
   i64 start=soonest+1;
   soonest=INT64_MAX;
   for(int i=0;i<=period/64;i++){
    i64 base=(start&~i64(63))+64*i;
    auto mask=occupied[(base&(period-1))/64];
    if(!i)mask&=~uint64_t(0)<<(start&63);
    if(mask){soonest=base+countr_zero(mask);break;}
   }
 }
 // Consume in FCFS order up to each actual shortage. A revoked tail
 // decoder with a due allocation still belongs to the unpaid suffix.
 // Only the tail of each due bucket can be removed by this operation.
 template<class E> bool pay(E& e,vector<int>& victims){
  auto& m=e.m;
  int need=phase[m.steps&(P-1)];
  if(need<=e.pool.freeN){
   if(need)e.pool.consume(need);
   return false;
  }
  do{
   int available=e.pool.freeN;
   if(available){e.pool.consume(available);need-=available;}
   int j;
   if(!e.live.empty()){
    e.project(int(e.live.size())-1);
    j=e.live.back();e.live.pop_back();
   }else{
    assert(count>1);
    j=last;last=rows[j].prev;rows[last].next=-1;
    auto& r=e.qs[j];const auto& a=e.in.rows[j];
    i64 end=rows[j].due;
    int left=int(end-m.steps),c=a.p+a.d-1-left;
    r.computed+=c-r.c;r.c=c;r.out=a.d-left;
    sum-=c;--count;++revoked;
    --phase[(m.steps-c)&(P-1)];
    need-=!(c&(P-1));
    int z=end&(period-1);
    if(adjacent[j]>=0){
     assert(buckets[z].tail==j);
     auto& b=buckets[z];
     if(b.head==j)empty_bucket(z,end);
     else{b.tail=adjacent[j];adjacent[b.tail]^=j;}
    }else{
     remove_heap(~adjacent[j]);
    }
   }
   if(e.cfg.dump)victims.push_back(e.external_id(j));
   auto& r=e.qs[j];
   m.reprocessed+=r.c;m.end_lease(r);
   e.release(j);
   ++r.preempt;++m.evict;e.wait.push_front(j);
  }while(need>e.pool.freeN);
  if(need)e.pool.consume(need);
  e.blocked=false;
  return true;
 }

 template<class E> void gather(E& e){
  int n=e.live.size(),k=0;
  while(k<n&&!e.hot[k].gap&&e.hot[k].c>=e.hot[k].hi)++k;
  if(!count){
   if(k<minimum){retry_at=e.m.steps+8;return;}
   ++entries;
  }
  if(!k)return;
  if(rows.empty()){rows.resize(e.cfg.batch);heap.reserve(e.cfg.batch);adjacent.resize(e.cfg.batch);}
  for(int i=0;i<k;i++){
   auto d=e.hot[i];int j=e.live[i];
   rows[j]={last,-1,e.m.steps+d.left};
   if(last<0)first=j;else rows[last].next=j;
   last=j;++count;sum+=d.c;
   ++phase[(e.m.steps-d.c)&(P-1)];
   schedule(j,e.m.steps);
  }
  moved+=k;
  for(int i=k;i<n;i++){e.live[i-k]=e.live[i];e.hot[i-k]=e.hot[i];}
  e.live.resize(n-k);
 }
 template<class E> void restore(E& e){
  int n=e.live.size();e.live.resize(n+count);
  for(int i=n-1;i>=0;--i){e.live[i+count]=e.live[i];e.hot[i+count]=e.hot[i];}
  int i=0;
  for(int j=first;j>=0;j=rows[j].next){
   const auto& a=e.in.rows[j];
   int left=int(rows[j].due-e.m.steps);
   e.live[i]=j;e.hot[i++]={a.p+a.d-1-left,left,0,a.shared*P};
  }
  assert(i==count);
  ++exits;moved+=count;
  fill(occupied.begin(),occupied.end(),0);soonest=INT64_MAX;
  heap.clear();first=last=-1;count=0;sum=0;fill_n(phase,P,0);
  retry_at=e.m.steps+(e.cfg.calendar<0&&exits>=4&&moved*12>paid?128:8);
 }
 template<class E>void commit(E& e,int k){
  SAMPLE_SCOPE(calendar);
  auto& m=e.m;
  rounds+=k;paid+=i64(k)*count;sum+=i64(k)*count;
  while(count&&due()==m.steps){
   int j=pop();
   auto [prev,next,due]=rows[j];
   if(prev<0)first=next;else rows[prev].next=next;
   if(next<0)last=prev;else rows[next].prev=prev;
   auto& r=e.qs[j];const auto& a=e.in.rows[j];
   int end=a.p+a.d-1;sum-=end;--count;
   --phase[(due-end)&(P-1)];
   r.computed+=end-r.c;r.c=end;r.out=a.d;r.end=m.now;
   ++m.done;m.end_lease(r);MARK(release);e.release(j);MARK(calendar);e.blocked=false;
   e.complete(j);
  }
 }
 template<class E>void dump(E& e,i64 t)const{
  for(int j=first;j>=0;j=rows[j].next){
   const auto& a=e.in.rows[j];
   cout<<" "<<e.external_id(j)<<",1,"<<a.p+a.d-1-(rows[j].due-t)<<",-1";
  }
 }
 int demand(i64 t,int h)const{
  int n=h/P*count;
  for(int i=0;i<h%P;i++)n+=phase[(t+i)&(P-1)];
  return n;
 }
 template<class E>bool advance(E& e,int horizon){
  SAMPLE_SCOPE(calendar);
  auto& m=e.m;
  if(!count){
   int n=e.live.size();
   if(m.steps<retry_at||n<minimum)return false;
   if(e.cfg.calendar<0&&(e.pool.freeN<n/P||
       (!e.hot[n-1].gap&&e.hot[0].left==e.hot[n-1].left)))return false;
  }
  if(!e.live.empty())gather(e);
  if(!count)return false;
  auto& c=e.cfg;
  int base=m.steps&(P-1),free=e.pool.freeN;
  if(phase[base]>free){
   ++conflicts;
   if(!e.cfg.trim){restore(e);return false;}
   if(e.cfg.dump)e.template step<true>(this);else e.template step<false>(this);
   return true;
  }
  // All grants before the suffix are now affordable. No visible publish,
  // reordering, or freeing at any earlier position can intervene.
  if(e.live.empty()&&(count==c.batch||e.blocked||e.wait.empty())){
   int k=min<i64>(horizon,due()-m.steps);
   // Leave the due launch on the global agenda to retain CSV order.
   if(c.ordered23&&k>1&&m.steps+k==due())--k;
   auto cost=[&](i64 h)->WideTime{
    if(c.fixed)return 5000000LL*h;
    if(c.profile)return c.profile->pure(count,sum/count,h);
    return h*(5000000+40001LL*count+sum)+count*h*(h-1)/2;
   };
   if(i64 end=next_read_ns(e,count<c.batch&&!e.blocked);end>=0){
    i64 delta=end-m.now;
    if(k>1&&cost(k-1)>=delta){
     int l=1,u=k-1;
     while(l<u){int mid=(l+u)/2;if(cost(mid)>=delta)u=mid;else l=mid+1;}
     k=l;
    }
    if(c.ordered23&&k>1&&cost(k)>delta)--k;
   }
   if((i64(free)/count)*P<k){
    int q=free/count,r=free%count,i=0;
    while(r>=phase[(base+i)&(P-1)])r-=phase[(base+i++)&(P-1)];
    k=min(k,q*P+i);
   }
   auto need=[&](int h){return demand(base,h);};
   if(c.dump)for(int t=1;t<=k;t++){
    int f=free-need(t);
    cout<<"S "<<m.steps+t<<" "<<time_after(m.now,cost(t-1))<<" "<<f;
    dump(e,m.steps+t);
    if(t<k)cout<<" F "<<f<<" "<<time_after(m.now,cost(t))<<"\n";
   }
   int n=need(k);
   if(n)e.pool.consume(n);
   m.observe(count,e.pool.freeN);
   m.now=time_after(m.now,cost(k));m.steps+=k;m.generated+=i64(k)*count;m.computed+=i64(k)*count;
   m.pure+=k;
   if(k>1){m.skipped+=k;++m.jumps;}
   if(e.blocked)m.avoided+=k;
   commit(e,k);
   if(c.dump)cout<<" F "<<e.pool.freeN<<" "<<m.now<<"\n";
   e.may_mix=false;
  }else{
   if(horizon>=2&&c.mixed_jump&&c.compound&&e.mixed(horizon))return true;
   MARK(scheduler);
   if(c.dump)e.template step<true>(this);else e.template step<false>(this);
  }
  return true;
 }
 size_t bytes()const{return rows.capacity()*sizeof(Link)+heap.capacity()*sizeof(Event)+buckets.capacity()*sizeof(Bucket)+adjacent.capacity()*sizeof(int)+occupied.capacity()*sizeof(uint64_t);}
 void report(ostream&o)const{
  o<<",\"heap_ops\":"<<heap_ops<<",\"wheel_ops\":"<<wheel_ops;
  o<<",\"calendar_entries\":"<<entries<<",\"calendar_restores\":"<<exits
   <<",\"calendar_moved\":"<<moved<<",\"calendar_paid\":"<<paid<<",\"calendar_rounds\":"<<rounds
   <<",\"calendar_conflicts\":"<<conflicts<<",\"calendar_revoked\":"<<revoked
   <<",\"heap_moves\":"<<heap_moves;
 }
};
