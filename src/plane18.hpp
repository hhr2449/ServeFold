// Sweep fleet sizes in increasing order. At m, only thresholds not
// permanently assigned at a smaller size survive. Each new tape owns a
// tight interval. Its spare interval, if nonempty, is a permanent suffix.
// Because adjacent unsolved intervals are merged, an entire tight class
// can be consumed without searching a result directory.
template<class M>void plane18(const Input& input,Options& opt,const vector<Conf>& cfg,Footprint f){
 vector<Range18> todo={{0,INT_MAX}},next;
 int ordinal=0;
 for(int m=1;!todo.empty();++m){
  if(m>input.count())throw logic_error("more actors than arrivals");
  opt.width=m;
  next.clear();
  for(auto segment:todo){
   for(i64 t=segment.low;t<=segment.high;){
    auto start=Clock::now();
    opt.limit=int(t);
    Fleet<M> cluster(input,opt,cfg,"-");
    auto init=Clock::now();
    cluster.run();
    auto [tight,spare,active]=cluster.bands;
    if(active!=m||tight.low!=t||tight.high>segment.high)
     throw logic_error("invalid trajectory partition");
    auto last=tight.high;
    if(spare.low<=spare.high){
     if(spare.low<t||spare.high!=last)throw logic_error("non-nested spare certificate");
     last=spare.low-1;
    }
    if(last>=t){
     if(!next.empty()&&next.back().high+1==t)next.back().high=last;
     else next.push_back({t,last});
    }
    auto mem=f;
    mem.state+=capacity_bytes(todo)+capacity_bytes(next);
    cluster.report(ordinal++,cfg,mem,start,init,Clock::now());
    t=tight.high+1;
   }
  }
  todo.swap(next);
 }
}

// Same sweep for the continuous rental price of a prefix page.
template<class M>void prices18(const Input& input,Options& opt,const vector<Conf>& cfg,Footprint f){
 vector<Interval18> todo(1),next;
 int ordinal=0;
 for(int m=1;!todo.empty();++m){
  if(m>input.count())throw logic_error("price search exceeded input");
  opt.width=m;
  next.clear();
  for(auto segment:todo){
   for(auto t=segment.lo;t<segment.hi;){
    auto start=Clock::now();
    opt.price=t;
    Fleet<M> cluster(input,opt,cfg,"-");
    auto init=Clock::now();
    cluster.run();
    auto tight=cluster.interval,spare=cluster.extended;
    if(cluster.bands.active!=m||tight.lo<t||t<tight.lo||tight.empty()||segment.hi<tight.hi)
     throw logic_error("invalid price partition");
    auto end=spare.empty()?tight.hi:spare.lo;
    if(t<end){
     if(!next.empty()&&!(next.back().hi<t))next.back().hi=end;
     else next.push_back({t,end});
    }
    auto mem=f;
    mem.state+=capacity_bytes(todo)+capacity_bytes(next);
    cluster.report(ordinal++,cfg,mem,start,init,Clock::now());
    t=tight.hi;
   }
  }
  todo.swap(next);
 }
}
