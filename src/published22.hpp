#pragma once
// Reference TP1 bridge. Cache keys visible to a router come from the last
// completed step. An in-flight step has already mutated the native pool.
struct Published22 {
 vector<int> prior;
 template<class Engine> void before_step(const Engine& x,int groups){
  if constexpr(Engine::shared){
   prior.resize(groups);
   const auto& pool=x.pool;
   for(int g=0;g<groups;g++){
    int idx=pool.first[g];
    if(idx>=0)prior[g]=pool.groups[g].R;
    else{
     const auto& pages=pool.details[~idx].pages;
     int n=0;
     while(n<int(pages.size())&&pages[n].first)++n;
     prior[g]=n;
    }
   }
  }
 }
 template<class Engine> int read(Engine& x,const Input& input,int id,i64 sample)const{
  if constexpr(!Engine::shared)return 0;
  if(x.m.now<=sample)return x.resident(id);
  const auto& row=input.rows[id];
  int limit=min(row.shared,(row.p-1)/P),seen=0;
  for(auto [g,end]:row.runs){
   if(seen>=limit)break;
   int want=min(limit,end)-seen;
   if(prior[g]<want)return seen+prior[g];
   seen+=want;
  }
  return seen;
 }
};
