#pragma once
#include "sim.hpp"

// All requests are present at t=0, no caching, full input admission, synthetic clock.
struct LengthOnly {
 struct Task { int id,p,d,c=0,out=0; i64 ts=0,first=-1,end=-1,admit=-1,hits=0,computed=0; int preempt=0; };
 Stats m;
 Conf cfg;
 int freeN;
 vector<Task> qs;
 vector<Task*> live;
 deque<Task*> wait;
 explicit LengthOnly(const Input& x,Conf config):cfg(config),freeN(cfg.cap){
  assert(!cfg.apc && !cfg.profile && cfg.reserve && cfg.budget>=cfg.batch);
  qs.reserve(x.rows.size());live.reserve(cfg.batch);
  for(auto &a:x.rows){
   assert(a.tree==-1 && !a.ts && pages(a.p+a.d-1)<=cfg.cap);
   qs.push_back({(int)qs.size(),a.p,a.d});
   wait.push_back(&qs.back());
   m.outRest+=a.d-1;
  }
 }
 bool jump(){
  int b=live.size();
  if(!b)return false;
  if(b<cfg.batch&&!wait.empty()&&pages(wait.front()->p+wait.front()->out)<=freeN)return false;
  int count[P]={},h=INT32_MAX;
  i64 cost=5000000+40000*b;
  for(auto r:live){
   if(!r->out||r->c!=r->p+r->out-1)return false;
   h=min(h,r->d-r->out-1);
   if(h<2)return false;
   ++count[pages(r->c)*P-r->c];
   cost+=r->c+1;
  }
  int left=freeN%b,s=0;
  while(left>=count[s])left-=count[s++];
  h=min(h,freeN/b*P+s);
  if(h<2)return false;
  freeN-=h/P*b+accumulate(count,count+h%P,0);
  for(auto r:live){r->computed+=h;r->out+=h;r->c+=h;}
  m.now=time_after(m.now,cost*h+i64(b)*h*(h-1)/2);m.steps+=h;m.pure+=h;m.computed+=i64(b)*h;
  m.jumps++;m.skipped+=h;m.visits+=b;
  return true;
 }
 void step(){
  i64 dt=5000000;
  int room=cfg.budget,nr=live.size(),s=0;
  bool pure=true;
  auto advance=[&](Task*r,int k){
   freeN-=pages(r->c+k)-pages(r->c);
   dt+=40000LL*k+i64(k)*(2*r->c+k+1)/2;
   r->computed+=k;r->c+=k;room-=k;
  };
  for(;s<(int)live.size()&&room;s++){
   auto r=live[s];
   int k=min(room,r->p+r->out-r->c),need=pages(r->c+k)-pages(r->c);
   while(need>freeN){
    auto t=live.back();live.pop_back();wait.push_front(t);
    freeN+=pages(t->c);t->c=0;t->preempt++;
    pure=false;m.evict++;
    if(t==r)break;
   }
   if(s>=(int)live.size())break;
   if(!r->out||r->c!=r->p+r->out-1)pure=false;
   advance(r,k);
  }
  if(nr==(int)live.size())while(room&&s<cfg.batch&&!wait.empty()){
   auto r=wait.front();m.checks++;
   if(pages(r->p+r->out)>freeN)break;
   wait.pop_front();live.push_back(r);s++;
   pure=false;m.admit++;if(r->admit<0)r->admit=m.now;
   advance(r,min(room,r->p+r->out));
  }
  assert(s>0);
  m.now=time_after(m.now,dt);m.steps++;m.pure+=pure;m.computed+=cfg.budget-room;m.visits+=s;
  int w=0;
  for(int i=0;i<(int)live.size();i++){
   auto r=live[i];
   if(i<s&&r->c==r->p+r->out){
    if(!r->out){r->first=m.now;}
    if(++r->out==r->d){
     r->end=m.now;m.done++;
     freeN+=pages(r->c);continue;
    }
   }
   live[w++]=r;
  }
  live.resize(w);
 }
 void run(){
  while(!wait.empty()||!live.empty())if(!jump())step();
  m.client=m.done; m.generated=m.outRest+m.done;
  assert(m.done==(int)qs.size() && freeN==cfg.cap);
 }
};
