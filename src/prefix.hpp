// Prefixes always follow live[]. The first 'fixed' rows will never publish
// another shared page. For the temporary suffix, stop before its first event.
struct SummaryPrefix{
 int n=0;
 i64 sum=0,earliest=INT64_MAX,due[64]{};
 int phase[P]{};
};
struct LimitedPrefix: SummaryPrefix {
 int fixed=0;
 i64 until=INT64_MAX;
};
struct OrderedPrefix: LimitedPrefix {
 uint64_t publishers=0;
 uint8_t slot_phase[64]{};
};
struct Relative{
 int n=0;
 uint32_t offset[64]{},end[64]{};
 i64 sum=0,earliest=INT64_MAX; // scratch only during one ordinary round
};
struct NoPrefix {};
using Prefix=conditional_t<Dense,Relative,conditional_t<Sparse,OrderedPrefix,conditional_t<Limited,LimitedPrefix,SummaryPrefix>>>;
[[no_unique_address]] conditional_t<Group,Prefix,NoPrefix> front;
int front_size()const{if constexpr(Group)return front.n;else return 0;}
int context_at(int i)const{return int(front.offset[i]+uint32_t(m.steps));}
int remaining_at(int i)const{return int(front.end[i]-uint32_t(m.steps));}
int missing(int i)const{
 if constexpr(Group)if(i<front.n){
  int j=live[i];
  if constexpr(Dense)return context_at(i)-qs[j].c;
  else return int(target(j)-(front.due[i]-m.steps))-qs[j].out;
 }
 return 0;
}
void schedule(int i,int c){
 front.publishers|=uint64_t(1)<<i;
 front.until=min(front.until,m.steps+P-c%P);
}
void attach(int j){
 if(cfg.mode==41)return;
 auto &r=qs[j];const auto &a=in.rows[j];
 if(!r.out||r.c!=a.p+r.out-1)return;
 bool shared=r.c/P<a.shared;
 if constexpr(Limited){
  if(!shared&&front.fixed==front.n)++front.fixed;
  if(shared){
   int left=P-r.c%P;
   // Before the next shared page is exposed (or a reader revokes the deferral).
   if(Kind==Window||r.c/P<r.eager){
    if constexpr(Sparse)schedule(front.n,r.c);
    else{
     if(left==1)return;
     front.until=min(front.until,m.steps+left);
    }
   }
   if(front.fixed==front.n)++m.temp_started;
  }
 }else if(shared)return;
#ifdef TRACK
 ++m.group_attached;
#endif
 auto due=m.steps+target(j)-r.out;
 if constexpr(Dense){
  front.offset[front.n]=uint32_t(r.c)-uint32_t(m.steps);
  front.end[front.n++]=uint32_t(due);
 }else{
  if constexpr(Sparse)front.slot_phase[front.n]=(m.steps-r.c)&(P-1);
  front.due[front.n++]=due;
  front.earliest=min(front.earliest,due);
  front.sum+=r.c;++front.phase[(m.steps-r.c)&(P-1)];
 }
}
int remove_member(int i){
 auto &r=qs[live[i]];
 int delta;
 if constexpr(Dense)delta=context_at(i)-r.c;
 else delta=int(target(r.id)-(front.due[i]-m.steps))-r.out;
 assert(delta>=0);
 r.out+=delta;r.c+=delta;r.computed+=delta;
 if(delta){r.hit=-1;r.grant=1;}
 if constexpr(!Dense){
  front.sum-=r.c;--front.phase[(m.steps-r.c)&(P-1)];
 }
 return r.c%P==0;
}
void restore_suffix(){
 if constexpr(Sparse)front.publishers=0;
 m.temp_restored+=front.n-front.fixed;
 while(front.n>front.fixed)remove_member(--front.n);
 front.until=INT64_MAX;
 front.earliest=INT64_MAX;
 for(int i=0;i<front.n;i++)front.earliest=min(front.earliest,front.due[i]);
}
int prefix_pages(int n)const{
 int v=0;
 if constexpr(Dense){
  for(int i=0;i<front.n;i++){int c=context_at(i);v+=pages(c+n)-pages(c);}
 }else if constexpr(Group){
  v=n/P*front.n;
  for(int i=0;i<n%P;i++)v+=front.phase[(m.steps+i)%P];
 }
 return v;
}
void pay_front(int count){
 if(!count)return;
#ifdef TRACK
 m.group_calls+=Kind==Individual?count:1;
 m.group_pages+=count;
#endif
 if constexpr(Kind==Individual){for(int i=0;i<count;i++)pool.consume(1);}
 else pool.consume(count);
}
void revoke(int &need,int &finish,bool &rescan,vector<int>&evicted,bool&pure){
  int id=live.back();
  if(int(live.size())==front.n){
   int i=--front.n;
   if constexpr(Sparse){
    front.publishers&=~(uint64_t(1)<<i);
    if(!front.publishers)front.until=INT64_MAX;
   }
   need-=remove_member(i);
   if constexpr(Dense){
    front.sum-=context_at(i);finish-=remaining_at(i)==1;
   }else rescan|=front.due[i]==front.earliest;
   if constexpr(Limited)if(front.n<=front.fixed){
    front.fixed=front.n;front.until=INT64_MAX;
   }
   ++m.group_victims;
  }
  live.pop_back();
  if(cfg.dump)evicted.push_back(id);
  m.reprocessed+=qs[id].c;m.end_lease(qs[id]);
  pool.release(qs[id],cfg.apc);
  qs[id].preempt++;m.evict++;wait.push_front(id);pure=blocked=false;
}
void refresh_finish(){
 front.earliest=INT64_MAX;
 for(int i=0;i<front.n;i++)front.earliest=min(front.earliest,front.due[i]);
}
// Pay exactly the earlier allocations before each
// publication. No completion or admission is observable inside this walk.
void calendar_step(int need,vector<int>&evicted,bool&pure){
 bool rescan=false;int finish=0;
 ++m.temp_expired;
 front.until=INT64_MAX;
 int begin=0;
 for(uint64_t bits=front.publishers;bits;bits&=bits-1){
  int i=countr_zero(bits);
  if constexpr(Kind==Ordered)if(i>=front.n)break;
  int j=live[i];
  auto &r=qs[j];auto &a=in.rows[j];int c=r.c+missing(i);
  int left=P-c%P;
  if(left>1){
   front.until=min(front.until,m.steps+left);
   continue;
  }
  int prior=0;
  if(need){
#ifdef TRACK
   m.event_scans+=i-begin;
#endif
   for(int h=begin;h<i;h++)prior+=front.slot_phase[h]==m.steps%P;
   if constexpr(Kind==Ordered){
    // Only victims after i can be revoked without changing prior. If i
    // itself is evicted, all later observations are gone as well.
    while(prior>pool.freeN){
     int paid=pool.freeN;
     pay_front(paid);need-=paid;prior-=paid;
#ifdef TRACK
     m.event_paid+=paid;
#endif
     revoke(need,finish,rescan,evicted,pure);
     if(i>=front.n)break;
    }
    if(i>=front.n)break;
   }
   pay_front(prior);need-=prior;begin=i+1;
#ifdef TRACK
   m.event_paid+=prior;
#endif
  }
  ++m.event_rows;
  if(blocked){
   if(!cfg.gap||(gap_key>=0&&c/P==gap_depth&&edge_at(a,gap_depth)==gap_key)){
    blocked=false;++m.wake_pub;
   }else ++m.ignored_pub;
  }
  int z=(c+1)/P;assert(z<=r.eager);
  pool.publish_to(a,r,z);
  if(z==r.eager)front.publishers&=~(uint64_t(1)<<i);
  else front.until=min(front.until,m.steps+1+P);
 }
 if constexpr(Kind==Ordered){
  while(need>pool.freeN){
   int paid=pool.freeN;pay_front(paid);need-=paid;
   revoke(need,finish,rescan,evicted,pure);
  }
  if(rescan)refresh_finish();
 }
 pay_front(need);
}
void reserve_front(vector<int>&evicted,bool&pure){
 if constexpr(Sparse)if(front.until<=m.steps+1){
  int n=front.phase[m.steps%P];
  if(n>pool.freeN)++m.event_short;
  if(Kind==Ordered||n<=pool.freeN){calendar_step(n,evicted,pure);return;}
  // No token of this round has been charged. Keep the permanent prefix.
  ++m.event_fallback;restore_suffix();
 }
 int need=0,finish=0;
 if constexpr(Dense){
  // B and C rebuild identical reductions on each step and jump attempt.
  int sum=0;
  for(int i=0;i<front.n;i++){
   int c=context_at(i);
   need+=!(c&(P-1));sum+=c;finish+=remaining_at(i)==1;
  }
  front.sum=sum;
 }else need=front.phase[m.steps%P];
 bool rescan=false;
 while(need>pool.freeN){
#ifdef TRACK
  ++m.group_short;
#endif
  int paid=pool.freeN;pay_front(paid);need-=paid;
  revoke(need,finish,rescan,evicted,pure);
 }
 pay_front(need);
 if constexpr(Dense)front.earliest=finish?m.steps+1:INT64_MAX;
 else if(rescan)refresh_finish();
}
int retire_front(){
 if(front.earliest>m.steps)return front.n;
 int write=0,fixed=0;front.earliest=INT64_MAX;
 [[maybe_unused]] uint64_t bits=0;
#ifdef TRACK
 m.group_scan+=front.n;
#endif
 for(int i=0;i<front.n;i++){
  bool done;
  if constexpr(Dense)done=remaining_at(i)==0;
  else done=front.due[i]==m.steps;
  if(done){
   int j=live[i];remove_member(i);
   auto &r=qs[j];r.end=m.now;m.e2e+=m.now-r.ts;m.done++;
   m.end_lease(r);pool.release(r,cfg.apc);blocked=false;complete(j);
  }else{
   if constexpr(Dense){
    front.offset[write]=front.offset[i];front.end[write]=front.end[i];
   }else{
    front.earliest=min(front.earliest,front.due[i]);
    front.due[write]=front.due[i];
   }
   if constexpr(Limited)fixed+=i<front.fixed;
   if constexpr(Sparse){
    bits|=((front.publishers>>i)&1)<<write;
    front.slot_phase[write]=front.slot_phase[i];
   }
   live[write++]=live[i];
  }
 }
 front.n=write;
 if constexpr(Sparse){
  front.publishers=bits;
  if(!bits)front.until=INT64_MAX;
 }
 if constexpr(Limited){
  front.fixed=fixed;
  if(fixed==write)front.until=INT64_MAX;
 }
 return write;
}
#ifdef AUDIT
void snapshot(){
 if constexpr(Group){
  int delta[64];
  for(int i=0;i<front.n;i++){
   auto &r=qs[live[i]];delta[i]=missing(i);r.c+=delta[i];r.out+=delta[i];
  }
  audit_state(*this);
  for(int i=0;i<front.n;i++){
   auto &r=qs[live[i]];r.c-=delta[i];r.out-=delta[i];
  }
 }else audit_state(*this);
}
#endif
