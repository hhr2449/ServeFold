// Inside Fleet. A cold suffix has no shared pages and its first member has
// score (0,0,active). It is materialized only on its first assignment.
 Bands18 bands;
 i64 proof_scans=0;
 template<bool Sample,bool Deep=false>void gated(){
  const bool scan=!opt.lazy(),proof=Sample||Deep||opt.method=="kv-frontier"||opt.method=="kv-plane";
  // Up to two words per input run. Wider pools retain the sparse root list.
  const bool indexed=Deep&&count>=10&&count<=128;
  const size_t words=(size_t(count)+63)/64;
  if(indexed)kv_seen.assign(a.widths.size()*words,0);
  bool primed=false,cached=false;
  // The sweep has already ruled out every smaller threshold for
  // this tape. No hit needs a speculative least-load scan in that mode.
  const bool ascending=opt.method=="kv-plane"||opt.method=="kv-plane-deep";
  if(ascending)bands.tight.low=bands.spare.low=opt.limit;
  const bool branch=opt.method=="kv-branch"||opt.method=="kv-plane-branch";
  vector<vector<uint64_t>> seen;
  if(!scan&&!indexed)kv_roots.assign(a.widths.size(),-1);
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   const auto row=arrival17(a,i);
   const i64 s=opt.sample(row.ts);
   if(s!=last){
    last=s;if(scan)progress(s);else ++boundaries;
    if constexpr(Sample)primed=cached=false;
   }
   ++decisions;
   int active=bands.active,hit=-1,depth=0,root=-1,limit=0;
   i64 load=0;
   if constexpr(Local17<M>::shared){
    auto& r=a.rows[i];
    if(!r.runs.empty())root=r.runs.front().key;
    limit=min(r.shared,(r.p-1)/P);
   }
   auto read=[&](int j)->Actor<M>&{
    auto& x=*actors[j];
    if(!scan&&x.m.now<s){++readers;x.reach(s,true);}
    return x;
   };
   int least=-1;i64 low=INT64_MAX;
   auto compare=[&](int j){
    auto& x=read(j);
    i64 n=x.unfinished(s);
    int h=x.resident(i);
    ++kv_candidates;++comparisons;
    if(h>depth||(h==depth&&h&&(n<load||(Deep&&n==load&&j<hit)))){hit=j;depth=h;load=n;}
    if(scan&&j<active&&n<low){low=n;least=j;}
   };
   if(scan){
    for(int j=0;j<count;++j)compare(j);
   }else if(limit&&(indexed||kv_roots[root]>=0)){
    if(indexed){
     // For an unread actor to beat the parent depth it must previously
     // have received this child run. Equality still needs all tie checks.
     uint64_t checked[2]={};
     const auto& path=a.rows[i].runs;
     for(int k=int(path.size())-1;k>=0;--k){
      int lo=k?path[k-1].end:0;
      if(lo>=limit)continue;
      auto* list=kv_seen.data()+size_t(path[k].key)*words;
      for(size_t w=0;w<words;++w){
       auto bits=list[w]&~checked[w];checked[w]|=list[w];
       for(;bits;bits&=bits-1){
        int j=int(w*64)+std::countr_zero(bits);
        if(depth==limit&&!load&&j>hit)break;
        compare(j);
       }
       if(depth==limit&&!load)break;
      }
      if(depth>lo)break;
     }
    }else{
     auto& list=seen[kv_roots[root]];
     for(size_t w=0;w<list.size()&&!(depth==limit&&!load);++w){
      for(auto b=list[w];b;b&=b-1){
       compare(w*64+std::countr_zero(b));
       if(depth==limit&&!load)break;
      }
     }
    }
   }
   bool take=hit>=0&&load<=opt.limit;
   // For a hit, only a possible increase of the lower endpoint matters.
   // With a spare idle actor every positive-load hit already differs
   // from least. At zero load there is no smaller admissible threshold.
   bool refine=proof&&!ascending&&take&&load>bands.tight.low&&bands.tight.low<=bands.tight.high;
   // H cannot be least unless every earlier ID has at least h+1
   // unfinished rows and every remaining one has at least h.
   bool impossible=refine&&i<active*load+hit;
   if(!scan&&(!take||(refine&&!impossible))){
    proof_scans+=refine;
    // A positive minimum after full activation implies that every subsequent
    // fallback at this sample must inspect the entire fleet. Build only on
    // the second such read. Advancing to s fences work at s, and new arrivals
    // cannot launch before s. Only attach() changes the visible loads.
    if(Sample&&primed&&!cached&&!refine){
     tree.resize(2*count);
     for(int j=0;j<count;++j)tree[count+j]={read(j).unfinished(s),j};
     for(int p=count-1;p>0;--p)tree[p]=min(tree[2*p],tree[2*p+1]);
     comparisons+=count-1;
     cached=true;
    }
    if(Sample&&cached){
     low=tree[1].first;least=tree[1].second;
    }else{
     for(int j=0;j<active;++j){
      auto n=read(j).unfinished(s);++comparisons;
      if(n<low){low=n;least=j;}
      if(!low||(refine&&Event{low,least}<Event{load,hit}))break;
     }
     if constexpr(Sample)if(!refine&&low>0&&active==count&&count>=8)primed=true;
    }
   }
   int cold=low==0?least:active;
   int picked=take?hit:active<count?cold:least;
   if(proof){
    if(take&&!refine)least=hit;
    bands.apply(picked,hit,load,least,cold);
   }else{
    if(branch){
     // Simpler sufficient proof: require exactly the same branch.
     if(take)bands.tight.low=max(bands.tight.low,load);
     else if(hit>=0)bands.tight.high=min(bands.tight.high,load-1);
     if(!take&&picked!=cold)bands.spare.high=-1;
    }
    if(picked==active)++bands.active;
   }
   if(!take)++kv_fallbacks;
   if(picked==int(actors.size()))activate();
   auto& x=*actors[picked];
   if(routes.is_open())log_route(i,s,picked,take?depth:x.resident(i),x.unfinished(s));
   x.attach(i,row);
   if constexpr(Sample)if(cached)score(picked,tree[count+picked].first+1);
   if(!scan&&root>=0){
    auto remember=[&](int key){
     int& pos=kv_roots[key];
     if(pos<0){pos=seen.size();seen.emplace_back();}
     auto& list=seen[pos];
     if(int(list.size())<=picked/64)list.resize(picked/64+1);
     list[picked/64]|=uint64_t(1)<<(picked%64);
    };
    if(indexed){
     for(auto run:a.rows[i].runs)
      kv_seen[size_t(run.key)*words+picked/64]|=uint64_t(1)<<(picked%64);
    }else remember(root);
   }
  }
  if(!proof){
   if(!branch)bands.tight={opt.limit,opt.limit};
   if(branch?bands.spare.high>=0:bands.active<count)bands.spare=bands.tight;
   else bands.spare.high=-1;
  }
  if(opt.frontier()||opt.plane()){
   if(!bands.accepts(count,opt.limit))throw logic_error("certificate excluded its generating trajectory");
   if(!opt.plane())for(int j=0;j<bands.active;++j){
    const auto& c=settings[j];
    boxes.push_back({c.batch,c.batch,c.budget,c.budget,c.chunk,c.chunk,c.cap,c.cap});
   }
  }
  extra18=capacity_bytes(seen)+capacity_bytes(boxes);
  for(auto& v:seen)extra18+=capacity_bytes(v);
 }
