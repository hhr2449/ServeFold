#pragma once
#include "kernel.hpp"

// A candidate can be the mandatory first user only if it is the first user
// in the topological input. Parallel users and independent roots are eligible.
inline void Input::layout(const string& rule){
 bool ordered=rule=="order",filter=ordered||rule=="dep";
 if(!filter&&rule!="all"&&rule!="skip"&&rule!="retry"&&rule!="tip"&&rule!="combo"&&rule!="pair")
  throw invalid_argument("unknown cut rule");
 auto start=Clock::now();
 int n=widths.size();
 vector<int> first(n,-1),freq(n);
 vector<char> mixed(n),linear(size.size());
 if(filter)for(int t=0;t<(int)size.size();++t)linear[t]=roots[t].size()==1;
 vector<pair<int,int>> candidates;
 for(int j=0;j<(int)rows.size();++j){
  auto &a=rows[j];int m=(a.p-1)/P;
  if(filter&&a.tree>=0&&a.after.size()>1)linear[a.tree]=false;
  for(auto [e,end]:a.runs){
   if(!freq[e]++)first[e]=j;
   if(rows[first[e]].tree!=a.tree)mixed[e]=true;
   if(!merged.empty()&&(merged[e]&1))continue;
   if(end-widths[e]<m&&m<end){
    if(!filter&&rule!="all"){
     if(first[e]==j)continue;
     bool tip=a.p%P==0&&end==m+1;
     bool retry=a.tree>=0&&j&&a.tree==rows[j-1].tree&&a.p==rows[j-1].p;
     if(rule=="tip"&&!tip)continue;
     if(rule=="retry"&&!retry)continue;
     if(rule=="combo"&&!tip&&!retry)continue;
     if(rule=="pair"&&!tip&&a.p!=rows[first[e]].p)continue;
    }
    candidates.emplace_back(j,e);
   }
  }
 }
 vector<pair<int,int>> cuts;
 vector<int> mark,stack;
 for(auto [j,e]:candidates){
  auto &a=rows[j];
  if(filter&&first[e]==j){
   if(freq[e]==1)continue;
   // Fixed arrivals are sorted; FCFS breaks ties by row ID. A later row
   // cannot publish before this user's *first* admission. Recovery can
   // still split at a different depth and takes the ordinary fallback.
   if(ordered&&!mixed[e]&&a.tree<0)continue;
   if(!mixed[e]&&a.tree>=0){
    if(linear[a.tree])continue;
    // Branching graph. Count users reachable from this candidate once.
    if(mark.empty())mark.resize(rows.size(),-1);
    stack.push_back(j);mark[j]=j;int count=0;
    while(!stack.empty()){
     int x=stack.back();stack.pop_back();
     for(auto r:rows[x].runs)count+=r.key==e;
     for(auto h:rows[x].after)if(mark[h.id]!=j){
      mark[h.id]=j;stack.push_back(h.id);
     }
    }
    if(count==freq[e])continue;
   }
  }
  int m=(a.p-1)/P;
  for(auto r:a.runs)if(r.key==e){
   cuts.emplace_back(e,m+widths[e]-r.end);break;
  }
 }
 sort(cuts.begin(),cuts.end());
 cuts.erase(unique(cuts.begin(),cuts.end()),cuts.end());
 group_base.reserve(n+1);group_end.reserve(n+cuts.size());
 size_t pos=0;
 for(int e=0;e<n;e++){
  group_base.push_back(group_end.size());
  while(pos<cuts.size()&&cuts[pos].first==e){
   group_end.push_back(cuts[pos++].second);extra_runs+=freq[e];
  }
  group_end.push_back(widths[e]);
 }
 group_base.push_back(group_end.size());
 layout_s=chrono::duration<double>(Clock::now()-start).count();
}
