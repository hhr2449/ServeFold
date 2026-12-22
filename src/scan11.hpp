#pragma once
// At most the last paid prompt can receive a partial chunk. Recover its
// rate from one scalar. A paused suffix, if enabled, has no clock or debit.
template<bool Strict, bool Park, class E>
bool scan11(E& e,int horizon){
 auto &c=e.cfg; auto &m=e.m;
 const int n=e.live.size();
 if(!n||policy8.df||e.in.ids||!e.in.widths.empty()||e.blocked||c.budget>65536)return false;
 if constexpr(Strict)if(n<c.batch)return false;
 if(c.mode>=97&&c.mode<=99&&n<c.batch&&!e.wait.empty()){
  if(i64(n)*c.chunk<c.budget){DIAG11(++diag11.loose;)return false;}
  if(c.mode!=97&&e.spare11){DIAG11(++diag11.slack;)return false;}
 }
 ++m.fill_cases;
 int h=min(256,horizon),room=c.budget,nd=0,db=0,tail=c.chunk,s=0;
 i64 ctx=0,pairs=0,slope=0;
 for(;s<n && room;++s){
  const auto &d=e.hot[s];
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
  tail=k;room-=k;
  // An old output classifies a one-token recomputation as decode only
  // for the clock. The row still does NOT produce output in this window.
  if(k==1&&e.qs[e.live[s]].out){++db;ctx+=d.c;}
  else{pairs+=i64(k)*(2LL*d.c+k+1)/2;slope+=i64(k)*k;}
 }
 if constexpr(!Park)if(s<n)return reject11(2);
 if constexpr(Strict)if(!room)return reject11(3);
 if(nd==s)return reject11(4);
 if(room&&n<c.batch&&!e.wait.empty())return reject11(5);
 const int tokens=c.budget-room,free=e.pool.freeN;
 auto rate=[&](int i){return !e.hot[i].gap?1:(i==s-1?tail:c.chunk);};
 auto need=[&](int t){
  int q=0;
  for(int i=0;i<s;++i)
   q+=(t*rate(i)+(unsigned(e.hot[i].c-1)&15))/16;
  return q;
 };
 const i64 delta=e.next().first-m.now;
 auto analytic=[&](i64 t){
  return (5000000LL+40000LL*tokens+ctx+db+pairs)*t+(slope+db)*t*(t-1)/2;
 };
 i64 prefix[257];
 if(c.profile){
  prefix[0]=0;
  for(int t=0;t<h;++t){
   prefix[t+1]=prefix[t]+c.profile->mixed(tokens,db,ctx+i64(t)*db,pairs+t*slope);
   if(prefix[t+1]>=delta){
    if(t+1<h)++m.fill_arrival;
    h=t+1;break;
   }
  }
 }else if(analytic(h-1)>=delta){
  int l=1,u=h-1;
  while(l<u){int t=(l+u)/2;if(analytic(t)>=delta)u=t;else l=t+1;}
  ++m.fill_arrival;h=l;
 }
 if(h<2)return reject11(6);
 if(i64(tokens)*h>i64(free)*P){
  h=min(h,int((i64(free)+s)*P/tokens));
  if(h<2){++m.fill_capacity;return reject11(7);}
 }
 int cost=need(h);
 if(cost>free){
  ++m.fill_capacity;
  if(c.mode==90){
   int l=0,u=h-1;
   while(l<u){int mid=(l+u+1)/2;if(need(mid)<=free)l=mid;else u=mid-1;}
   h=l;
  }else h=int((i64(free)-s)*P/tokens);
  if(h<2)return reject11(7);
  cost=need(h);assert(cost<=free);
 }
 auto dt=[&](int t){return c.profile?prefix[t]:analytic(t);};
 if(c.dump==1)for(int t=1;t<=h;++t){
  int left=free-need(t);
  cout<<"S "<<m.steps+t<<" "<<m.now+dt(t-1)<<" "<<left;
  for(int i=0;i<s;++i)
   cout<<" "<<e.live[i]<<","<<rate(i)<<","<<e.hot[i].c+rate(i)*t<<",-1";
  cout<<" F "<<left<<" "<<m.now+dt(t)<<"\n";
 }
 DIAG11(diag11.unit_recompute+=h*(db-nd);)
 DIAG11(diag11.record(e,h,s,nd,tokens,cost,dt(h));)
 if(cost)e.pool.consume(cost);
 for(int i=0;i<s;++i){
  auto &d=e.hot[i];
  if(!d.gap){d.c+=h;d.left-=h;continue;}
  auto &r=e.qs[e.live[i]];
  int k=rate(i);
  d.c+=h*k;d.gap-=h*k;
  r.c=d.c;r.computed+=h*k;r.grant=k;r.hit=-1;
 }
 e.spare11=room>0;
 ++m.fill_runs;m.fill_rounds+=h;m.fill_visits+=i64(h)*s;
 m.fill_wait+=e.wait.empty()?0:h;m.fill_mixed+=nd?h:0;
 m.computed+=i64(tokens)*h;m.generated+=i64(nd)*h;m.steps+=h;m.now+=dt(h);
 ++m.jumps;m.skipped+=h;m.visits+=s;
 return true;
}

