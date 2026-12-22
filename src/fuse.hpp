#pragma once
#include "kernel.hpp"

// Group chains, leaving each row's true logical endpoint intact.
inline void Input::fuse(const string& rule){
 if(!merged.empty())throw invalid_argument("cannot fuse a prepared V5 path twice");
 auto t=Clock::now();
 bool proof=rule=="chain",file=rule=="file"||rule=="tree",heavy=rule=="heavy";
 if(!proof&&!file&&!heavy&&rule!="raw")throw invalid_argument("unknown join rule");
 struct Info{
  int parent=-1,child=-1,prev=-1,count=0,before=0;
  bool safe=true;
 };
 vector<Info> state(widths.size());
 // Reachability is needed only between successive users of a group.
 // Consecutive vertices of a serial workflow have a direct edge.
 vector<int> mark,stack;int stamp=0;
 auto follows=[&](int u,int v){
  const auto& a=rows[u];
  if(a.tree<0||a.tree!=rows[v].tree)return false;
  for(auto x:a.after)if(x.id==v)return true;
  if(mark.empty())mark.assign(rows.size(),-1);
  ++stamp;stack.clear();stack.push_back(u);
  while(!stack.empty()){
   int j=stack.back();stack.pop_back();
   for(auto x:rows[j].after){
    if(x.id==v)return true;
    if(x.id<v&&mark[x.id]!=stamp){mark[x.id]=stamp;stack.push_back(x.id);}
   }
  }
  return false;
 };
 for(int j=0;j<(int)rows.size();++j){
  const auto &a=rows[j];int parent=-1,m=(a.p-1)/P;
  for(auto [e,end]:a.runs){
   auto &s=state[e];
   if(!s.count){
    s.parent=parent;
    if(parent>=0){
     auto &p=state[parent];
     p.child=p.child==-1?e:-2;
     s.before=p.count-1;
    }
   }else if(s.safe&&(proof||file)){
    if(m<end||(proof&&!follows(s.prev,j))||(rule=="tree"&&(a.tree<0||rows[s.prev].tree!=a.tree)))s.safe=false;
   }
   s.prev=j;s.count++;parent=e;
  }
 }
 vector<int> map(widths.size(),-1),span,next(widths.size(),-1);
 if(heavy)for(int e=0;e<(int)widths.size();++e){
  int p=state[e].parent;
  if(p>=0&&(next[p]<0||state[next[p]].count<state[e].count))next[p]=e;
 }
 for(int e=0;e<(int)widths.size();++e){
  const auto &s=state[e];int p=s.parent;
  bool take=p>=0&&(heavy?next[p]==e:state[p].child==e);
  // Child users are a subset. Equal cardinality to the parent suffix after
  // the first child proves nondecreasing endpoints, without a user list.
  if(take&&(proof||file))
   take=s.safe&&state[p].safe&&s.count==state[p].count-s.before;
  if(take){next[p]=e;joins++;removed+=s.count;map[e]=-2;}
 }
#ifdef AUDIT
 vector<int> offset(widths.size()+1);
 partial_sum(widths.begin(),widths.end(),offset.begin()+1);
 original.reserve(ids);
#endif
 for(int i=0;i<(int)widths.size();++i)if(map[i]==-1){
  int g=span.size();span.push_back(0);
  merged.push_back(next[i]<0?(proof&&state[i].safe?2:0):proof?3:heavy?5:1);
  for(int e=i;e!=-1;e=next[e]){
   map[e]=g;span.back()+=widths[e];
#ifdef AUDIT
   for(int k=offset[e];k<offset[e+1];k++)original.push_back(k);
#endif
  }
 }
 for(auto &a:rows){
  int pos=0;
  for(auto [old,end]:a.runs){
   int e=map[old];
   if(pos&&a.runs[pos-1].key==e)a.runs[pos-1].end=end;
   else a.runs[pos++]={e,end};
  }
  if(pos<(int)a.runs.size()){a.runs.resize(pos);a.runs.shrink_to_fit();}
 }
 widths.swap(span);
 join_s=chrono::duration<double>(Clock::now()-t).count();
}
