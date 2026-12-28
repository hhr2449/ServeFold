#pragma once
// i15 HotEngine::jump has checked the entire active set. Every row has
// gap==0 and survives without a shared publication for k more rounds.
// Used only by the single synchronous RR grid, with physical work <=40960
// per request and no externally observable grant or reservation callbacks.
template<class Engine>
bool native_d22(Engine& e,int b,int sum,int k,const int* count,i64* stop,bool full){
 auto& cfg=e.cfg;
 auto& fees=*cfg.fees;
 auto& m=e.m;
 if(!fees.can_span22()||cfg.dump||cfg.envelope||cfg.policy_event>=0||
    cfg.calendar||cfg.mixed_jump||cfg.reserve!=1||cfg.budget<b)return false;

 // The first partially payable round belongs to step(), including its
 // FCFS grant order, victim selection and any resulting readmissions.
 const int q=e.pool.freeN/b;
 int r=e.pool.freeN%b,s=0;
 while(r>=count[s])r-=count[s++];
 const i64 affordable=i64(q)*P+s;
 if(affordable<k){k=int(affordable);stop=&m.stop_capacity;}
 if(k<2){++*stop;return false;}

 // No speculative quote. If the first charge already reaches an arrival,
 // commit exactly that round and let Ready evaluate the raw ms next.
 const i64 end=next_read_ns(e,!full&&e.wait.empty());
 const i64 capacity=i64(cfg.cap)*P;
 for(int j=0;j<k;++j){
  auto fee=fees.decode_round22(b,sum+i64(j)*b,capacity,&e.clipped22);
  m.now=e.clock22.add(fee);
  if(end>=0&&(m.now>=end||e.clock22.reached(end))){
   if(j+1<k){k=j+1;stop=&m.stop_arrival;}
   break;
  }
 }
 ++*stop;

 // No allocation can fail inside the committed prefix. The free list
 // loses the same ordered prefix as it would with one consume per page.
 e.pool.consume(k/P*b+accumulate(count,count+k%P,0));
 for(int i=0;i<b;++i){e.hot[i].c+=k;e.hot[i].left-=k;}
 e.spare11=cfg.budget>b;e.may_mix=false;
 m.generated+=i64(k)*b;m.computed+=i64(k)*b;
 m.pure+=k;m.steps+=k;m.visits+=b;
 if(e.blocked&&e.spare11)m.avoided+=k;
 if(k>1){
  ++m.jumps;m.skipped+=k;
  if(e.blocked)m.guard_jumps+=k;
 }
 return true;
}
