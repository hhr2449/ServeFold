// Included after Fleet in the SF_PICK22 build of cluster17.cpp.
#pragma once
#include <charconv>

struct Stop22 {};
struct DelayCount22 { i64 keys=0,loads=0,reaches=0; };
struct InputCost22 { int budget=0,packed=0,extra=0; i64 unit=0; size_t bytes=0; };
// Inserted into the optional pick22 translation unit by stage.py.
struct Goal22 {
 i64 t,e,gpus,ns;
 int joint;
};
struct Count22 {
 int t=0,e=0,both=0;
 void add(i64 a,i64 b,const Goal22& q){
  t+=a>q.t;e+=b>q.e;both+=(a>q.t||b>q.e);
 }
 bool fail(const Goal22& q,int limit)const{
  return (q.joint?both:max(t,e))>limit;
 }
};
struct Reduce22 {
 const vector<Goal22>& goals;
 string mode;
 int limit,done=0;
 i64 cards=0,latest=0;
 size_t scratch=0;
 vector<Count22> count;
 vector<i64> ts,es;
 vector<pair<i64,i64>> rows;
 vector<int> order,tree;
 Goal22 loose{};
 Count22 outside{};
 bool store=false,tail=false;
 int people;
 static size_t pos(const vector<i64>& a,i64 value){
  return lower_bound(a.begin(),a.end(),value)-a.begin();
 }
 Reduce22(const vector<Goal22>& g,string name,int n,i64 memory)
     :goals(g),mode(name),limit(n/10),count(g.size()),people(n){
  store=mode=="pairs"||mode=="tails";tail=mode=="tails";
  if(store)mode="retain";
  if(mode=="tiles"||mode=="rank"){
   for(auto& q:g){ts.push_back(q.t);es.push_back(q.e);}
   for(auto* v:{&ts,&es}){
    sort(v->begin(),v->end());
    v->erase(unique(v->begin(),v->end()),v->end());
   }
  }
  if(mode=="tiles")scratch=(ts.size()+1)*(es.size()+1)*sizeof(int);
  if(mode=="retain"||mode=="rank")scratch=size_t(n)*sizeof(rows[0]);
  if(tail)scratch+=size_t(n)*sizeof(int);
  if(store&&scratch>size_t(memory))throw invalid_argument("index_bytes too small for full capture");
  if(mode=="rank")scratch+=(es.size()+g.size()+1)*sizeof(int);
  if(scratch>size_t(memory)){mode="direct";scratch=0;}
  if(mode=="tiles")tree.resize((ts.size()+1)*(es.size()+1));
  if(mode=="retain"||mode=="rank")rows.reserve(n);
  if(mode=="rank"){
   tree.resize(es.size()+1);
   for(int i=0;i<int(g.size());++i)order.push_back(i);
   sort(order.begin(),order.end(),[&](int x,int y){return g[x].t<g[y].t;});
  }
 }
 bool reset(i64 width,i64 span){
  cards=width;latest=-1;done=0;outside={};loose={};
  rows.clear();fill(count.begin(),count.end(),Count22{});fill(tree.begin(),tree.end(),0);
  for(auto& q:goals)if(cards<=q.gpus&&span<=q.ns/cards){
   latest=max(latest,q.ns/cards);
   loose.t=max(loose.t,q.t);loose.e=max(loose.e,q.e);
  }
  if(store)rows.resize(people);
  return store||latest>=span;
 }
 bool observe(i64 t,i64 e,i64 span,int id){
  ++done;
  if(store){rows[id]={t,e};return false;}
  if(mode=="direct"){
   bool active=false;
   for(size_t i=0;i<goals.size();++i){
    const auto& q=goals[i];
    count[i].add(t,e,q);
    active|=cards<=q.gpus&&span<=q.ns/cards&&!count[i].fail(q,limit);
   }
   return !active;
  }
  if(mode=="tiles"){
   ++tree[pos(ts,t)*(es.size()+1)+pos(es,e)];
   outside.t+=t>loose.t;outside.e+=e>loose.e;
   return span>latest||max(outside.t,outside.e)>limit;
  }
  rows.emplace_back(t,e);
  return false;
 }
 void save(ofstream& file){
  if(done!=people)throw logic_error("incomplete online index");
  auto put=[&](i64 x){file.write(reinterpret_cast<const char*>(&x),sizeof(x));};
  if(!tail){
   for(auto [a,b]:rows){put(a);put(b);}
   return;
  }
  vector<int> ids(people);
  iota(ids.begin(),ids.end(),0);
  for(int j=0;j<2;++j){
   auto value=[&](int id){return j?rows[id].second:rows[id].first;};
   auto before=[&](int a,int b){
    return value(a)!=value(b)?value(a)>value(b):a>b;
   };
   auto end=ids.begin()+limit+1;
   if(end!=ids.end())nth_element(ids.begin(),end,ids.end(),before);
   sort(ids.begin(),end,before);
   for(int k=0;k<=limit;++k){put(value(ids[k]));put(ids[k]);}
  }
 }
 void finish(){
  if(mode=="retain"){
   for(size_t i=0;i<goals.size();++i)for(auto [a,b]:rows)count[i].add(a,b,goals[i]);
  }else if(mode=="tiles"){
   const size_t width=es.size()+1;
   for(size_t a=0;a<=ts.size();++a){
    int row=0;
    for(size_t b=0;b<=es.size();++b){
     auto& cell=tree[a*width+b];
     row+=cell;
     cell=row+(a?tree[(a-1)*width+b]:0);
    }
   }
   for(size_t i=0;i<goals.size();++i){
    size_t a=pos(ts,goals[i].t),b=pos(es,goals[i].e);
    count[i]={done-tree[a*width+es.size()],done-tree[ts.size()*width+b],done-tree[a*width+b]};
   }
  }else if(mode=="rank"){
   // Offline dominance counting. Process equal TTFT before answering
   // a query, and use lower_bound for the first accepting E2E threshold.
   sort(rows.begin(),rows.end());
   int used=0;
   auto add=[&](i64 b){
    for(size_t k=1+pos(es,b);k<tree.size();k+=k&-k)++tree[k];
   };
   auto query=[&](i64 b){
    int n=0;for(size_t k=1+pos(es,b);k;k-=k&-k)n+=tree[k];return n;
   };
   for(int i:order){
    while(used<done&&rows[used].first<=goals[i].t)add(rows[used++].second);
    count[i].t=done-used;
    count[i].both=done-query(goals[i].e);
   }
   while(used<done)add(rows[used++].second);
   for(int i:order)count[i].e=done-query(goals[i].e);
  }
 }
};

