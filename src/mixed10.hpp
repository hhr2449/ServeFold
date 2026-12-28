#pragma once
// A shared grant horizon for a stable FCFS window. No oracle/event labels.
// Seg uses the decoder spans of 79. The other instantiation uses only 71's Hot[].
template<bool Seg,class E>
bool advance_mixed(E&e,int horizon){
 auto &c=e.cfg;auto &m=e.m;auto &live=e.live;
 const int n=int(live.size());
 if(!n||policy8.df||e.in.ids||!e.in.widths.empty()||(c.profile&&c.mode<92)||e.blocked)return false;
 // Keep the analytic path within the integer clock range (including cost at h).
 if(c.budget>65536)return false;
 int h=min(256,horizon),room=c.budget,nd=0,covered=0;
 int grant[64]; // zero means a scalar decoder, positive is the actual FCFS rate
 int db=0; i64 ctx=0,pairs=0,quadratic=0;
 i64 first=5000000,slope=0;
 ++m.fill_cases;
 for(int i=0;i<n;){
  if(!room)return false;
  if constexpr(Seg)if(e.begins(i)){
   auto &s=e.span[i];
   if(room<s.n)return false;
   h=int(min<i64>(h,s.first_due-m.steps-1));if(h<2)return false;
   if(c.profile){db+=s.n;ctx+=s.sum(m.steps);}
   nd+=s.n;covered+=s.n;room-=s.n;
   first+=s.sum(m.steps)+40001LL*s.n;slope+=s.n;i+=s.n;
   continue;
  }
  int gap,pos,left=0;
  if constexpr(Seg){
   int j=live[i];auto &r=e.qs[j];pos=r.c;
   gap=e.in.rows[j].p+r.out-pos;
   if(r.out&&gap==1){gap=0;left=e.target(j)-r.out;}
  }else{
   auto &d=e.hot[i];pos=d.c;gap=d.gap;left=d.left;
  }
  if(gap){
   if(c.mode==102&&i+1<n)return false;
   int rate=min(c.chunk,room);
   // Leave even a one-token boundary to step(): a recompute can turn into
   // a decoder there without producing a token. Same rule in both backends.
   if(gap-2<2*rate)return false;
   h=min(h,(gap-2)/rate);
   grant[i]=rate;room-=rate;
   first+=i64(rate)*(40000LL+pos)+i64(rate)*(rate+1)/2;
   slope+=i64(rate)*rate;
   if(c.profile){
    if(rate==1&&e.qs[live[i]].out){++db;ctx+=pos;}
    else{pairs+=i64(rate)*(2LL*pos+rate+1)/2;quadratic+=i64(rate)*rate;}
   }
  }else{
   h=min(h,left-1);if(h<2)return false;
   if(c.profile){++db;ctx+=pos;}
   ++nd;grant[i]=0;--room;
   first+=40001LL+pos;++slope;
  }
  ++i;
 }
 if(nd==n)return false;
 if(room&&n<c.batch&&!e.wait.empty())return false;
 const int tokens=c.budget-room;
 WideTime table[257];
 auto dt=[&](i64 t){return c.profile?table[t]:first*t+slope*t*(t-1)/2;};
 // Stop after the round crossing an arrival, even if the batch is full.
 i64 to_arrival=event_ns(e.next())-m.now;
 if(c.profile){
  table[0]=0;
  for(int t=0;t<h;++t){
   table[t+1]=table[t]+c.profile->mixed(tokens,db,ctx+i64(t)*db,pairs+t*quadratic);
   if(to_arrival>=0&&table[t+1]>=to_arrival){
    if(t+1<h)++m.fill_arrival;
    h=t+1;break;
   }
  }
  if(h<2)return false;
 }else if(to_arrival>=0&&dt(h-1)>=to_arrival){
  int a=1,b=h-1;
  while(a<b){int z=(a+b)/2;if(dt(z)>=to_arrival)b=z;else a=z+1;}
  ++m.fill_arrival;h=a;if(h<2)return false;
 }
 int f=e.pool.freeN;
 // Ceilings over n rows can change the linear page estimate by < n.
 if(i64(tokens)*h>i64(f)*P){
  int bound=int((i64(f)+n)*P/tokens);
  if(bound<2){++m.fill_capacity;return false;}
  h=min(h,bound);
 }
 auto need=[&](int t){
  int pages10=0;
  for(int i=0;i<n;){
   if constexpr(Seg)if(e.begins(i)){
    auto &s=e.span[i];pages10+=t/P*s.n;
    for(int p=0;p<t%P;++p)pages10+=s.phase[(m.steps+p)&(P-1)];
    i+=s.n;continue;
   }
   int pos;
   if constexpr(Seg)pos=e.qs[live[i]].c;
   else pos=e.hot[i].c;
   int d=t*max(1,grant[i]);
   pages10+=(d+(unsigned(pos-1)&(P-1)))/P;++i;
  }
  return pages10;
 };
 int cost=need(h);
 if(cost>f){
  // A shorter, conservatively safe window suffices. Never pay a partial grant.
  ++m.fill_capacity;
  h=int((i64(f)-n)*P/tokens);if(h<2)return false;
  cost=need(h);assert(cost<=f);
 }
 if(c.dump==1){
  for(int t=1;t<=h;t++){
   int left=f-need(t);
   cout<<"S "<<m.steps+t<<" "<<time_after(m.now,dt(t-1))<<" "<<left;
   for(int i=0;i<n;){
    if constexpr(Seg)if(e.begins(i)){
     int end=i+e.span[i].n;
     for(;i<end;i++){
      int j=live[i];
      cout<<" "<<j<<",1,"<<e.qs[j].c+e.lag(i)+t<<",-1";
     }
     continue;
    }
    int j=live[i],d=max(1,grant[i]),pos;
    if constexpr(Seg)pos=e.qs[j].c;
    else pos=e.hot[i].c;
    cout<<" "<<j<<","<<d<<","<<pos+t*d<<",-1";++i;
   }
   cout<<" F "<<left<<" "<<time_after(m.now,dt(t))<<"\n";
  }
 }
 DIAG11(diag11.record(e,h,n,nd,tokens,cost,time_after(0,dt(h)));)
 if(cost)e.pool.consume(cost);
 for(int i=0;i<n;){
  if constexpr(Seg)if(e.begins(i)){i+=e.span[i].n;continue;}
  int rate=grant[i],dist=h*max(1,rate);
  if constexpr(!Seg){
   auto &d=e.hot[i];d.c+=dist;
   if(!rate){d.left-=h;++i;continue;}
   d.gap-=dist;
  }
  auto &r=e.qs[live[i]];
  r.c+=dist;r.computed+=dist;r.grant=max(1,rate);r.hit=-1;
  if(!rate)r.out+=h;
  ++i;
 }
 ++m.fill_runs;m.fill_rounds+=h;m.fill_visits+=i64(h)*n;
 m.fill_wait+=e.wait.empty()?0:h;m.fill_mixed+=nd?h:0;m.group_fill+=i64(h)*covered;
 m.computed+=i64(tokens)*h;m.generated+=i64(nd)*h;m.steps+=h;m.now=time_after(m.now,dt(h));
 ++m.jumps;m.skipped+=h;m.visits+=n;
 return true;
}
