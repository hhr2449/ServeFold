// Inside Fleet. Two independent read barriers: assignments can create future
// keys, but a change in load can only become visible at delivery.
 PageWatch18 page18;
 i64 deferred18=0,words18=0,alarm18=0,assign18=0,maintenance18=0;
 size_t extra18=0;
 bool timed18=getenv("SERVEFOLD_INDEX_TIME")!=nullptr;
 void kv_demand(bool demand,bool exact){
  const int words=(count+63)/64;
  auto mark=[&](){return timed18?Clock::now():Clock::time_point{};};
  auto charge=[&](Clock::time_point start){
   if(timed18)maintenance18+=chrono::duration_cast<chrono::nanoseconds>(Clock::now()-start).count();
  };
  auto begin=mark();
  vector<uint64_t> checked(words);
  deque<int> owners;
  size_t peak=0;
  bool delayed=demand&&Local17<M>::shared&&(opt.delay||opt.period);
  if(exact){
   page18.init(a,count);
   if constexpr(Local17<M>::shared)for(auto& p:actors){
    p->pool.watch=&page18;p->pool.worker=p->owner;
   }
   armed.resize(count);
  }else{
   kv_seen.assign(words*a.widths.size(),0);

  }
  if(demand||exact){
   tree.resize(2*count);
   for(int j=0;j<count;++j)tree[count+j]={0,j};
   for(int j=count-1;j>0;--j)tree[j]=min(tree[2*j],tree[2*j+1]);
  }
  // At zero cost a launch at s is invisible even if it also ends at s.
  if(demand){
   wake.assign(2*count,never);
   price_floor=settings[0].fees?0:5000000;
   if(auto p=settings[0].profile){
    price_floor=max<i64>(0,*min_element(p->fixed+1,p->fixed+4097));
    if(*min_element(std::begin(p->coef),std::end(p->coef))<0)price_floor=0;
    for(auto& row:p->dec)if(*min_element(std::begin(row),std::end(row))<0)price_floor=0;
   }
  }
  charge(begin);
  auto earliest=[&](int j,i64 start,int tokens)->Event{
   if(!price_floor)return {start,j};
   WideTime t=WideTime(start)+WideTime(tokens)*price_floor;
   return t>INT64_MAX?never:Event{i64(t),~j};
  };
  auto read=[&](int j,i64 s)->Actor<M>&{
   auto& x=*actors[j];
   if(x.ready()>=0&&x.ready()<s){++readers;x.reach(s,true);}
   return x;
  };
  auto post=[&](int i,int j){
   if constexpr(Local17<M>::shared)
    for(auto run:a.rows[i].runs){
     kv_seen[size_t(run.key)*words+j/64]|=uint64_t(1)<<(j%64);++assign18;
    }
  };
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   auto row=arrival17(a,i);
   i64 s=opt.sample(row.ts);
   if(last!=s){
    ++boundaries;last=s;
    if(exact)while(!agenda.empty()&&agenda.top()<Event{s,0}){
     int token=agenda.top().second,j=token<0?~token:token;
     agenda.pop();armed[j]=0;++pops;
     auto& x=read(j,s);score(j,x.unfinished(s));arm(j,s);
    }
    if(delayed){
     auto start=mark();
     int first=i-int(owners.size());
     while(first<i&&arrival17(a,first).ts<s){post(first,owners.front());owners.pop_front();++first;}
     charge(start);
    }
   }
   ++decisions;
   int best=-1,depth=0;
   i64 load=0;
   auto consider=[&](int j,int hit,i64 n){
    ++comparisons;
    if(best<0||hit>depth||(hit==depth&&Event{n,j}<Event{load,best})){
     depth=hit;best=j;load=n;
    }
   };
   if constexpr(Local17<M>::shared){
    auto& r=a.rows[i];
    int limit=min(r.shared,(r.p-1)/P);
    if(exact&&limit){
     // Intersection is required: an evicted ancestor can invalidate
     // an otherwise resident suffix. Work one word at a time.
     for(int w=0;w<words;++w){
      uint64_t candidates=~uint64_t(0);
      int h=0;
      for(auto run:r.runs){
       size_t p=page18.base[run.key]+w;
       int stop=min(limit,run.end);
       for(;h<stop;++h,p+=words){
        ++page18.examined;
        auto both=candidates&page18.bits[p];
        if(!both)break;
        candidates=both;
       }
       if(h<stop||h==limit)break;
      }
      if(!h||h<depth)continue;
      for(auto b=candidates;b;b&=b-1){
       int j=w*64+std::countr_zero(b);++kv_candidates;
       consider(j,h,tree[count+j].first);
       if(!load&&depth==limit)break;
      }
      if(!load&&depth==limit)break;
     }
    }else if(limit){
     fill(checked.begin(),checked.end(),0);
     // At any descent, the best prefix on an unread actor is bounded
     // by the last remaining run. A tie on its last page still matters.
     for(int k=int(r.runs.size())-1;k>=0;--k){
      int lo=k?r.runs[k-1].end:0;
      if(lo>=limit)continue;
      size_t p=size_t(r.runs[k].key)*words;
      for(int w=0;w<words;++w){
       ++words18;
       uint64_t mask=kv_seen[p+w],bits=mask&~checked[w];
       checked[w]|=mask;
       while(bits){
        int j=w*64+std::countr_zero(bits);
        if(depth==limit&&!load&&j>best)break;
        bits&=bits-1;
        ++kv_candidates;
        auto& x=read(j,s);
        int h=x.resident(i);
        if(h)consider(j,h,x.unfinished(s));
       }
       if(depth==limit&&!load)break;
      }
      if(depth>lo){++deferred18;break;}
     }
    }
   }
   if(best<0){
    ++kv_fallbacks;
    if(demand||exact){
     // The count tree may be completely out of date on a positive hit.
     // It has no reader until a global miss. Drain only expired certificates.
     if(demand)while(wake[1]<Event{s,0}){
      int token=wake[1].second,j=token<0?~token:token;
      auto& x=read(j,s);++alarm18;
      score(j,x.unfinished(s));
      Event due=never;
      if(x.pending_count&&x.m.now>s)due={x.m.now,~j};
      else if(x.ready()>=0){
       int left=1;
       if(price_floor&&x.id<0&&x.retry.empty()){
        left=INT_MAX;
        for(size_t k=0;k<x.live.size();++k)left=min(left,x.hot[k].left);
        wake_visits+=x.live.size();
       }
       due=earliest(j,x.ready(),left);
      }
      alarm(j,due);
     }
     best=tree[1].second;load=tree[1].first;
    }else for(int j=0;j<count;++j){
     consider(j,0,read(j,s).unfinished(s));if(!load)break;
    }
   }
   if(routes.is_open())log_route(i,s,best,depth,load);
   actors[best]->attach(i,row);
   auto start=mark();
   if(exact||demand)score(best,tree[count+best].first+1);
   if(exact)arm(best,s);
   else{
    if(demand){
     auto due=earliest(best,row.ts,row.d);
     if(due<wake[count+best])alarm(best,due);
    }
    if(delayed){owners.push_back(best);peak=max(peak,owners.size());}else post(i,best);
   }
   charge(start);
  }
  if constexpr(Local17<M>::shared)if(exact)for(auto& p:actors)p->pool.watch=nullptr;
  extra18=capacity_bytes(checked)+peak*sizeof(int)+page18.bytes();
 }
