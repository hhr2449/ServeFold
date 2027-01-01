#pragma once
struct Live23 {
 // Options for the built-in graph dispatcher only. Keep kv-live-step unchanged.
 bool enabled=false;
 int groups=0,kept=0;
 i64 dropped=0;
 double read_s=0,prune_s=0;
 void load(Input& a,const string& path){
  auto t=Clock::now();
  if(P!=16||!path.ends_with(".kvt"))throw invalid_argument("live23 needs a 16-token external KVT1");
  a.unpack(path,true,true,true);
  if(!a.merged.empty()||!a.ids)throw invalid_argument("live23 needs a nonempty KVT1 page dictionary");
  groups=kept=a.widths.size();
  auto mid=Clock::now();
  read_s=chrono::duration<double>(mid-t).count();
  vector<int> map(groups);
  for(auto& r:a.rows)for(auto x:r.runs){
   int& k=map.at(x.key);
   if(k<2)++k;
  }
  vector<int> compact;
  compact.reserve(count(map.begin(),map.end(),2));
  a.ids=0;
  for(int g=0;g<groups;++g){
   if(map[g]==2){map[g]=compact.size();compact.push_back(a.widths[g]);a.ids+=a.widths[g];}
   else map[g]=-1;
  }
  kept=compact.size();
  if(!kept){a.ids=1;compact.push_back(1);} // keep the graph pool type for private-only requests
  a.widths.swap(compact);
  for(auto& r:a.rows){
   int n=r.runs.size();
   while(n&&map[r.runs[n-1].key]<0)--n;
   int end=n?r.runs[n-1].end:0;
   dropped+=r.shared-end;
   r.shared=end;
   vector<Run> runs;
   runs.reserve(n);
   for(int j=0;j<n;++j){
    auto v=r.runs[j];
    v.key=map[v.key];
    if(v.key<0)throw invalid_argument("KVT1 reused a suffix after divergent parents");
    runs.push_back(v);
   }
   r.runs.swap(runs);
  }
  prune_s=chrono::duration<double>(Clock::now()-mid).count();
 }
};