struct Judge22 {
 i64 t,e;
 int allowance,left,late_t=0,late_e=0;
 bool stop;
 const unsigned char* forced=nullptr;
 i64 tick=0;
 DelayCount22* counter=nullptr;
 vector<int>* owners=nullptr;
 ofstream* detail=nullptr;
 i64 origin=0,span=0,lease=-1;
 InputCost22 cost{};
 Reduce22* many=nullptr;
 bool ok()const{return late_t<=allowance&&late_e<=allowance;}
};
void observe22(Judge22& j,const BasicReq& r){
 if(j.detail)*j.detail<<r.id<<','<<j.owners->at(r.id)<<','<<r.ts<<','<<r.admit<<','
                     <<r.first<<','<<r.end<<','<<r.hits<<','<<r.preempt<<','<<r.computed<<'\n';
 unsigned flags=j.forced?j.forced[r.id]:0;
 j.late_t+=!(flags&1)&&r.first-r.ts>j.t;
 j.late_e+=!(flags&2)&&r.end-r.ts>j.e;
 --j.left;
 if(j.lease>=0)j.span=max(j.span,r.end-j.origin);
 if(j.many){
  bool abort=j.many->observe(r.first-r.ts,r.end-r.ts,j.span,r.id);
  if(abort&&j.left)throw Stop22{};
  return;
 }
 // left includes every unresolved row, even those marked at initialization.
 if(j.stop&&j.left&&(!j.ok()||(j.lease>=0?j.span>j.lease:
                 max(j.late_t,j.late_e)+i64(j.left)<=j.allowance)))
  throw Stop22{};
}

