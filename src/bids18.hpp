 Interval18 interval,extended;
 void price_run(){
  vector<Bid18> bids;
  Cut18 extension{};
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   const auto row=arrival17(a,i);
   i64 s=opt.sample(row.ts);
   if(last!=s){++boundaries;last=s;}
   ++decisions;
   int best=0;
   bids.clear();
   int active=actors.size();
   for(int j=0;j<active;++j){
    auto& x=*actors[j];
    if(x.m.now<s){++readers;x.reach(s,true);}
    bids.push_back({x.resident(i),int(x.unfinished(s))});
   }
   if(active<count)bids.push_back({0,0});
   for(int j=1;j<int(bids.size());++j){
    ++comparisons;
    if(bids[j].beats(bids[best],opt.price))best=j;
   }
   auto w=bids[best];
   if(opt.plane()){
    // With a known left endpoint, only higher slopes (and hence
    // possible upper limits) need an inverse comparison.
    interval.lo=opt.price;
    for(int j=0;j<int(bids.size());++j)if(bids[j].hit>w.hit){
     auto x=bids[j];
     interval.compare(w.hit-x.hit,w.load-x.load,j<best);
    }
    // One additional cold worker can only impose a lower bound.
    if(w.load)extension=max(extension,Cut18{w.load,w.hit,false});
   }
   if(best==active)activate();
   if(routes.is_open())log_route(i,s,best,w.hit,w.load);
   actors[best]->attach(i,row);
  }
  bands.active=actors.size();
  extended={max(interval.lo,extension),interval.hi};
  extra18=capacity_bytes(bids);
 }
