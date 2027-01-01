#pragma once
namespace sfj1 {
struct Target23 {
 i64 first,finish,budget;
 int percent,need;
};
struct Judge23 {
 struct Limit {
  i64 first,finish,latest;
  int misses,allowed;
 };
 vector<Limit> tests;
 bool early=false,stopped=false,failed=false;
 i64 latest=-1;
 int witness=-1;
 void add(const Target23& q,i64 ceiling,int n,int replicas){
  tests.push_back({q.first,q.finish,ceiling/replicas,0,n-q.need});
  latest=max(latest,ceiling/replicas);
 }
 // Each normal ID can consume a miss only once. The first timestamp is
 // immutable even if execution is preempted later.
 void first(int id,i64 delay){
  for(auto& x:tests)if(delay>x.first)miss(x,id);
 }
 void finish(int id,bool ok,i64 ttft,i64 e2e){
  if(!ok){failed=true;witness=id;return;}
  for(auto& x:tests)if(ttft<=x.first&&e2e>x.finish)miss(x,id);
 }
 void miss(Limit& x,int id){
  if(++x.misses!=x.allowed+1||!early)return;
  witness=id;
  if(x.latest==latest){
   latest=-1;
   for(auto& y:tests)if(y.misses<=y.allowed)latest=max(latest,y.latest);
  }
 }
 bool reject(i64 time)const{return early&&(failed||time>latest);}
};
}