namespace {
struct PickCell22 {
 vector<Conf> cfg;
 int limit;
 i64 spend=-1;
};
struct Witness22 {
 int origin,dispatched,completed,t,e;
 Bands18 bands;
 bool valid; // latency only; a cold suffix still changes the bill
 i64 span=0;
};
i64 number22(string_view s){
 i64 v;
 auto [p,ec]=from_chars(s.data(),s.data()+s.size(),v);
 if(ec!=errc{}||p!=s.data()+s.size()||s.front()=='-')throw invalid_argument("expected nonnegative integer ns");
 return v;
}
vector<PickCell22> grid22(const Conf& c,int need,int& quantum,bool pool_caps,i64 gpu_ns,bool many){
 int cells;
 if(!(cin>>cells)||cells<1)throw invalid_argument("invalid grid");
 vector<PickCell22> grid;
 for(int i=0;i<cells;++i){
  int m;
  if(!(cin>>m)||m<1)throw invalid_argument("missing instance count");
  auto& cell=grid.emplace_back();
  for(int j=0;j<m;++j){
   Conf x=c;
   if(!(cin>>x.batch>>x.budget>>x.cap>>x.chunk)||x.chunk<0||x.cap<need||
     x.batch<1||x.batch>MaxBatch||x.budget<x.batch||x.budget>65536||
     (x.profile&&(x.batch>64||x.budget>4096)))throw invalid_argument("invalid instance or pool");
   if(!x.chunk)x.chunk=INT_MAX;
   quantum=max(quantum,min(x.chunk,x.budget));
   cell.cfg.push_back(x);
  }
  if(!(cin>>cell.limit)||cell.limit<0)throw invalid_argument("missing affinity threshold");
  if(pool_caps&&(!(cin>>cell.spend)||cell.spend<0||cell.spend>gpu_ns))
   throw invalid_argument("invalid per-pool spending cap");
 }
 string stray;
 if(!many&&(cin>>stray))throw invalid_argument("trailing grid data");
 return grid;
}
// An output requires a distinct round. Before the first one, even a perfect
// cache hit leaves the uncached suffix. Private reentry cannot remove work
// that was never computed. Use a grid-wide upper bound on per-row grants.
vector<unsigned char> floor22(const Input& a,const Conf& c,int quantum,Judge22& j,i64& floor_tick){
 if(c.fees)return {}; // Partial offline shape tables imply no global minimum.
 i64 tick=c.fixed?5000000:5040000;
 if(auto* p=c.profile){
  tick=*min_element(p->fixed+1,p->fixed+4097);
  if(tick<=0||*min_element(begin(p->coef),end(p->coef))<0)return {};
  for(auto& d:p->dec)if(*min_element(begin(d),end(d))<0)return {};
 }
 floor_tick=tick;
 vector<unsigned char> mask(a.count());
 for(int i=0;i<a.count();++i){
  auto r=arrival17(a,i);
  int hit=a.ids?min((r.p-1)/P,a.rows[i].shared)*P:0;
  int rounds=1+(r.p-hit-1)/quantum;
  bool ft=WideTime(rounds)*tick>j.t,fe=WideTime(rounds+r.d-1)*tick>j.e;
  mask[i]=ft+2*fe;j.late_t+=ft;j.late_e+=fe;
 }
 return mask;
}
// Before the first output, a grant that leaves any gap exhausts the
// entire round if the per-row chunk never binds. The last round may be
// larger than the remainder and may even be cheaper in the table.
void packed22(const Input& a,const vector<PickCell22>& grid,Judge22& j,
              vector<unsigned char>& masks,bool fresh,bool cohort){
 const auto& base=grid.front().cfg.front();
 if(!base.profile||!j.forced)return;
 int q=base.budget;
 for(auto& cell:grid)for(auto& c:cell.cfg)if(c.budget!=q||c.chunk<q)return;
 auto& profile=*base.profile;
 auto& cost=j.cost;
 cost.budget=q;
 cost.unit=INT64_MAX;
 vector<i64> tail(q+2,INT64_MAX);
 for(int k=q;k>0;--k){
  tail[k]=min(profile.fixed[k],tail[k+1]);
  cost.unit=min(cost.unit,profile.fixed[k]/k);
 }
 vector<unsigned char> seen(fresh&&a.ids?a.widths.size():0);
 cost.bytes=seen.size();
 int group_start=0;
 for(int i=0;i<a.count();++i){
  auto r=arrival17(a,i);
  int h=a.ids?P*min((r.p-1)/P,a.rows[i].shared):0;
  int w=r.p-h;
  WideTime rounds=WideTime((w-1)/q)*profile.fixed[q]+tail[1+(w-1)%q];
  // Select one real computation of each private prefill position.
  // At most w mixed rounds can round down those selected pair costs.
  WideTime pairs=WideTime(profile.coef[2])*w*(r.p+h+1)/2048;
  WideTime extra=max<WideTime>(0,pairs-w);
  bool packed=rounds+extra>j.t;
  cost.packed+=packed;
  if(!seen.empty()){
   if(cohort&&i&&a.rows[i-1].ts!=r.ts){
    // Apply the previous timestamp as one unit. Even a publication
    // consumed within that same round must pay for its producer's tokens.
    for(;group_start<i;++group_start)
     for(auto g:a.rows[group_start].runs)seen[g.key]=1;
   }
   // The suffix after the last previously observed group has no
   // earlier producer on this actor. Even a same-step hit pays its
   // tokens somewhere in this actor's rounds after this send time.
   int prior=0,start=0;
   for(auto run:a.rows[i].runs){
    if(start<h/P&&seen[run.key])prior=run.end;
    if(!cohort)seen[run.key]=1;
    start=run.end;
   }
   int local=r.p-P*min(prior,h/P);
   rounds=max(rounds,WideTime(local)*cost.unit);
  }
  WideTime first=rounds+extra;
  cost.extra+=!packed&&first>j.t;
  if(first>j.t&&!(masks[i]&1)){masks[i]|=1;++j.late_t;}
  if(first+WideTime(r.d-1)*tail[1]>j.e&&!(masks[i]&2)){masks[i]|=2;++j.late_e;}
 }
}
// Relax each replica into batch independent slots and allow preemption
// and migration between slots. A good row still consumes at least one
// slot per grant. All such grants lie in [arrival,arrival+E].
// Truncate work per row before comparing it with any interval capacity.
struct Load22 {
 i64 capacity=0,clip=0;
 int misses=0;
 bool summed=false;
 int percentile=75,tariff=0;
};
i64 slots22(const PickCell22& cell){
 i64 n=0;for(auto& c:cell.cfg)n+=c.batch;
 return n;
}
Load22 capacity22(const Input& a,const vector<PickCell22>& grid,int quantum,i64 tick,
                  const Judge22& j,bool summed,int percentile=75,int tariff=0){
 if(!j.ok()||!j.forced||!tick)return {};
 auto& base=grid.front().cfg.front();
 i64 slot=0,token=INT64_MAX;
 if(tariff){
  if(!base.profile)return {};
  int limit=0;
  for(auto& cell:grid)for(auto& c:cell.cfg){
   if(c.batch!=base.batch)return {};
   limit=max(limit,c.budget);
  }
  // Charge a share of fixed[k] per active slot and per token. One ns
  // absorbs the mixed fee's rounding of the sum of prefill pairs.
  i64 u=tariff==1?0:tick-1;
  slot=u/base.batch;
  for(int k=1;k<=limit;++k)token=min(token,(base.profile->fixed[k]-u-1)/k);
 }
 vector<i64> sizes;
 struct Demand {i64 delta,work;};
 vector<Demand> rows;
 i64 prev=0;
 for(int i=0;i<a.count();++i)if(!(j.forced[i]&2)){
  auto r=arrival17(a,i);
  int hit=a.ids?min((r.p-1)/P,a.rows[i].shared)*P:0;
  i64 rounds=i64((r.p-hit-1)/quantum)+r.d;
  i64 work=rounds*tick; // floor22 established work <= E.
  if(tariff){
   WideTime suffix=WideTime(base.profile->coef[2])*(r.p-hit)*(r.p+hit+1)/2048;
   WideTime bill=WideTime(slot)*rounds+WideTime(token)*(r.p-hit+r.d-1)+suffix;
   // Express worker ns in slot ns so all tariffs share the capacity axis.
   work=i64(min<WideTime>(INT64_MAX,bill*base.batch));
  }
  rows.push_back({r.ts-prev,work});sizes.push_back(work);prev=r.ts;
 }
 auto point=sizes.begin()+(sizes.size()*percentile)/100;
 nth_element(sizes.begin(),point,sizes.end());
 i64 clip=*point;
 if(!clip)return {};
 for(auto& r:rows)r.work=min(r.work,clip);
 vector<i64> levels;
 for(auto& cell:grid)levels.push_back(slots22(cell));
 sort(levels.begin(),levels.end());
 levels.erase(unique(levels.begin(),levels.end()),levels.end());
 auto lower=[&](i64 cap){
  WideTime span=WideTime(j.e)*cap,backlog=0,loss=0;
  for(auto r:rows){
   backlog=max<WideTime>(0,backlog-WideTime(cap)*r.delta)+r.work;
   if(backlog>span){
    // peak: maximum excess over any one contiguous window.
    // summed: allow fractional removal at overflow. Removing x at
    // admission can reduce total overflow by at most x, by induction
    // through the saturating additions and free drain intervals.
    if(summed){loss+=backlog-span;backlog=span;}
    else loss=max(loss,backlog-span);
   }
  }
  return j.late_e+int((loss+clip-1)/clip);
 };
 // More batch slots only weaken this proof. One certified level covers
 // every cheaper level, including arbitrary routing thresholds.
 Load22 best{0,clip,0,summed,percentile,tariff};
 int lo=0,hi=int(levels.size());
 while(lo<hi){
  int m=lo+(hi-lo)/2;
  int misses=lower(levels[m]);
  if(misses>j.allowance){best={levels[m],clip,misses,summed,percentile,tariff};lo=m+1;}
  else hi=m;
 }
 return best;
}
// Two safe read horizons per activated worker. Assignments invalidate only
// from their own send time; projected completions earlier than m.now still
// follow Local17::unfinished's pending_count fence.
struct Horizon22 {
 i64 keys=INT64_MAX,load=INT64_MAX;
 static i64 after(i64 t,int n,i64 tick){
  return i64(min<WideTime>(INT64_MAX,t+WideTime(n)*tick));
 }
 void append(const Arrival16& r,i64 tick){
  keys=min(keys,r.ts);
  load=min(load,after(r.ts,r.d,tick)-1);
 }
 template<class M>void refresh(const Actor<M>& x,i64 tick){
  i64 now=x.m.now;
  keys=load=now;
  if(x.calendar.count||!x.retry.empty())return;
  if(x.id>=0&&x.current.ts<=now)return;
  keys=x.id<0?INT64_MAX:x.current.ts;
  load=x.id<0?INT64_MAX:after(x.current.ts,1,tick)-1;
  if(x.live.empty())return;
  int rounds=INT_MAX,completion=INT_MAX;
  for(size_t i=0;i<x.live.size();++i){
   auto& d=x.hot[i];
   completion=min(completion,d.left);
   if(d.gap)rounds=0;
   else if(d.c<d.hi)rounds=min(rounds,P-1-d.c%P);
  }
  load=min(load,after(now,completion,tick)-1);
  rounds=min(rounds,completion-1);
  // Unhashed pages and a leading anonymous gap can be spent without a
  // named eviction. No payment failure or publication within these rounds.
  int spare=x.pool.unhashed;
  auto& head=x.pool.cell[x.pool.cell[0].next];
  if(head.key==INT32_MIN)spare+=head.refs;
  int safe=spare/int(x.live.size());
  if(safe<rounds/P+1)rounds=min(rounds,safe*P);
  keys=min(keys,after(now,rounds,tick));
 }
};
template<class M>void deferred22(Fleet<M>& f,i64 tick,DelayCount22& flips,vector<int>* owner){
 // A conservative ascending band: reusing a lower threshold is optional.
 // The extra cold winner is charged independently from the tight one.
 auto& b=f.bands;
 auto& a=f.a;
 const int m=f.count,theta=f.opt.limit;
 b.tight.low=b.spare.low=theta;
 size_t words=(size_t(m)+63)/64;
 vector<uint64_t> seen(words*a.widths.size());
 vector<Horizon22> h(m);
 for(int i=0;i<a.count();++i){
  auto row=arrival17(a,i);
  i64 s=f.opt.sample(row.ts);
  auto read=[&](int j,bool keys)->Actor<M>&{
   auto& x=*f.actors[j];
   if(x.m.now<s){
    if(s<=(keys?h[j].keys:h[j].load)){
     if(keys)++flips.keys;else ++flips.loads;
    }else{
     ++flips.reaches;x.reach(s,true);h[j].refresh(x,tick);
    }
   }
   return x;
  };
  auto& src=a.rows[i];
  int limit=min(src.shared,(row.p-1)/P);
  auto* list=limit?seen.data()+words*src.runs[0].key:nullptr;
  int hit=-1,depth=0;
  i64 load=0;
  if(limit)for(size_t w=0;w<words&&!(depth==limit&&!load);++w)
   for(auto mask=list[w];mask;mask&=mask-1){
    int j=int(64*w)+std::countr_zero(mask);
    auto& x=read(j,true);
    int d=x.resident(i);i64 n=x.unfinished(s);++f.comparisons;
    if(d>depth||(d&&d==depth&&n<load)){hit=j;depth=d;load=n;}
    if(depth==limit&&!load)break;
   }
  bool take=hit>=0&&load<=theta;
  int least=hit,cold=b.active;
  if(!take){
   i64 best=INT64_MAX;
   for(int j=0;j<b.active;++j){
    auto n=read(j,false).unfinished(s);++f.comparisons;
    if(n<best){best=n;least=j;}
    if(!best){cold=j;break;}
   }
  }
  int j=take?hit:b.active<m?cold:least;
  b.apply(j,hit,load,least,cold);
  if(j==int(f.actors.size()))f.activate();
  f.actors[j]->attach(i,row);
  if(owner)(*owner)[i]=j;
  h[j].append(row,tick);
  // Rows with no readable prompt prefix can still publish output keys.
  if(!src.runs.empty())seen[words*src.runs.front().key+j/64]|=uint64_t(1)<<(j%64);
 }
 f.progress(-1);
 if(f.out.done!=a.count())throw logic_error("incomplete deferred replay");
 for(auto& x:f.actors)if(x->pool.freeN!=x->cfg.cap||x->m.done!=x->assigned)
  throw logic_error("live deferred resource at drain");
}
// While resolving the next dispatch, reach() only advances prior assignments.
// An interruption therefore certifies the bands *before* that dispatch.
// During the final drain it certifies the complete routing tape.
template<class M> Witness22 play22(const Input& a,Options& opt,const PickCell22& cell,
                                  int k,Judge22 j,i64& cycles,i64& comparisons){
 Fleet<M> fleet(a,opt,cell.cfg,"-");fleet.out.judge=&j;
 bool done=true;
 try{
  if constexpr(Local17<M>::shared){
   if(j.tick)deferred22(fleet,j.tick,*j.counter,j.owners);
   else fleet.run();
  }else fleet.run();
 }
 catch(const Stop22&){done=false;}
 auto b=fleet.bands;
 if(!done&&opt.method=="kv-branch"&&b.spare.high>=0)b.spare=b.tight;
 if(!b.accepts(int(cell.cfg.size()),cell.limit))throw logic_error("invalid prefix certificate");
 int attached=0;
 for(auto& x:fleet.actors){cycles+=x->cycles;attached+=x->assigned;}
 comparisons+=fleet.comparisons;
 return {k,attached,a.count()-j.left,j.late_t,j.late_e,b,j.ok(),j.span};
}
bool matches22(const PickCell22& base,const Witness22& w,const PickCell22& target){
 if(!w.bands.accepts(int(target.cfg.size()),target.limit))return false;
 for(int k=0;k<w.bands.active;++k){
  const auto& x=base.cfg[k];const auto& y=target.cfg[k];
  if(x.batch!=y.batch||x.budget!=y.budget||x.chunk!=y.chunk||x.cap!=y.cap)return false;
 }
 return true;
}
// One full or proved-unnecessary execution per routed equivalence class.
struct MultiProof22 {
 Witness22 w;
 vector<Count22> fail;
 bool resolves(const vector<Goal22>& g,i64 cards,int n)const{
  if(w.completed==n)return true;
  for(size_t i=0;i<g.size();++i)
   if(cards<=g[i].gpus&&w.span<=g[i].ns/cards&&!fail[i].fail(g[i],n/10))return false;
  return true;
 }
};
// Nonnegative real prices and every positive width for one homogeneous template.
// Never stop a trajectory part way. Only the last bid certifies its cold suffix.
struct Steps22 {
 int n,k;
 vector<int> ids,top;
 vector<i64> end;
 vector<unsigned char> deleted;
 vector<pair<i64,i64>> points;
 Steps22(int n):n(n),k(n/10),ids(n),top(k+1),end(k+1),deleted(k+1){
  points.reserve(k+1);
 }
 // rows are no longer needed after this operation. Reuse the E2E column for ranks.
 size_t write(vector<pair<i64,i64>>& rows,ofstream& file){
  iota(ids.begin(),ids.end(),0);
  for(int j=0;j<2;++j){
   auto value=[&](int id){return j?rows[id].second:rows[id].first;};
   auto before=[&](int a,int b){return value(a)!=value(b)?value(a)>value(b):a>b;};
   auto last=ids.begin()+k+1;
   if(last!=ids.end())nth_element(ids.begin(),last,ids.end(),before);
   sort(ids.begin(),last,before);
   if(!j)copy(ids.begin(),last,top.begin());
  }
  for(int i=0;i<=k;++i)end[i]=rows[ids[i]].second;
  for(int i=0;i<n;++i)rows[ids[i]].second=i;
  fill(deleted.begin(),deleted.end(),0);
  points.clear();
  int at=k;
  for(int r=0;r<=k;++r){
   auto [t,rank]=rows[top[r]];
   // The strict TTFT failure set jumps over the entire tie group.
   if(!r||t!=rows[top[r-1]].first){
    if(!points.empty()&&points.back().second==end[at])points.pop_back();
    points.emplace_back(-t,end[at]);
   }
   if(r==k)break;
   if(rank<=k)deleted[rank]=1;
   if(rank>=at){
    do{--at;}while(at>=0&&deleted[at]);
    if(at<0)throw logic_error("missing E2E boundary");
   }
  }
  for(auto [minus_t,e]:points){
   file.write(reinterpret_cast<const char*>(&minus_t),sizeof(i64));
   file.write(reinterpret_cast<const char*>(&e),sizeof(i64));
  }
  return points.size();
 }
};

// One previous trajectory within a homogeneous price sweep. No hash comparison.
// A null active slot is virtual: it has received exactly the same IDs so far.
struct Actors22 {
 int n;
 vector<int> winner,birth;
 vector<Bid18> bids;
 vector<pair<i64,i64>> latency;
 i64 replay=0,hits=0,saved=0,lookups=0,issued=0;
 static WideTime space(int people,int width){
  return WideTime(people)*(sizeof(int)+sizeof(pair<i64,i64>)+WideTime(width)*sizeof(Bid18))
         +WideTime(width)*sizeof(int);
 }
 Actors22(int count,int width):n(count),winner(n,-1),birth(width,-1),
     bids(size_t(n)*width),latency(n){}
 template<class M>
 void run(Fleet<M>& f,Judge22& goal){
  auto& opt=f.opt;
  auto& actors=f.actors;
  auto peek=[&](Actor<M>& x,int i){
   i64 s=opt.sample(arrival17(f.a,i).ts);
   if(x.m.now<s)x.reach(s,true);
   return Bid18{x.resident(i),int(x.unfinished(s))};
  };
  auto open=[&](int j,int through){
   auto& x=actors[j];
   x=make_unique<Actor<M>>(f.a,f.settings[0]);
   x->owner=j;x->sink=&f.out;x->tape.dense=false;
   // Recreate the exact observation fences, including the one before this bid.
   for(int h=birth[j];h<=through;++h){
    if(h!=birth[j]){
     auto v=peek(*x,h),old=bids[size_t(h)*birth.size()+j];
     if(v.hit!=old.hit||v.load!=old.load)throw logic_error("local replay changed a bid");
    }
    if(h<through&&winner[h]==j){
     x->attach(h,arrival17(f.a,h));
     ++replay;
    }
   }
  };
  // Sweep width only increases, at most by one. Keep a fixed row stride.
  const size_t stride=birth.size();
  Cut18 extension{};
  f.interval.lo=opt.price;
  for(int i=0;i<n;++i){
   int active=int(actors.size()),best=0;
   Bid18* row=&bids[size_t(i)*stride];
   for(int j=0;j<active;++j){
    if(actors[j])row[j]=peek(*actors[j],i);
    else ++lookups;
   }
   if(active<f.count)row[active]={0,0};
   int size=active+(active<f.count);
   f.comparisons+=size-1;
   for(int j=1;j<size;++j)if(row[j].beats(row[best],opt.price))best=j;
   auto w=row[best];
   for(int j=0;j<size;++j)if(row[j].hit>w.hit)
    f.interval.compare(w.hit-row[j].hit,w.load-row[j].load,j<best);
   if(w.load)extension=max(extension,Cut18{w.load,w.hit,false});
   int old=winner[i];
   if(best==active){
    actors.emplace_back();
    bool changed=birth[best]!=i;
    birth[best]=i;
    if(changed)open(best,i);
   }
   if(old!=best){
    if(old>=0&&old<active&&!actors[old])open(old,i);
    if(!actors[best])open(best,i);
   }
   winner[i]=best;
   if(actors[best])actors[best]->attach(i,arrival17(f.a,i));
  }
  f.bands.active=int(actors.size());
  f.extended={max(f.interval.lo,extension),f.interval.hi};
  for(auto& x:actors){
   if(!x){++hits;continue;}
   x->reach(-1,true);
   issued+=x->assigned;
   if(x->pool.freeN!=x->cfg.cap||x->m.done!=x->assigned)
    throw logic_error("live resource after local replay");
  }
  // Only completely unchanged actors may supply final times.
  for(int i=0;i<n;++i)if(!actors[winner[i]]){
   auto [t,e]=latency[i];
   goal.span=max(goal.span,(arrival17(f.a,i).ts-goal.origin)+e);
   --goal.left;
   ++f.out.done;
   ++saved;
   goal.many->observe(t,e,goal.span,i);
  }
  if(f.out.done!=n)throw logic_error("incomplete local execution");
  latency=goal.many->rows;
 }
};

template<class M>
void prices22(const Input& a,Options& opt,const vector<Conf>& cfg,const string& mode,
              i64 tp,i64 bytes,const char* output,i64 width,i64 memory){
 auto fees=cfg[0].fees;
 if(tp<=0||tp>INT_MAX||(fees&&fees->tp!=tp))throw invalid_argument("TP disagrees with clock");
 if(endian::native!=endian::little)throw invalid_argument("little-endian index required");
 if(filesystem::exists(output))throw invalid_argument("index already exists");
 int n=a.count(),k=n/10;
 if(width>INT_MAX)throw invalid_argument("replica bound above INT_MAX");
 const int limit=width?int(min<i64>(n,width)):n;
 auto need=Actors22::space(n,limit);
 unique_ptr<Actors22> cache;
 if(!fees&&need<=memory)cache=make_unique<Actors22>(n,limit);
 const bool compact=mode=="steps";
 const vector<Goal22> none;
 Reduce22 capture(none,compact?"pairs":mode,n,bytes);
 unique_ptr<Steps22> steps;
 if(compact){
  capture.scratch+=size_t(n)*sizeof(int)+size_t(k+1)*(sizeof(int)+sizeof(i64)+1+sizeof(pair<i64,i64>));
  if(capture.scratch>size_t(bytes))throw invalid_argument("index_bytes too small for steps");
  steps=make_unique<Steps22>(n);
 }
 ofstream file;
 file.exceptions(ios::failbit|ios::badbit);
 file.open(output,ios::binary);
 opt.method="kv-prices";
 vector<Interval18> todo(1),next;
 i64 executions=0,cycles=0,comparisons=0;
 cout<<"{\"n\":"<<n<<",\"tp\":"<<tp<<",\"actual\":\""<<mode<<"\",\"index_bytes\":"
     <<capture.scratch<<",\"max_replicas\":"<<width
     <<",\"actor_bytes\":"<<(cache?i64(need):0)<<",\"witness\":[";
 for(int m=1;!todo.empty()&&(!width||m<=width);++m){
  if(m>n)throw logic_error("price sweep exceeded population");
  opt.width=m;
  next.clear();
  for(auto segment:todo)for(auto t=segment.lo;t<segment.hi;){
   opt.price=t;
   Judge22 j{INT64_MAX,INT64_MAX,k,n,0,0,false};
   j.lease=INT64_MAX;j.origin=arrival17(a,0).ts;j.many=&capture;
   capture.reset(tp*m,0);
   Fleet<M> fleet(a,opt,cfg,"-");
   fleet.out.judge=&j;
   if(cache)cache->run(fleet,j);else fleet.run();
   auto tight=fleet.interval,spare=fleet.extended;
   if(j.left||capture.done!=n||fleet.bands.active!=m||tight.lo<t||t<tight.lo||
      tight.empty()||segment.hi<tight.hi)
    throw logic_error("incomplete price witness");
   // Only prices below the cold-worker bound need a wider simulation.
   auto end=spare.empty()?tight.hi:spare.lo;
   if(t<end){
    if(!next.empty()&&!(next.back().hi<t))next.back().hi=end;
    else next.push_back({t,end});
   }
   for(auto& x:fleet.actors)if(x)cycles+=x->cycles;
   comparisons+=fleet.comparisons;
   size_t records;
   if(compact)records=steps->write(capture.rows,file);
   else{capture.save(file);records=mode=="pairs"?n:2*(k+1);}
   cout<<(executions?",":"")<<"{\"ordinal\":"<<executions<<",\"active\":"<<m
       <<",\"tight\":"<<tight<<",\"spare\":"<<spare<<",\"span_ns\":"<<j.span
       <<",\"done\":"<<capture.done<<",\"records\":"<<records<<'}';
   ++executions;
   t=tight.hi;
  }
  todo.swap(next);
 }
 file.close();
 cout<<"],\"executions\":"<<executions<<",\"comparisons\":"<<comparisons<<",\"cycles\":"<<cycles;
 if(cache)cout<<",\"local_replays\":"<<cache->replay<<",\"same_actors\":"<<cache->hits
              <<",\"saved\":"<<cache->saved<<",\"issued\":"<<cache->issued<<",\"bid_hits\":"<<cache->lookups;
 if(fees)fees->report(cout);
 cout<<"}\n";
}

void bundle22(const Input& a,Options& opt,const vector<PickCell22>& grid,Fees18* fees,
              const string& mode,i64 tp,i64 bytes,i64 last,const char* output){
 int size;
 if(tp<=0||tp>INT_MAX||(fees&&fees->tp!=tp))throw invalid_argument("TP disagrees with clock");
 if(!(cin>>size)||size<1||size>4096)throw invalid_argument("need 1..4096 queries");
 vector<Goal22> goals(size);
 for(auto& q:goals)
  if(!(cin>>q.t>>q.e>>q.gpus>>q.ns>>q.joint)||min({q.t,q.e,q.gpus,q.ns})<0||(q.joint!=0&&q.joint!=1))
   throw invalid_argument("invalid TTFT/E2E/card/spending/criterion tuple");
 string stray;
 if(cin>>stray)throw invalid_argument("trailing query input");
 int n=a.count();
 Reduce22 reduce(goals,mode,n,bytes);
 ofstream saved;
 if(reduce.store){
  if(endian::native!=endian::little)throw invalid_argument("little-endian index required");
  if(filesystem::exists(output))throw invalid_argument("index already exists");
  saved.exceptions(ios::failbit|ios::badbit);
  saved.open(output,ios::binary);
 }
 vector<MultiProof22> proofs;
 vector<int> refs;
 i64 cycles=0,comparisons=0,completed=0;
 int executions=0;
 for(int k=0;k<int(grid.size());++k){
  auto& cell=grid[k];
  i64 cards=tp*i64(cell.cfg.size());
  int ref=0;
  for(;ref<int(proofs.size());++ref){
   auto& p=proofs[ref];
   if(matches22(grid[p.w.origin],p.w,cell)&&p.resolves(goals,cards,n))break;
  }
  if(ref==int(proofs.size())){
   Judge22 j{INT64_MAX,INT64_MAX,n/10,n,0,0,false};
   j.origin=arrival17(a,0).ts;j.span=last-j.origin;j.lease=INT64_MAX;
   j.many=&reduce;
   opt.limit=cell.limit;opt.width=int(cell.cfg.size());
   Witness22 w{k,0,0,0,0,{},false,j.span};
   if(reduce.reset(cards,j.span)){
    bool simple=true;for(auto& c:cell.cfg)simple&=c.chunk>=c.budget||c.chunk<=P;
    if(a.ids)w=play22<FrontPool>(a,opt,cell,k,j,cycles,comparisons);
    else if(simple)w=play22<Private15>(a,opt,cell,k,j,cycles,comparisons);
    else w=play22<Anon15>(a,opt,cell,k,j,cycles,comparisons);
    ++executions;
    if(w.completed!=reduce.done)throw logic_error("missing completion");
    completed+=w.completed;
    reduce.finish();
    if(reduce.store)reduce.save(saved);
   }
   proofs.push_back({w,reduce.count});
   if(!proofs.back().resolves(goals,cards,n))throw logic_error("open decision");
  }
  refs.push_back(ref);
 }
 if(reduce.store)saved.close();
 cout<<"{\"n\":"<<n<<",\"tp\":"<<tp<<",\"allowance\":"<<n/10<<",\"actual\":\""<<(reduce.store?mode:reduce.mode)
     <<"\",\"index_bytes\":"<<reduce.scratch<<",\"executions\":"<<executions<<",\"cycles\":"<<cycles
     <<",\"comparisons\":"<<comparisons<<",\"completed\":"<<completed<<",\"source\":[";
 for(size_t i=0;i<refs.size();++i)cout<<(i?",":"")<<proofs[refs[i]].w.origin;
 cout<<"],\"witness\":[";
 for(auto& p:proofs){
  const auto& w=p.w;const auto& b=w.bands;
  if(&p!=proofs.data())cout<<',';
  cout<<"{\"ordinal\":"<<w.origin<<",\"sent\":"<<w.dispatched<<",\"done\":"<<w.completed
      <<",\"span_ns\":"<<w.span<<",\"active\":"<<b.active<<",\"tight\":["<<b.tight.low<<','<<b.tight.high
      <<"],\"spare\":["<<b.spare.low<<','<<b.spare.high<<"],\"misses\":[";
  for(int i=0;i<size;++i){
   auto f=p.fail[i];cout<<(i?",":"")<<'['<<f.t<<','<<f.e<<','<<f.both<<']';
  }
  cout<<"]}";
 }
 cout<<"],\"answers\":[";
 for(int i=0;i<size;++i){
  const auto& q=goals[i];
  string word;vector<int> ties;
  i64 best=-1;
  for(size_t k=0;k<refs.size();++k){
   const auto& p=proofs[refs[k]];
   i64 cards=tp*i64(grid[k].cfg.size());
   bool ok=cards<=q.gpus&&p.w.span<=q.ns/cards&&!p.fail[i].fail(q,n/10);
   word+=ok?'1':'0';
   if(ok){
    i64 bill=p.w.span*cards;
    if(best<0||bill<best){ties.clear();best=bill;}
    if(bill==best)ties.push_back(int(k));
   }
  }
  cout<<(i?",":"")<<"{\"verdicts\":\""<<word<<"\",\"first\":"
      <<(ties.empty()?"null":to_string(word.find('1')))<<",\"min_gpu_ns\":"
      <<(best<0?"null":to_string(best))<<",\"ties\":[";
  for(size_t j=0;j<ties.size();++j)cout<<(j?",":"")<<ties[j];
  cout<<"]}";
 }
 cout<<']';
 if(fees)fees->report(cout);
 cout<<"}\n";
}

void search22(const Input& a,Options& opt,const vector<PickCell22>& grid,const Judge22& init,
              bool first,Fees18* fees,Load22 load,int tp,i64 gpu_ns){
 vector<Witness22> proofs;
 vector<int> refs;
 string results;
 int chosen=-1,simulated=0;
 i64 cycles=0,comparisons=0,completed=0,assigned=0;
 for(int k=0;k<int(grid.size());++k){
  auto& cell=grid[k];
  bool impossible=slots22(cell)<=load.capacity;
  Judge22 j=init;
  if(tp)j.lease=(cell.spend<0?gpu_ns:cell.spend)/tp/i64(cell.cfg.size());
  int ref=0;
  for(;ref<int(proofs.size());++ref){
   auto& w=proofs[ref];
   if(init.ok()&&!w.dispatched&&!w.valid&&!impossible)continue;
   // An over-budget prefix does not give the full duration. A smaller
   // fleet that could fit must continue with its own execution.
   if(tp&&w.valid&&w.completed<a.count()&&w.span<=j.lease)continue;
   if(matches22(grid[w.origin],w,cell))break;
  }
  if(ref==int(proofs.size())){
   opt.limit=cell.limit;opt.width=int(cell.cfg.size());
   bool simple=true;
   for(auto& x:cell.cfg)simple&=x.chunk>=x.budget||x.chunk<=P;
   Witness22 w;
   if(!init.ok())w={k,0,0,init.late_t,init.late_e,{},false,j.span};
   else if(impossible)w={k,0,0,init.late_t,load.misses,{},false,j.span};
   else if(tp&&j.span>j.lease)w={k,0,0,j.late_t,j.late_e,{},true,j.span};
   else if(a.ids)w=play22<FrontPool>(a,opt,cell,k,j,cycles,comparisons);
   else if(simple)w=play22<Private15>(a,opt,cell,k,j,cycles,comparisons);
   else w=play22<Anon15>(a,opt,cell,k,j,cycles,comparisons);
   simulated+=w.dispatched!=0;
   proofs.push_back(w);assigned+=w.dispatched;completed+=w.completed;
  }
  refs.push_back(proofs[ref].origin);
  bool ok=proofs[ref].valid&&(!tp||proofs[ref].span<=j.lease);
  results+=ok?'1':'0';
  if(ok&&chosen<0){chosen=k;if(first)break;}
 }
 cout<<"{\"first_feasible\":"<<(chosen<0?"null":to_string(chosen))<<",\"searched\":"<<refs.size()
     <<",\"verdicts\":\""<<results<<"\",\"n\":"<<a.count()<<",\"allowance\":"<<init.allowance
     <<",\"floor\":["<<init.late_t<<','<<init.late_e<<"],\"executions\":"<<simulated
     <<",\"pressure\":{\"slots\":"<<load.capacity<<",\"clip_ns\":"<<load.clip
     <<",\"misses\":"<<load.misses<<",\"summed\":"<<int(load.summed)
     <<",\"percentile\":"<<load.percentile<<",\"tariff\":"<<load.tariff<<"}"
     <<",\"dispatched\":"<<assigned<<",\"completed\":"<<completed
     <<",\"cycles\":"<<cycles<<",\"comparisons\":"<<comparisons<<",\"source\":[";
 for(size_t i=0;i<refs.size();++i)cout<<(i?",":"")<<refs[i];
 cout<<"],\"witness\":[";
 for(auto& w:proofs){
  auto b=w.bands;
  if(&w!=proofs.data())cout<<',';
  cout<<'['<<w.origin<<','<<w.dispatched<<','<<w.completed<<','<<w.t<<','<<w.e
      <<','<<b.active<<','<<b.tight.low<<','<<b.tight.high<<','<<b.spare.low<<','<<b.spare.high<<']';
 }
 cout<<"],\"deferred\":["<<init.counter->keys<<','<<init.counter->loads<<','<<init.counter->reaches<<']';
 if(init.cost.budget){
  auto& c=init.cost;
  cout<<",\"prefill\":{\"budget\":"<<c.budget<<",\"full_misses\":"<<c.packed
      <<",\"extra_misses\":"<<c.extra<<",\"unit_ns\":"<<c.unit<<",\"seen_bytes\":"<<c.bytes<<'}';
 }
 if(tp){
  cout<<",\"lease\":{\"tp\":"<<tp<<",\"max_gpu_ns\":"<<gpu_ns<<",\"span_ns\":[";
  for(size_t k=0;k<proofs.size();++k)cout<<(k?",":"")<<proofs[k].span;
  cout<<']';
  if(grid.front().spend>=0){
   cout<<",\"pool_gpu_ns\":[";
   for(size_t k=0;k<refs.size();++k)cout<<(k?",":"")<<grid[k].spend;
   cout<<']';
  }
  cout<<'}';
 }
 if(fees)fees->report(cout);
 cout<<"}\n";
}
}

