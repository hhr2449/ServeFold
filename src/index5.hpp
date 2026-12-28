#pragma once
#include "kernel.hpp"

// V1 KVT is a trusted prefix-tree serialization. Edge keys uniquely identify
// the entire upstream path. Recover each parent only once by walking new rows
// backwards, then count terminal occurrences bottom-up. No T-entry run array.
inline Input compile_paths(const string& name,bool shield,bool streamed=false){
 auto started=Clock::now();
 Input a;
 ifstream f(name,ios::binary);f.exceptions(ios::badbit|ios::failbit);
 auto read=[&](auto &x){f.read(reinterpret_cast<char*>(&x),sizeof x);};
 auto num=[&](){int v;read(v);return v;};
 int magic=num();if(num()!=1)throw invalid_argument("direct compiler expects APC KVT1");
 a.ids=num();int n=num();check_pages(magic,a.ids,n);vector<int> widths(n);
 if(n)f.read(reinterpret_cast<char*>(widths.data()),sizeof(int)*n);
 struct Node5{
  int parent=-2,child=-1,depth=0;
  int count=0,first=INT_MAX,rest=INT_MAX;
  int len=0,group=-1,suffix=-1,above=-1;
 };
 vector<Node5> s(n);
 int N=num();
 if(streamed){a.flat_count=N;a.resident.resize(N);}
 else a.rows.resize(N);
 vector<int> terminal(N,-1),keys,order;
 order.reserve(n);
 i64 total=0;
 // Keep the first user's index, and the minimum M among all other users.
 auto absorb=[&](Node5 &v,int first,int count,int rest){
  v.count+=count;
  if(v.first>first)swap(v.first,first);
  if(first!=INT_MAX)rest=min(rest,((streamed?a.resident[first].p:a.rows[first].p)-1)/P);
  v.rest=min(v.rest,rest);
 };
 for(int i=0;i<N;++i){
  if(streamed){
   read(a.resident[i]);
   if(num()!=-1||num()!=0)throw invalid_argument("stream requires external requests");
  }else{
   auto &r=a.rows[i];
   read(r.ts);read(r.p);read(r.d);read(r.tree);
   r.after.resize(num());
   for(auto &e:r.after){read(e.id);read(e.delay);a.rows.at(e.id).incoming++;}
   if(r.tree<0)a.arrivals.push_back(i);
   else{
    if(r.tree==int(a.size.size())){a.roots.emplace_back();a.size.push_back(0);}
    ++a.size.at(r.tree);if(!r.incoming)a.roots[r.tree].push_back(i);
   }
  }
  int k=num();total+=k;if(!k)continue;
  if(k>(int)keys.size())keys.resize(k);
  f.read(reinterpret_cast<char*>(keys.data()),k*sizeof(int));
  terminal[i]=keys[k-1];
  absorb(s.at(terminal[i]),i,1,INT_MAX);
  int base=order.size();
  for(int j=k-1;j>=0;--j){
   auto &v=s.at(keys[j]);
   if(v.parent!=-2)break;
   v.parent=j?keys[j-1]:-1;
   order.push_back(keys[j]);
  }
  reverse(order.begin()+base,order.end());
 }
 f.close();
 auto mid=Clock::now();a.read_s=chrono::duration<double>(mid-started).count();
 if((int)order.size()!=n)throw runtime_error("unreferenced KVT edge");
 for(auto it=order.rbegin();it!=order.rend();++it){
  auto &v=s[*it];
  if(v.parent>=0)absorb(s[v.parent],v.first,v.count,v.rest);
 }
 // Split the potentially duplicate suffix off its path. An inaccurate
 // forecast only affects grouping. A real overlap always materializes.
 for(int e:order){
  auto &v=s[e];int p=v.parent,base=p<0?0:s[p].depth;
  v.depth=base+widths[e];
  v.len=shield?clamp(v.rest-base,0,widths[e]):widths[e];
  if(!v.len||p<0||s[p].len!=widths[p])continue;
  int &c=s[p].child;
  if(c<0||v.count>s[c].count||(v.count==s[c].count&&e<c))c=e;
 }
#ifdef AUDIT
 vector<int> offset(n+1);
 partial_sum(widths.begin(),widths.end(),offset.begin()+1);
 auto record=[&](int e,int l,int h){for(int j=l;j<h;++j)a.original.push_back(offset[e]+j);};
#endif
 for(int root=0;root<n;root++){
  if(s[root].group>=0||(s[root].parent>=0&&s[s[root].parent].child==root))continue;
  int g=-1;
  for(int e=root;e>=0;e=s[e].child){
   auto &v=s[e];v.above=s[root].parent;
   if(v.len){
    if(g<0){g=a.widths.size();a.widths.push_back(0);a.merged.push_back(0);}
    else{a.merged[g]=5;++a.joins;}
    v.group=g;a.widths[g]+=v.len;
#ifdef AUDIT
    record(e,0,v.len);
#endif
   }
   if(v.len<widths[e]){
    v.suffix=a.widths.size();
    a.widths.push_back(widths[e]-v.len);a.merged.push_back(0);
    if(v.len)++a.splits;
#ifdef AUDIT
    record(e,v.len,widths[e]);
#endif
   }
  }
 }
 if(streamed){
  a.terminal=move(terminal);
  a.forest.resize(n);
  for(int e=0;e<n;e++){
   auto& v=s[e];
   a.forest[e]={v.above,v.depth,v.group,v.depth-widths[e]+v.len,v.suffix};
   total-=i64(v.count)*((v.suffix>=0)+(v.len>0&&v.parent==v.above));
  }
 }
 vector<Run> tmp;
 for(int i=0;i<(int)a.rows.size();++i){
  auto &r=a.rows[i];int last=terminal[i];if(last<0)continue;
  r.shared=s[last].depth;tmp.clear();
  for(int e=last;e>=0;e=s[e].above){
   auto &v=s[e];
   if(v.suffix>=0)tmp.push_back({v.suffix,v.depth});
   if(v.len)tmp.push_back({v.group,v.depth-widths[e]+v.len});
  }
  r.runs.assign(tmp.rbegin(),tmp.rend());
  total-=tmp.size();
 }
 a.removed=total;a.join_s=chrono::duration<double>(Clock::now()-mid).count();
 return a;
}
