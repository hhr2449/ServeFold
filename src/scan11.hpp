#pragma once
// At most the last paid prompt can receive a partial chunk. Recover its
// rate from one scalar. A paused suffix, if enabled, has no clock or debit.
template<bool Strict, bool Park, bool Exact=false, class E>
bool scan11(E& e,int horizon,int* estimate=nullptr){
 auto &c=e.cfg; auto &m=e.m;
 const int n=e.live.size();
 int group=0;
 if constexpr(requires{E::windowed;}){
  group=e.calendar.count;
  if(group)horizon=min<i64>(horizon,e.calendar.due()-m.steps-1);
 }
 if(horizon<2)return false;
 if(!n||c.budget>65536)return false;
 if constexpr(!Exact)if(policy8.df||e.in.ids||!e.in.widths.empty()||e.blocked)return false;
 if constexpr(Exact)if(n+group<c.batch&&!e.wait.empty()&&!e.blocked&&group+i64(n)*c.chunk<c.budget)return false;
 if constexpr(Strict)if(n<c.batch)return false;
 if(c.mode>=97&&c.mode<=99&&n<c.batch&&!e.wait.empty()){
  if(i64(n)*c.chunk<c.budget){DIAG11(++diag11.loose;)return false;}
  if(c.mode!=97&&e.spare11){DIAG11(++diag11.slack;)return false;}
 }
 ++m.fill_cases;
 bool fixed_pre=false;
 const bool table=c.profile&&(!Exact||c.profile->coef[2]<0);
 int h=min(Exact&&!table?524288:256,horizon),room=c.budget-group,nd=group,db=group,tail=c.chunk,s=0;
 i64 ctx=0,pairs=0,slope=0;
 if constexpr(requires{E::windowed;})ctx=e.calendar.sum;
 for(;s<n && room;++s){
  const auto &d=e.hot[s];
  if constexpr(Exact)if(d.c<d.hi){
   // The first shared publication must run in exact FCFS order.
   int to=P-d.c%P-1;
   h=min(h,to/(d.gap?min(c.chunk,room):1));
   if(h<2)return false;
  }
  if(!d.gap){
   h=min(h,d.left-1);
   if(h<2)return reject11(0);
   ++nd;++db;ctx+=d.c;--room;
   continue;
  }
  if(c.mode==100&&s+1<n)return reject11(3);
  int k=min(c.chunk,room);
  if(c.mode==91&&c.chunk!=INT_MAX&&k<c.chunk)return reject11(3);
  if(d.gap<2*k+2)return reject11(1);
  h=min(h,(d.gap-2)/k);
  if constexpr(Exact)if(c.fixed&&d.c<e.in.rows[e.live[s]].p){
   fixed_pre=true;
   h=min(h,1+(e.in.rows[e.live[s]].p-1-d.c)/k);
   if(h<2)return false;
  }
  tail=k;room-=k;
  // An old output classifies a one-token recomputation as decode only
  // for the clock. The row still does NOT produce output in this window.
  if(k==1&&e.qs[e.live[s]].out){++db;ctx+=d.c;}
  else{pairs+=i64(k)*(2LL*d.c+k+1)/2;slope+=i64(k)*k;}
 }
 if constexpr(!Park)if(s<n)return reject11(2);
 if constexpr(Strict)if(!room)return reject11(3);
 if(nd==s+group)return reject11(4);
 if(room&&n+group<c.batch&&!e.wait.empty()&&!(Exact&&e.blocked))return reject11(5);
 const int tokens=c.budget-room,free=e.pool.freeN;
 auto rate=[&](int i){return !e.hot[i].gap?1:(i==s-1?tail:c.chunk);};
 auto need=[&](int t){
  int q=0;
  if constexpr(requires{E::windowed;})if(group)q=e.calendar.demand(m.steps,t);
  for(int i=0;i<s;++i)
   q+=(t*rate(i)+(unsigned(e.hot[i].c-1)&(P-1)))/P;
  return q;
 };
 // In a streamed FCFS prefix, uninspected newcomers cannot affect a full,
 // fully paid or blocked round. Keep their original send times in the input.
 bool inspect=true;
 if constexpr(requires{E::windowed;})
  inspect=room&&n+group<c.batch&&!e.blocked;
 i64 delta=next_read_ns(e,inspect)-m.now;
 auto analytic=[&](i64 t)->WideTime{
  if constexpr(Exact)if(c.profile)return c.profile->window(t,tokens,db,ctx,pairs,slope);
  if constexpr(Exact)if(c.fixed)return 5000000LL*t*(fixed_pre+(nd>0));
  return (5000000LL+40000LL*tokens+ctx+db+pairs)*t+(slope+db)*t*(t-1)/2;
 };
 WideTime prefix[257];
 PHASE(forecast);
 if(table){
  prefix[0]=0;
  for(int t=0;t<h;++t){
   prefix[t+1]=prefix[t]+c.profile->mixed(tokens,db,ctx+i64(t)*db,pairs+t*slope);
   if(delta>=0&&prefix[t+1]>=delta){
    if(t+1<h)++m.fill_arrival;
    h=t+1;break;
   }
  }
 }else if(delta>=0&&analytic(h-1)>=delta){
  int l=1,u=h-1;
  while(l<u){int t=(l+u)/2;if(analytic(t)>=delta)u=t;else l=t+1;}
  ++m.fill_arrival;h=l;
 }
 MARK(jump);
 if(h<2)return reject11(6);
 if(i64(tokens)*h>i64(free)*P){
  h=min(h,int((i64(free)+s+group)*P/tokens));
  if(h<2){++m.fill_capacity;return reject11(7);}
 }
 int cost=need(h);
 if(cost>free){
  ++m.fill_capacity;
  if(Exact||c.mode==90){
   // For constant rates D(t+P)=D(t)+tokens. The first infeasible
   // round lies within one period of the last safe whole period.
   int l=Exact?(free/tokens)*P:0,u=Exact?min(h-1,l+P-1):h-1;
   while(l<u){int mid=(l+u+1)/2;if(need(mid)<=free)l=mid;else u=mid-1;}
   h=l;
  }else h=int((i64(free)-s)*P/tokens);
  if(h<2)return reject11(7);
  cost=need(h);assert(cost<=free);
 }
 if(estimate){*estimate=h;return true;}
 if constexpr(requires{E::windowed;})if(c.envelope){
  int used=group;
  for(int i=0;i<s;i++){
   int k=rate(i);
   if(e.hot[i].gap)e.certificate.test(used,k,e.hot[i].gap);
   used+=k;
  }
  // During a jump with no spare budget there may be uninspected arrivals.
  e.certificate.round(tokens,!room&&(s<n||(!e.blocked&&n+group<c.batch)));
 }
 auto dt=[&](int t){return table?prefix[t]:analytic(t);};
 if(c.dump==1)for(int t=1;t<=h;++t){
  int left=free-need(t);
  cout<<"S "<<m.steps+t<<" "<<time_after(m.now,dt(t-1))<<" "<<left;
  if constexpr(requires{E::windowed;})if(group)e.calendar.dump(e,m.steps+t);
  for(int i=0;i<s;++i)
   cout<<" "<<e.external_id(e.live[i])<<","<<rate(i)<<","<<e.hot[i].c+rate(i)*t<<",-1";
  cout<<" F "<<left<<" "<<time_after(m.now,dt(t))<<"\n";
 }
 DIAG11(diag11.unit_recompute+=h*(db-nd);)
 DIAG11(diag11.record(e,h,s,nd,tokens,cost,time_after(0,dt(h)));)
 MARK(cache);
 if(cost)e.pool.consume(cost);
 MARK(state);
 for(int i=0;i<s;++i){
  auto &d=e.hot[i];
  if(!d.gap){d.c+=h;d.left-=h;continue;}
  auto &r=e.qs[e.live[i]];
  int k=rate(i);
#ifdef SF_ROUTING18
  // The fixed clock bounds h at the last grant starting in the prompt.
  if(c.fixed&&r.out&&d.c>=e.in.rows[e.live[i]].p)e.prefill_delta22-=i64(h)*k;
#endif
  d.c+=h*k;d.gap-=h*k;
  r.c=d.c;r.computed+=h*k;r.grant=k;r.hit=-1;
 }
 if constexpr(Exact)if(e.blocked&&room){m.avoided+=h;m.guard_jumps+=h;}
 e.spare11=room>0;
 ++m.fill_runs;m.fill_rounds+=h;m.fill_visits+=i64(h)*s;
 m.fill_wait+=e.wait.empty()?0:h;m.fill_mixed+=nd?h:0;
 m.computed+=i64(tokens)*h;m.generated+=i64(nd)*h;m.steps+=h;m.now=time_after(m.now,dt(h));
 ++m.jumps;m.skipped+=h;m.visits+=s;
 if constexpr(requires{E::windowed;})if(group){
  m.observe(group+n,e.pool.freeN);
  e.calendar.commit(e,h);
 }
 return true;
}