int main(int argc,char** argv)try{
 bool audit=argc==11&&string_view(argv[9])=="--audit22";
 bool bound=argc==13&&string_view(argv[9])=="--surface22";
 bool capture=bound||(argc==11&&string_view(argv[9])=="--index22");
 bool mask_file=argc==11&&string_view(argv[9])=="--masks22";
 bool pool_caps=argc==12&&string_view(argv[9])=="--pool-lease22";
 bool rental=pool_caps||(argc==12&&string_view(argv[9])=="--lease22");
 if(argc!=9&&!audit&&!rental&&!mask_file&&!capture)
  throw invalid_argument("TRACE CLOCK METHOD PERIOD DELAY TTFT E2E first|all [--lease22|--pool-lease22 TP MAX_GPU_NS] < GRID");
 ios::sync_with_stdio(false);cin.tie(nullptr);strong_width=32768;
 string path=argv[1],clock=argv[2],mode=argv[3],query=argv[8];
 const bool many=query=="multi";
 const bool prices=query=="prices";
 if(bound&&!prices)throw invalid_argument("--surface22 requires prices");
 if(prices&&(!capture||(mode!="steps"&&mode!="pairs"&&mode!="tails")))
  throw invalid_argument("prices needs pairs, tails or steps and --index22");
 if(!prices&&capture&&(!many||(mode!="pairs"&&mode!="tails")))throw invalid_argument("--index22 requires pairs or tails multi");
 if(many&&!capture&&(argc!=9||(mode!="tiles"&&mode!="retain"&&mode!="direct"&&mode!="rank")))
  throw invalid_argument("multi expects direct, retain, rank or tiles with no extra flags");
 if(!many&&!prices&&query!="first"&&query!="all")throw invalid_argument("expected first or all");
 bool weighted=mode=="price90",p90=mode=="peak90"||weighted;
 bool packed=mode=="saturate"||mode=="fresh"||mode=="cohort";
 if(!many&&!prices&&mode!="full"&&mode!="stop"&&mode!="branch"&&mode!="floor"&&mode!="sample"&&mode!="deep"&&mode!="peak"&&mode!="spill"&&mode!="defer"&&mode!="asc"&&!p90&&!packed)
  throw invalid_argument("expected full, stop, branch, floor, sample, deep, peak, spill, peak90, price90, saturate, fresh, cohort, asc or defer");
 string route=mode=="branch"?"kv-branch":mode=="sample"?"kv-frontier-sample":
              mode=="deep"?"kv-frontier-deep":"kv-frontier";
 Options opt{KV,route,number22(argv[4]),number22(argv[5]),{},"","-"};
 Conf c{};c.apc=1;c.reserve=1;c.mode=120;c.gap=c.suppress=c.trim=true;c.gate=false;c.calendar=0;
 unique_ptr<Profile> profile;
 unique_ptr<Fees18> fees;
 if(clock.starts_with("@offline:")||clock.starts_with("@replay-offline:")){
  fees=make_unique<Fees18>(clock.substr(clock.find(':')+1),"offline");
  fees->replay=clock.starts_with("@replay-offline:");
  fees->index_decode();c.fees=fees.get();c.mixed_jump=false;
 }else if(clock=="stages")c.fixed=true;
 else if(clock.starts_with("@"))throw invalid_argument("expected @offline: or @replay-offline:");
 else if(clock!="position"){profile=make_unique<Profile>(clock);c.profile=profile.get();}
 Input a;
 if(!flat16(a,path,true,true))a=Input(path,true,true);
 for(int w:a.widths)if(w>strong_width)throw invalid_argument("path too wide");
 int n=a.count(),need=0,quantum=0;i64 last=0;
 if(n<1||!a.size.empty())throw invalid_argument("external requests required");
 for(int i=0;i<n;++i){
  auto r=arrival17(a,i);
  if(r.ts<last||r.p<=0||r.d<=0||work17(r)>=524288||(fees&&work17(r)>40960))
   throw invalid_argument("invalid length or unsorted arrival");
  last=r.ts;need=max(need,pages(work17(r)));
 }
 i64 gpu_ns=rental?number22(argv[11]):-1;
 auto grid=grid22(c,need,quantum,pool_caps,gpu_ns,many);
 if(prices){
  if(grid.size()!=1||grid[0].cfg.size()!=1||grid[0].limit)
   throw invalid_argument("prices needs exactly one template, zero placeholder");
  const auto& cfg=grid[0].cfg;
  auto sweep=[&]<class M>(){prices22<M>(a,opt,cfg,mode,number22(argv[6]),number22(argv[7]),argv[10],bound?number22(argv[11]):0,bound?number22(argv[12]):0);};
  if(a.ids)sweep.template operator()<FrontPool>();
  else if(cfg[0].chunk>=cfg[0].budget||cfg[0].chunk<=P)sweep.template operator()<Private15>();
  else sweep.template operator()<Anon15>();
  return 0;
 }
 if(many){
  bundle22(a,opt,grid,c.fees,mode,number22(argv[6]),number22(argv[7]),last,capture?argv[10]:nullptr);
  return 0;
 }
 Judge22 j{number22(argv[6]),number22(argv[7]),n/10,n,0,0,mode!="full"};
 vector<unsigned char> forced;
 i64 tick=0;
 bool pressure=mode=="peak"||mode=="spill"||p90;
 if(mode=="floor"||pressure||mode=="defer"||mode=="asc"||packed){
  forced=floor22(a,c,quantum,j,tick);
  if(!forced.empty())j.forced=forced.data();
  if(packed)packed22(a,grid,j,forced,mode!="saturate",mode=="cohort");
 }
 if(mask_file){
  if(!j.forced||!j.cost.budget)throw invalid_argument("need a supported prefill proof");
  if(filesystem::exists(argv[10]))throw invalid_argument("mask already exists");
  ofstream evidence;
  evidence.exceptions(ios::badbit|ios::failbit);
  evidence.open(argv[10],ios::binary);
  evidence.write(reinterpret_cast<const char*>(forced.data()),n);
  evidence.close();
 }
 DelayCount22 counts;
 j.counter=&counts;
 if(mode=="defer"&&a.ids&&!c.fixed&&!c.fees){
  j.tick=tick;
  for(auto& cell:grid)if(((cell.cfg.size()+63)/64)*a.widths.size()>4194304)j.tick=0;
 }
 const bool ascending=mode=="asc";
 if(ascending){
  for(auto& cell:grid)for(auto& x:cell.cfg){
   const auto& y=cell.cfg.front();
   if(x.batch!=y.batch||x.budget!=y.budget||x.chunk!=y.chunk||x.cap!=y.cap)
    throw invalid_argument("asc requires homogeneous replicas per cell");
  }
  opt.method="kv-plane";
 }
 vector<int> owners;
 ofstream detail;
 if(audit){
  if(!j.tick||grid.size()!=1||!j.ok()||j.t!=INT64_MAX||j.e!=INT64_MAX)
   throw invalid_argument("audit requires a single deferred cell and unconstrained SLOs");
  if(filesystem::exists(argv[10]))throw invalid_argument("detail already exists");
  detail.exceptions(ios::badbit|ios::failbit);detail.open(argv[10]);
  detail<<"id,instance,send,admit,first,finish,hit,preempt,computed\n";
  owners.resize(n);j.owners=&owners;j.detail=&detail;j.stop=false;
 }
 Load22 cap=pressure?capacity22(a,grid,quantum,tick,j,mode=="spill",p90?90:75):Load22{};
 if(weighted&&c.profile&&tick&&j.ok()){
  i64 largest=0;
  for(auto& cell:grid)largest=max(largest,slots22(cell));
  for(int tariff=1;tariff<=2&&cap.capacity<largest;++tariff){
   auto trial=capacity22(a,grid,quantum,tick,j,false,90,tariff);
   if(trial.capacity>cap.capacity)cap=trial;
  }
 }
 int tp=0;
 if(rental){
  i64 cards=number22(argv[10]);
  if(cards<=0||cards>INT_MAX||(fees&&fees->tp!=cards))throw invalid_argument("invalid TP for clock");
  tp=int(cards);
  j.origin=arrival17(a,0).ts;
  j.span=last-j.origin;
 }
 search22(a,opt,grid,j,query=="first",c.fees,cap,tp,gpu_ns);
 if(audit)detail.close();
}catch(const exception& e){
 cerr<<"pick: "<<e.what()<<'\n';return 2;
}
