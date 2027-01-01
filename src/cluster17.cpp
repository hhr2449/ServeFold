#define SF_ROUTING18
#include "fees18.hpp"
#include "kernel.hpp"
#include "watch18.hpp"
#include "ledger.hpp"
#include "sampling.hpp"
#include "length_only.hpp"
#include "range.hpp"
#include "segments.hpp"
#include "memory.hpp"
#include "plan.hpp"
#include "../baselines/strong.hpp"
#include "layout.hpp"
#include "fuse.hpp"
#include "index5.hpp"
#include "../baselines/front.hpp"
#include "hot.hpp"
#include "chunk.hpp"
#include "adaptive.hpp"
#include "epoch.hpp"
#include "private15.hpp"
#include "threshold16.hpp"
#include "window16.hpp"
#include "online20.hpp"
#include "exact22.hpp"
#include "input22.hpp"
#include "route17.hpp"
#include "published22.hpp"
#include "fast23.hpp"
#include "live23.hpp"
#include <bit>
#include <filesystem>

namespace {
using Event=pair<i64,int>;
enum Route {RR,Map,Least,Queue,Work,KV};
#include "append17.hpp"
#include "cover18.hpp"
#include "price18.hpp"
struct Options {
 Route route;
 string method;
 i64 period,delay;
 vector<int> owners;
 string routes,scenario;
 int limit=INT_MAX,width=0;
 Cut18 price{};
 Online20* bridge=nullptr;
 sf22::Exact* exact=nullptr;
 Live23 graph23;
 bool priced()const{return method=="kv-price"||method=="kv-prices";}
 bool plane()const{return method=="kv-prices"||method=="kv-plane"||method=="kv-plane-branch"||method=="kv-plane-deep";}
 bool gated()const{return method.starts_with("kv-limit")||frontier()||plane();}
 bool frontier()const{return method=="kv-frontier"||method=="kv-frontier-sample"||method=="kv-frontier-deep"||method=="kv-suffix"||method=="kv-branch";}
 bool lazy()const{return priced()||plane()||frontier()||method=="kv-limit";}
 i64 sample(i64 t)const{
  i64 s=max<i64>(0,t-delay);
  return period?s-s%period:s;
 }
 bool cover()const{return method=="kv-width"||method=="kv-guard"||method=="kv-cover";}
 bool prefix()const{return method=="prefix";}
 bool ordered()const{return method=="reference"||method=="heap"||method=="elastic20";}
 bool online()const{return route>=Least;}
};

template<class M>struct Actor:ArrayEngine<M,MaxBatch,Local17<M>>{
 using Base=ArrayEngine<M,MaxBatch,Local17<M>>;
 using Base::cfg;using Base::m;
 Actor(const Input& a,Conf c):Base(a,c){}
 i64 ready()const{
  if(!this->idle())return m.now;
  if(this->id<0)return -1;
  return max(m.now,this->current.ts);
 }
 void advance(i64 t){
  ++this->cycles;
  this->pending_count=this->pending_work=0;
  if(cfg.fees&&cfg.fees->replay&&this->idle())this->clock22.resume(this->current.ts);
  m.idle_ns+=t-m.now;m.now=t;
  if(cfg.jump){
   if(this->calendar.minimum&&this->calendar.advance(*this,INT_MAX))return;
   if((cfg.mixed_jump&&this->mixed(INT_MAX))||this->jump(INT_MAX)){
    m.observe(this->live.size(),this->pool.freeN);
    return;
   }
  }
  this->template step<false>();
 }
 void reach(i64 cut,bool keys){
  this->until=cut;
  // The last local completion can be later than the sample. Do not
  // expose its delivery until then. A key read also fences reservations.
  // With a zero-priced suffix the last grant can start AND finish
  // exactly at the next observation. A completion calendar must not
  // publish that future grant merely because its finish is <= cut.
  cfg.policy_event=keys||(cfg.profile&&this->calendar.minimum)?cut:-1;
  i64 t;
  while((t=ready())>=0&&(cut<0||t<cut))advance(t);
 }
};

template<class M>struct Fleet {
 const Input& a;
 const Options& opt;
 const vector<Conf>& settings;
 Output17 out;
 ofstream routes;
 void log_route(int i,i64 sample,int j,int hit,i64 unfinished){
  routes<<i<<','<<arrival17(a,i).ts<<','<<sample<<','<<j<<','<<hit<<','<<unfinished<<'\n';
 }
 vector<unique_ptr<Actor<M>>> actors;
 priority_queue<Event,vector<Event>,greater<Event>> agenda;
 i64 pops=0,boundaries=0,readers=0,decisions=0,comparisons=0;
 int count;
 size_t agenda_peak=0;
 vector<Event> tree;
 vector<unsigned char> armed;
 i64 edits=0;
 // Count-based routes have a single winner until an assignment or a
 // visible transition. A pending completion wakes at equality (~j<0).
 // A new launch only wakes on a strictly later observation.
 void arm(int j,i64 s){
  if(armed[j])return;
  auto& x=*actors[j];
  if(x.pending_count&&x.m.now>s&&opt.route!=Queue)agenda.emplace(x.m.now,~j);
  else if(auto t=x.ready();t>=0)agenda.emplace(t,j);
  else return;
  armed[j]=1;agenda_peak=max(agenda_peak,agenda.size());
 }
 void refresh(int j,i64 s){
  auto& x=*actors[j];
  i64 load=opt.route==Queue?x.queued():opt.route==Least?x.unfinished(s):x.backlog(s);
  score(j,load);
 }
 void score(int j,i64 load){
  int p=count+j;
  if(tree[p].first==load)return;
  tree[p]={load,j};++edits;
  while((p/=2)>0){
   auto winner=min(tree[2*p],tree[2*p+1]);
   ++comparisons;
   if(tree[p]==winner)break;
   tree[p]=winner;
  }
 }
 // At most one speculative singleton per actor. A later observation at
 // or after the end certifies the whole row. If no idle winner exists,
 // restore only the unsealed tails and continue at the same input ID.
 struct Solo {
  i64 now=0,busy=0,steps=0,computed=0;
  int done=0,id=-1;
  int quantum;
  i64 duration(int tokens,int rounds,bool fixed)const{
   return 5000000LL*rounds+(fixed?0:40000LL*tokens+i64(tokens)*(tokens+1)/2);
  }
 };
 vector<Solo> lone;
 vector<i64> finish_at;
 int certified=0;
 bool handoff=false;
 void seal(int j){
  auto& x=lone[j];
  if(x.id<0)return;
  auto r=arrival17(a,x.id);
  int k=(r.p-1)/x.quantum+1;
  BasicReq b;
  b.id=x.id;b.ts=b.admit=r.ts;
  b.first=r.ts+x.duration(r.p,k,settings[j].fixed);
  b.end=finish_at[j];b.computed=work17(r);
  out.emit(j,b,r.d);
  ++certified;++x.done;
  x.now=b.end;x.busy+=b.end-b.ts;x.steps+=k+r.d-1;x.computed+=b.computed;
 }
 void solo(){
  lone.resize(count);finish_at.resize(count);
  for(int j=0;j<count;++j)lone[j].quantum=min(settings[j].budget,settings[j].chunk);
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   auto r=arrival17(a,i);
   auto s=opt.sample(r.ts);
   int j=0;
   while(j<count&&finish_at[j]>s)++j;
   comparisons+=j;
   if(j==count){
    handoff=true;
    initialize();
    for(int h=0;h<count;++h){
     auto& x=*actors[h];auto& t=lone[h];auto& m=x.m;
     m.now=t.now;m.idle_ns=t.now-t.busy;
     m.done=m.client=x.assigned=t.done;m.steps=t.steps;m.computed=t.computed;
     x.attach(t.id,arrival17(a,t.id));
    }
    horizon(i);return;
   }
   if(s!=last){++boundaries;last=s;}
   ++decisions;seal(j);
   auto& t=lone[j];
   t.id=i;
   finish_at[j]=time_after(r.ts,t.duration(work17(r),(r.p-1)/t.quantum+r.d,settings[j].fixed));
  }
  for(int j=0;j<count;++j)seal(j);
 }
 // Every emitted token costs at least one 5 ms round on the two
 // analytical clocks, including after eviction. A zero-charge recovery
 // cannot emit. Table clocks require a proven positive floor.
 i64 price_floor=5000000;
 static constexpr Event never{INT64_MAX,INT_MAX};
 vector<Event> wake;
 i64 wake_cmp=0,wake_visits=0;
 void alarm(int j,Event e){
  int p=count+j;
  if(wake[p]==e)return;
  wake[p]=e;
  while((p/=2)>0){
   auto a=min(wake[2*p],wake[2*p+1]);
   ++wake_cmp;
   if(wake[p]==a)break;
   wake[p]=a;
  }
 }
 void inserted(int j,const Arrival16& r){
  Event e{time_after(r.ts,WideTime(price_floor)*r.d),j};
  if(e<wake[count+j])alarm(j,e);
 }
 Event next_delivery(int j,i64 s){
  auto& x=*actors[j];
  if(x.pending_count&&x.m.now>s)return {x.m.now,j};
  auto start=x.ready();
  if(start<0)return never;
  // A waiting or preempted row can emit on the next launch.
  int left=1;
  if(x.id<0&&x.retry.empty()){
   left=INT_MAX;
   for(size_t k=0;k<x.live.size();++k)left=min(left,x.hot[k].left);
   wake_visits+=x.live.size();
  }
  return {time_after(start,WideTime(price_floor)*left),j};
 }
 void horizon(int first=0){
  if(auto p=settings[0].profile){
   // Every grant uses at least one token. Nonnegative corrections
   // preserve the fixed component, including the extrapolated tail.
   price_floor=*min_element(p->fixed+1,p->fixed+4097);
   if(price_floor<=0||*min_element(begin(p->coef),end(p->coef))<0)
    throw invalid_argument("horizon needs positive token fees and nonnegative coefficients");
   for(auto& row:p->dec)if(*min_element(begin(row),end(row))<0)
    throw invalid_argument("horizon needs nonnegative decode corrections");
  }
  wake.assign(2*count,never);
  tree.resize(2*count);
  for(int j=0;j<count;++j)tree[count+j]={0,j};
  for(int j=count-1;j>0;--j)tree[j]=min(tree[2*j],tree[2*j+1]);
  if(first)for(int j=0;j<count;++j){
   refresh(j,opt.sample(arrival17(a,first).ts));
   inserted(j,actors[j]->current);
  }
  i64 last=-1;
  for(int i=first;i<a.count();++i){
   auto row=arrival17(a,i);
   i64 s=opt.sample(row.ts);
   if(s!=last){
    ++boundaries;last=s;
    while(wake[1]<Event{s,INT_MAX}){
     int j=wake[1].second;
     ++readers;actors[j]->reach(s,false);
     refresh(j,s);alarm(j,next_delivery(j,s));
    }
   }
   int j=tree[1].second;++decisions;
   actors[j]->attach(i,row);
   refresh(j,s);inserted(j,row);
  }
 }
 vector<Append17> tails;
 i64 sealed_reports=0,tail_blocks=0,tail_shifts=0,tail_shared=0;
 void append_all(){
  tails.resize(count);
  const bool large=opt.online()&&count>64;
  if(large){
   wake.assign(2*count,never);
   tree.resize(2*count);
   for(int j=0;j<count;++j)tree[count+j]={0,j};
   for(int j=count-1;j>0;--j)tree[j]=min(tree[2*j],tree[2*j+1]);
  }
  auto update=[&](int j){
   auto& x=tails[j];
   alarm(j,x.debt?Event{x.due(),j}:never);
   score(j,x.debt);
  };
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   auto r=arrival17(a,i);
   i64 s=opt.sample(r.ts);
   int j=0;
   if(!opt.online()){
    j=opt.route==RR?i%count:opt.owners.at(i);
    if(j<0||j>=count)throw invalid_argument("instance outside configured pool");
   }else{
    if(s!=last){last=s;++boundaries;}
    ++decisions;
    if(large){
     while(wake[1]<Event{s,INT_MAX}){
      int h=wake[1].second;
      ++readers;tails[h].observe(h,s,opt.route,a,out);update(h);
     }
     j=tree[1].second;
    }else{
     for(int h=0;h<count;++h){
      auto& x=tails[h];
      if(x.debt&&x.due()<=s){++readers;x.observe(h,s,opt.route,a,out);}
      if(h){++comparisons;if(x.debt<tails[j].debt)j=h;}
      if(!tails[j].debt)break;
     }
    }
   }
   tails[j].add(j,i,r,s,opt.route,a,out,settings[j]);
   if(large)update(j);
  }
  lone.resize(count);
  for(int j=0;j<count;++j){
   auto& x=tails[j];x.observe(j,INT64_MAX,opt.route,a,out);
   if(x.debt)throw logic_error("unreported delivery");
   auto& t=lone[j];
   t.now=x.finish;t.busy=x.busy;t.done=x.done;t.computed=x.work;
   t.steps=x.busy/Append17::tick-x.mixed;
   tail_shifts+=x.shifts;tail_blocks+=x.blocks;tail_shared+=x.shared;
   sealed_reports+=x.lag;
  }
 }
 void indexed(){
  armed.resize(count);tree.resize(count*2);
  for(int j=0;j<count;++j)tree[count+j]={0,j};
  for(int j=count-1;j>0;--j)tree[j]=min(tree[2*j],tree[2*j+1]);
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   auto row=arrival17(a,i);
   i64 s=opt.sample(row.ts);
   if(s!=last){
    ++boundaries;last=s;
    while(!agenda.empty()&&agenda.top()<Event{s,0}){
     int h=agenda.top().second;
     int j=h<0?~h:h;
     agenda.pop();++pops;armed[j]=0;
     ++readers;actors[j]->reach(s,false);
     refresh(j,s);arm(j,s);
    }
   }
   int j=tree[1].second;++decisions;
   actors[j]->attach(i,row);
   refresh(j,s);arm(j,s);
  }
  // No more score observations. Drain independently in progress(-1).
 }
 Fleet(const Input& src,const Options& o,const vector<Conf>& cfg,const string& path):
     a(src),opt(o),settings(cfg),count(o.plane()?o.width:int(cfg.size())){
  out.exact=o.exact;
  out.start(a.count(),path);
  if(!opt.routes.empty()){
   routes.exceptions(ios::badbit|ios::failbit);
   routes.open(opt.routes,ios::binary);
   routes<<"id,send_ns,sample_ns,instance,visible_prefix_pages,unfinished_before\n";
  }
  if(opt.method!="solo"&&opt.method!="append"&&opt.method!="elastic20"&&!opt.lazy())initialize();
 }
 void activate(){
  int j=actors.size();
  auto& x=*actors.emplace_back(make_unique<Actor<M>>(a,settings[opt.plane()?0:j]));
  x.sink=&out;x.owner=j;
  x.tape.dense=opt.method=="reference"||opt.method=="simple"||opt.method=="dense";
 }
 void initialize(){for(int j=0;j<count;++j)activate();}
 void schedule(int j){
  i64 t=actors[j]->ready();
  if(t>=0){
   agenda.emplace(t,j);agenda_peak=max(agenda_peak,agenda.size());
  }
 }
 vector<Published22> published;
 vector<Commit23> commit23;
 void progress(i64 cut){
  ++boundaries;
  if(!opt.ordered()){
   for(auto& x:actors){
    if(cut>=0&&x->m.now>=cut)continue;
    ++readers;x->reach(cut,opt.route==KV||opt.method=="simple");
   }
   return;
  }
  while(!agenda.empty()&&(cut<0||agenda.top().first<cut)){
   auto [t,j]=agenda.top();agenda.pop();++pops;
   auto& x=*actors[j];x.until=cut;x.cfg.policy_event=cut;
   if(!commit23.empty())commit23[j].next(x,published[j],opt.bridge->sparse23,cut<0);
   else if(!published.empty())published[j].before_step(x,a.widths.size());
   x.advance(t);schedule(j);
  }
 }
 int select(int i,i64 s){
  ++decisions;
  // If this actor attains the global bound, no unread actor can win
  // the tie. Unread actors need no simulation before their next reader.
  Event bound{0,0};
  if constexpr(Local17<M>::shared)if(opt.route==KV){
   const auto r=a.path22(i);bound.first=-min(r.shared,(r.p-1)/P);
  }
  auto score=[&](Actor<M>& x)->Event{
   if(opt.prefix()&&x.m.now<s){++readers;x.reach(s,opt.route==KV);}
   switch(opt.route){
    case KV:return {-x.resident(i),x.unfinished(s)};
    case Work:return {x.backlog(s),0};
    case Queue:return {x.queued(),0};
    default:return {x.unfinished(s),0};
   }
  };
  int best=0;
  auto lo=score(*actors[0]);
  for(int j=1;j<count;++j){
   if(opt.prefix()&&lo==bound)break;
   ++comparisons;
   auto v=score(*actors[j]);
   if(v<lo){lo=v;best=j;}
  }
  if(routes.is_open())log_route(i,s,best,-lo.first,lo.second);
  return best;
 }
#include "kv_batch18.hpp"
#include "level18.hpp"
#include "demand18.hpp"
 // Negative filter only: a local cache cannot contain a run that has
 // never been assigned here. Retained bits survive eviction and are
 // never accepted as evidence of a hit.
 vector<int> kv_roots;
 vector<uint64_t> kv_seen;
 i64 kv_candidates=0,kv_fallbacks=0;
 void kv_index(){
  const int words=(count+63)/64;
  kv_roots.assign(a.widths.size(),-1);
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   auto row=arrival17(a,i);
   i64 s=opt.sample(row.ts);
   if(s!=last){++boundaries;last=s;}
   ++decisions;
   int best=-1,depth=0;
   int root=-1;
   i64 load=0;
   auto observe=[&](int j)->Actor<M>&{
    auto& x=*actors[j];
    if(x.m.now<s){++readers;x.reach(s,true);}
    return x;
   };
   if constexpr(Local17<M>::shared){
    const auto r=a.path22(i);
    // Run identities include their entire ancestry. A root can only be
    // another path's first run. Allocate its bitmap on first assignment.
    if(!r.runs.empty())root=r.runs.front().key;
    int limit=min(r.shared,(r.p-1)/P);
    if(limit&&kv_roots[root]>=0){
     size_t offset=size_t(kv_roots[root])*words;
     for(int w=0;w<words&&!(depth==limit&&!load);++w){
      for(uint64_t bits=kv_seen[offset+w];bits;bits&=bits-1){
       int j=64*w+std::countr_zero(bits);
       auto& x=observe(j);
       ++kv_candidates;
       int hit=x.resident(i);
       if(!hit)continue;
       auto n=x.unfinished(s);
       if(best>=0)++comparisons;
       if(hit>depth||(hit==depth&&n<load)){
        best=j;depth=hit;load=n;
       }
       if(depth==limit&&!load)break;
      }
     }
    }
   }
   // Every match is zero. Even a worker with no history of this
   // prefix can win. Scan ties in ID order up to the first idle one.
   if(best<0){
    ++kv_fallbacks;
    for(int j=0;j<count;++j){
     auto n=observe(j).unfinished(s);
     if(j)++comparisons;
     if(!j||n<load){best=j;load=n;}
     if(!load)break;
    }
   }
   if(routes.is_open())log_route(i,s,best,depth,load);
   actors[best]->attach(i,row);
   if(root>=0){
    // Register producers even when this request could not read a page.
    int& slot=kv_roots[root];
    if(slot<0){
     slot=int(kv_seen.size()/words);
     kv_seen.resize(kv_seen.size()+words);
    }
    kv_seen[size_t(slot)*words+best/64]|=uint64_t{1}<<(best%64);
   }
  }
 }
#include "live18.hpp"
#include "frontier18.hpp"
#include "bids18.hpp"
 vector<Shadow18> shadow;
 vector<Box18> boxes;
 int selected18=0;
 void cover(){
  const bool width=opt.method=="kv-width",guard=opt.method=="kv-guard";
  if constexpr(Local17<M>::shared)if(!width&&!guard){
   shadow.resize(count);
   for(auto& p:actors){
    auto& s=shadow[p->owner];
    s.last.resize(a.widths.size());p->pool.shadow=&s;
    extra18+=s.last.bytes();
   }
   extra18+=capacity_bytes(shadow);
  }
  kv_index();
 }
 void certify(){
  for(auto& p:actors){
   const auto& c=p->cfg;auto& m=p->m;auto& e=p->certificate;
   bool stable=!m.failed&&!m.evict&&opt.method!="kv-width";
   int cap=c.cap;
   if constexpr(Local17<M>::shared){
    if(stable&&opt.method=="kv-cover")
     cap=int(min<i64>(INT_MAX,i64(c.cap)+shadow[p->owner].bound));
    else if(stable&&!p->pool.dropped)cap=INT_MAX;
   }else if(stable)cap=INT_MAX;
   // A larger pool changes the Replay fee key on the first clipped
   // forward. This box already excludes all smaller capacities.
   if(p->clipped22)cap=c.cap;
   boxes.push_back({max(1,m.peak_live),c.batch,stable?e.q:c.budget,c.budget,
                    stable?e.k:c.chunk,c.chunk,c.cap,cap});
  }
  extra18+=capacity_bytes(boxes);
 }
 void automatic(){
  if(count<64){selected18=1;kv_index();return;}
  const int n=min(a.count(),1024);
  int samples=0,named=0,dominant=0,segments=0;
  i64 s=-1;
  unordered_map<int,int> roots;
  for(int i=0;i<n;++i){
   i64 cut=opt.sample(arrival17(a,i).ts);
   if(cut!=s){++samples;s=cut;}
   if constexpr(Local17<M>::shared){
    const auto r=a.path22(i);
    if(r.runs.empty())continue;
    ++named;segments+=r.runs.size();
    dominant=max(dominant,++roots[r.runs.front().key]);
   }
  }
  if(8*samples<=n&&dominant*2>=n&&i64(a.ids)*((count+63)/64)<=4194304){
   selected18=4;kv_demand(false,true);
  }else if(dominant*4>=n&&segments>named){
   selected18=2;kv_demand(false,false);
  }else if(4*named<3*n||opt.delay){
   selected18=3;kv_demand(true,false);
  }else{selected18=1;kv_index();}
 }
 #include "elastic20.hpp"
 void online20(){
  auto& b=*opt.bridge;
  if(b.published22)published.resize(count);
  if(b.dirty23){
   commit23.resize(count);
   for(int j=0;j<count;++j){
    actors[j]->tape.dense=false;
    commit23[j].init(*actors[j],published[j],a.widths.size());
   }
  }
  b.start(a.count(),count);
  if(b.event_path!="-")out.observer=&b;
  i64 last=-1;
  for(int i=0;i<a.count();++i){
   auto row=arrival17(a,i);
   auto s=opt.sample(row.ts);
   if(s!=last){progress(s);last=s;}
   for(int j=0;j<count;++j){
    auto& x=*actors[j];
    b.workers[j]={x.unfinished(s),published.empty()?x.resident(i):published[j].read(x,a,i,s)};
   }
   ++decisions;
   comparisons+=count-1;
   int j=b.choose(i,row.ts,s,row.p,opt.route);
   auto& x=*actors[j];
   bool start=x.ready()<0;
   x.attach(i,row);
   if(start)schedule(j);
  }
 }
 void run(){
  if(opt.bridge&&opt.method=="reference")online20();
  else if(opt.method=="elastic20")elastic20();
  else if(opt.method.starts_with("kv-live")){
   if constexpr(Local17<M>::shared)live_run();
   else throw invalid_argument("live replay requires a shared KVT1 path");
  }
  else if(opt.method=="append")append_all();
  else if(opt.priced())price_run();
  else if(opt.method=="kv-frontier-sample")gated<true>();
  else if(opt.method=="kv-frontier-deep"||opt.method=="kv-plane-deep")gated<false,true>();
  else if(opt.gated())gated<false>();
  else if(opt.cover())cover();
  else if(opt.method=="kv-auto")automatic();
  else if(opt.method=="kv-index")kv_index();
  else if(opt.method=="kv-batch")kv_batch();
  else if(opt.method=="kv-level")kv_level();
  else if(opt.method=="kv-deep"||opt.method=="kv-demand"||opt.method=="kv-resident")
   kv_demand(opt.method=="kv-demand",opt.method=="kv-resident");
  else if(opt.method=="solo")solo();
  else if(opt.method=="horizon")horizon();
  else if(opt.method=="index")indexed();
  else if(opt.route==RR){
   for(auto& ptr:actors){
    auto& x=*ptr;
    x.stride=count;
    if(x.owner<a.count()){
     x.assigned=1+(a.count()-1-x.owner)/count;
     x.set_id(x.owner);
     if(opt.ordered())schedule(x.owner);
    }
   }
  }else{
   i64 last=-1;
   for(int i=0;i<a.count();++i){
    auto row=arrival17(a,i);
    i64 s=opt.sample(row.ts);
    if(opt.online()&&s!=last){
     if(opt.prefix())++boundaries;else progress(s);
     last=s;
    }
    int j=opt.online()?select(i,s):opt.owners.at(i);
    if(j<0||j>=count)throw invalid_argument("instance outside configured pool");
    auto& x=*actors[j];
    bool start=opt.ordered()&&x.ready()<0;
    x.attach(i,row);
    if(start)schedule(j);
   }
  }
  if(!actors.empty()&&last_issue<0)progress(-1);
  if(opt.bridge)bridge_bytes+=opt.bridge->close();
  if(opt.cover())certify();
  if(out.done!=a.count())throw logic_error("incomplete replay");
  for(auto& x:actors)
   if(x->pool.freeN!=x->cfg.cap||x->m.done!=x->assigned)throw logic_error("live resource at drain");
 }
 size_t bridge_bytes=0;
 pair<i64,i64> report(int ordinal,const vector<Conf>& conf,Footprint mem,Clock::time_point start,Clock::time_point init,Clock::time_point end){
  if(out.file.is_open()){
   mem.output=out.file.tellp();out.file.close();
  }
  if(routes.is_open()){
   mem.output+=size_t(routes.tellp());routes.close();
  }
  if(opt.bridge){
   mem.output+=bridge_bytes;
   mem.work+=capacity_bytes(published)+capacity_bytes(commit23);
   for(const auto& v:commit23)mem.work+=capacity_bytes(v.changed);
   for(const auto& v:published)mem.work+=capacity_bytes(v.prior);
   mem.work+=capacity_bytes(opt.bridge->workers)+capacity_bytes(opt.bridge->events);
  }
  ostringstream summary;
  i64 ttft,e2e;
  if(out.exact){
   out.exact->write(summary);
   tie(ttft,e2e)=out.exact->p90;
   mem.ranks=out.exact->bytes();
   if(!out.exact->export_name.empty())mem.output+=out.exact->table.size()*sizeof(sf22::Sample);
  }else{
   ttft=out.ttft.prune();e2e=out.e2e.prune();
   mem.ranks=out.ttft.bytes()+out.e2e.bytes();
  }
  mem.input+=capacity_bytes(opt.owners)+capacity_bytes(conf);
  mem.calendar=agenda_peak*sizeof(Event)+capacity_bytes(wake)+capacity_bytes(tree)+capacity_bytes(armed);
  i64 trials=0,skips=0,slots=0,waiting=0,tape=0,processed=0,inspections=0;
  i64 rounds=0,cycles=0,visits=0,jumps=0,skipped=0,records=0,keys=0;
  i64 lost=0,hit=0,first_hit=0,redo=0,wheels=0,heaps=0;
  WideTime busy=0;
  ostringstream detail;
  mem.state+=capacity_bytes(lone)+capacity_bytes(finish_at);
  mem.state+=capacity_bytes(tails);
  size_t kv_index_bytes=capacity_bytes(kv_roots)+capacity_bytes(kv_seen);
  mem.request_index+=kv_index_bytes+kv_batch_bytes+extra18;
  for(auto& t:tails)mem.calendar+=t.receipts.peak_bytes;
  for(auto& t:tails){slots+=t.peak;mem.state+=capacity_bytes(t.active);}
  if(actors.empty())for(auto& t:lone){
   rounds+=t.steps;processed+=t.computed;busy+=t.busy;
   if(&t!=lone.data())detail<<',';
   detail<<"{\"done\":"<<t.done<<",\"finish_ns\":"<<t.now<<",\"busy_ns\":"<<t.busy
     <<",\"steps\":"<<t.steps<<",\"hits\":0,\"computed\":"<<t.computed<<",\"preempt\":0}";
  }
  for(auto& ptr:actors){
   auto& x=*ptr;auto& m=x.m;
   rounds+=m.steps;cycles+=x.cycles;visits+=m.visits;
   jumps+=m.jumps;skipped+=m.skipped;processed+=m.computed;
   hit+=m.hits;first_hit+=m.initial_hits;lost+=m.evict;redo+=m.redo_tokens;
   busy+=m.now-m.idle_ns;
   inspections+=x.pool.visited;keys+=x.probes;
   trials+=x.proposals;skips+=x.omitted;slots+=x.qs.size();
   waiting+=x.peak_backlog;tape+=x.tape.peak;
   wheels+=x.calendar.wheel_ops;heaps+=x.calendar.heap_ops;
   records+=x.calendar.moved;
   if(x.owner)detail<<',';
   detail<<"{\"done\":"<<m.done<<",\"finish_ns\":"<<m.now<<",\"busy_ns\":"<<m.now-m.idle_ns
     <<",\"steps\":"<<m.steps<<",\"hits\":"<<m.hits<<",\"computed\":"<<m.computed<<",\"preempt\":"<<m.evict<<"}";
   Footprint f;f.runtime(x);
   mem.state+=f.state;mem.request_index+=f.request_index+x.tape.peak;
   mem.cache+=f.cache;mem.calendar+=f.calendar;mem.work+=f.work;
  }
  string total;
  do{total+=char('0'+busy%10);busy/=10;}while(busy);
  reverse(total.begin(),total.end());
  auto sec=[](auto a,auto b){return chrono::duration<double>(b-a).count();};
  cout<<"{\"ordinal\":"<<ordinal<<",\"instances\":"<<count
   <<",\"done\":"<<out.done<<",\"delivered\":"<<out.delivered
   <<",\"p90_ttft_ns\":"<<ttft<<",\"p90_e2e_ns\":"<<e2e
   <<",\"finish_ns\":"<<out.finish<<",\"drain_ns\":"<<out.finish-(last_issue>=0?last_issue:arrival17(a,a.count()-1).ts)
   <<",\"busy_ns\":"<<total<<",\"computed\":"<<processed<<",\"preempt\":"<<lost
   <<",\"hit_tokens\":"<<hit<<",\"initial_hits\":"<<first_hit<<",\"redo_tokens\":"<<redo
   <<",\"steps\":"<<rounds<<",\"cycles\":"<<cycles<<",\"visits\":"<<visits
   <<",\"jumps\":"<<jumps<<",\"skipped\":"<<skipped<<",\"calendar_moved\":"<<records
   <<",\"heap_ops\":"<<heaps<<",\"wheel_ops\":"<<wheels
   <<",\"mixed_trials\":"<<trials<<",\"mixed_skips\":"<<skips
   <<",\"routing_events\":"<<decisions<<",\"routing_comparisons\":"<<comparisons
   <<",\"route_checks\":"<<keys<<",\"prefix_visits\":"<<inspections
   <<",\"kv_candidates\":"<<kv_candidates<<",\"kv_fallbacks\":"<<kv_fallbacks
   <<",\"kv_index_bytes\":"<<kv_index_bytes<<",\"kv_batch_bytes\":"<<kv_batch_bytes
   <<",\"kv_batches\":"<<kv_batches<<",\"kv_reused\":"<<kv_reused
   <<",\"score_edits\":"<<edits<<",\"global_pops\":"<<pops<<",\"boundaries\":"<<boundaries<<",\"actor_reads\":"<<readers
   <<",\"receipt_peaks\":"<<sealed_reports<<",\"prefill_blocks\":"<<tail_blocks
   <<",\"decoder_shifts\":"<<tail_shifts<<",\"shared_starts\":"<<tail_shared
   <<",\"wake_visits\":"<<wake_visits<<",\"wake_comparisons\":"<<wake_cmp
   <<",\"solo_done\":"<<certified<<",\"handoff\":"<<handoff
   <<",\"slots\":"<<slots<<",\"waiting_peaks\":"<<waiting<<",\"tape_bytes\":"<<tape;
  cout<<",\"directory_bytes\":"<<extra18<<",\"bit_changes\":"<<page18.changed
      <<",\"page_reads\":"<<page18.examined<<",\"history_words\":"<<words18
      <<",\"load_refresh\":"<<alarm18<<",\"history_writes\":"<<assign18
      <<",\"stopped_paths\":"<<deferred18<<",\"directory_update_ns\":"<<maintenance18;
  if(opt.priced()){
   cout<<",\"actors_used\":"<<bands.active<<",\"price\":"<<opt.price;
   if(opt.plane())cout<<",\"tight\":"<<interval<<",\"spare\":"<<extended;
  }else if(opt.gated()){
   cout<<",\"reuse_of\":-1,\"actors_used\":"<<bands.active<<",\"limit\":"<<opt.limit
       <<",\"tight\":["<<bands.tight.low<<','<<bands.tight.high<<"],\"spare\":["
       <<bands.spare.low<<','<<bands.spare.high<<"],\"proof_scans\":"<<proof_scans;
  }
  if(opt.cover()){
   i64 writes=0,reads=0,overlap=0;
   for(auto& s:shadow){writes+=s.updates;reads+=s.reads;overlap+=s.overlap;}
   cout<<",\"reuse_of\":-1,\"eviction_stamps\":"<<writes<<",\"shadow_reads\":"<<reads
       <<",\"shadow_overlap\":"<<overlap<<",\"bounds\":[";
   for(auto& b:boxes){
    if(&b!=boxes.data())cout<<',';
    cout<<'['<<b.b0<<','<<b.q0<<','<<b.k0<<','<<b.c1<<']';
   }
   cout<<']';
  }
  cout<<",\"selector18\":"<<selected18;
  cout<<",\"sparse18\":"<<sparse18;
 if(opt.method=="elastic20")cout<<",\"scale_end_ns\":"<<flow_end;
 if(last_issue>=0)cout<<",\"flow_end_ns\":"<<max(out.finish,flow_end)
    <<",\"live_probes\":"<<live_probes<<",\"copy_pages\":"<<copy_pages
    <<",\"copy_refused\":"<<copy_refused<<",\"tool_timeouts\":"<<timeouts;
  if(conf[0].fixed||conf[0].fees){
   i64 committed=processed-out.delivered+out.done;
   for(auto& x:actors)committed+=x->prefill_delta22;
   cout<<",\"committed_prefill_tokens\":"<<committed;
  }
  if(!commit23.empty()){
   i64 updates=0,groups=0;
   for(const auto& v:commit23){updates+=v.updates;groups+=v.inspected;}
   cout<<",\"commits23\":"<<updates<<",\"groups23\":"<<groups;
  }
  if(out.exact)cout<<",\"exact22\":"<<summary.str();
  if(conf[0].fees)conf[0].fees->report(cout);
  mem.report(cout,conf[0],sizeof(*this)+capacity_bytes(actors)+actors.size()*sizeof(Actor<M>));
  if(opt.graph23.enabled)cout<<",\"groups23\":"<<opt.graph23.groups<<",\"kept23\":"<<opt.graph23.kept
      <<",\"dropped23\":"<<opt.graph23.dropped<<",\"read23\":"<<opt.graph23.read_s
      <<",\"prune23\":"<<opt.graph23.prune_s;
  cout<<",\"init_s\":"<<sec(start,init)<<",\"run_s\":"<<sec(init,end)<<",\"metrics_s\":"<<sec(end,Clock::now())
      <<",\"actors\":["<<detail.str()<<"]}\n";
  return {ttft,e2e};
 }
};


#include "plane18.hpp"

template<class M>pair<i64,i64> execute(const Input& a,const Options& opt,const vector<Conf>& cfg,const string& path,int k,Footprint f,Catalog18& catalog){
 auto start=Clock::now();
 Fleet<M> cluster(a,opt,cfg,path);
 auto init=Clock::now();
 cluster.run();
 if(opt.cover()||opt.frontier()){catalog.add(k,cluster.boxes,cluster.bands);f.state+=catalog.bytes();}
 return cluster.report(k,cfg,f,start,init,Clock::now());
}
}

#ifdef SF_PICK22
#include "pick22.hpp"
#else
#ifdef SF_GRID22
#include "grid22.hpp"
#endif
int main(int argc,char** argv)try{
 if(argc==4&&string_view(argv[1])=="--inspect22"){
  if(!inspect22(argv[2],cout,argv[3]))cout<<"null\n";
  return 0;
 }
 if(argc>=7&&(argc-3)%4==0&&string_view(argv[1])=="--recount22"){
  sf22::recount(argv[2],(argc-3)/4,argv+3,cout);
  return 0;
 }
 bool table=(argc==17||argc==18)&&string_view(argv[11])=="--table22";
 bool inplace=(argc==16||argc==17)&&string_view(argv[11])=="--inplace22";
 bool buffer=table||inplace||((argc==16||argc==17)&&string_view(argv[11])=="--buffer22");
 bool bounded=(argc==16||argc==17)&&string_view(argv[11])=="--bounded22";
 bool compact=bounded||buffer||((argc==16||argc==17)&&string_view(argv[11])=="--measure22");
 bool measure=compact||((argc==16||argc==17)&&string_view(argv[11])=="--resident22");
 bool online=(argc==15||argc==16)&&string_view(argv[11])=="--online20";
 bool first=argc==14&&string_view(argv[11])=="--first20";
 if(!measure&&!online&&!first&&argc!=11&&(argc!=12||string_view(argv[11])=="--online20"||string_view(argv[11])=="--first20"||string_view(argv[11])=="--measure22"))
  throw invalid_argument("expected input apc admission clock route engine period delay owners output [routes | --online20 policy decisions id:instance|- [events]], with cells on stdin");
 ios::sync_with_stdio(false);cin.tie(nullptr);
 strong_width=32768;
 string path=argv[1],clock=argv[4],method=argv[6],output=argv[10];
 Conf c{};
 i64 ttft_limit=0,e2e_limit=0;
 if(first){
  auto threshold=[](string_view s){
   i64 value;
   auto [p,ec]=from_chars(s.data(),s.data()+s.size(),value);
   if(ec!=errc{}||p!=s.data()+s.size()||s.front()=='-')
    throw invalid_argument("expected nonnegative integer ns SLO");
   return value;
  };
  ttft_limit=threshold(argv[12]);e2e_limit=threshold(argv[13]);
  if(output!="-"||string_view(argv[9])!="-"||
     (method!="kv-frontier"&&method!="kv-branch"&&method!="kv-limit"&&method!="kv-frontier-sample"&&method!="kv-frontier-deep"))
   throw invalid_argument("--first20 requires a threshold grid and summary output");
 }
 if(online){
  for(int i:{2,3,5,7,8}){
   string_view arg=argv[i];
   if(arg.empty()||arg.find_first_not_of("0123456789")!=string_view::npos)
    throw invalid_argument("online20 requires decimal integer arguments");
  }
  if(stoi(argv[2])>1)throw invalid_argument("APC must be 0 or 1");
 }
 c.apc=stoi(argv[2]);c.reserve=stoi(argv[3]);
 c.source_bytes=filesystem::file_size(path);
 Options opt{Route(stoi(argv[5])),method,stoll(argv[7]),stoll(argv[8]),{},argc==12?argv[11]:"",argv[9]};
 if(measure&&argc==17+int(table))opt.routes=argv[16+int(table)];
 if(opt.period<0||opt.delay<0||opt.route<RR||opt.route>KV||c.reserve<0||c.reserve>3)
  throw invalid_argument("invalid routing or admission");
 unique_ptr<Online20> bridge;
 opt.graph23.enabled=method=="kv-live-fast23";
 if(opt.graph23.enabled&&(!online||string_view(argv[12])!="builtin"||c.reserve||string_view(argv[14])!="-"))
  throw invalid_argument("live23 needs built-in online graph placement without override, admission known");
 bool elastic=method=="elastic20";
 if(elastic){
  if(!online||opt.period||opt.delay||opt.scenario=="-"||string_view(argv[12])!="builtin")
   throw invalid_argument("elastic20 requires a lifecycle file, immediate feedback and --online20 builtin");
  c.auxiliary_bytes+=filesystem::file_size(opt.scenario);
 }
 if(online){
  bool graph=method=="kv-live-step"||opt.graph23.enabled;
  if((!graph&&!elastic&&method!="reference")||(opt.route!=RR&&opt.route!=Least&&opt.route!=KV)||
     (clock!="position"&&(graph||clock.starts_with("@")||(clock!="stages"&&!filesystem::is_regular_file(clock))))||
     (graph?(opt.scenario=="-"||!c.apc):(!elastic&&opt.scenario!="-")))
   throw invalid_argument("online20 needs external reference or position-clock kv-live-step with APC and a scenario");
  bridge=make_unique<Online20>();bridge->configure(argc,argv,opt.route);opt.bridge=bridge.get();
 }
 if(method=="index"&&(opt.route<Least||opt.route==KV))
  throw invalid_argument("index requires least, queue or work");
 if(opt.route==KV&&!c.apc)throw invalid_argument("KV routing requires APC");
 if(!online&&(method.starts_with("kv-")||!opt.routes.empty())&&opt.route!=KV)
  throw invalid_argument("kv-index, kv-batch and routes output require KV routing");
 unique_ptr<Profile> profile;
 unique_ptr<Fees18> fees;
 if(clock.starts_with("@")){
  auto sep=clock.find(':');
  if(sep==string::npos||method=="append"||method=="horizon"||method=="solo")
   throw invalid_argument("per-step fees require a general engine");
  string file=clock.substr(sep+1);
  c.auxiliary_bytes=filesystem::file_size(file);
  string mode=clock.substr(1,sep-1);
  bool replay=mode=="replay"||mode=="replay-native"||mode=="replay-offline";
  if(replay)mode=mode=="replay"?"memo":mode.substr(7);
  fees=make_unique<Fees18>(file,mode,replay);c.fees=fees.get();
 }else if(clock=="stages")c.fixed=true;
 else if(clock!="position"){
  c.auxiliary_bytes+=filesystem::file_size(clock);
  profile=make_unique<Profile>(clock);c.profile=profile.get();
 }
 if(method=="append"&&(!c.fixed||c.reserve>1||opt.route==Queue||opt.route==KV))
  throw invalid_argument("append requires stages, grant or known, and rr/map/least/work");
 if(method=="horizon"&&opt.route!=Least&&opt.route!=Work)
  throw invalid_argument("horizon requires least or work");
 if(method=="solo"&&(c.apc||profile||(opt.route!=Least&&opt.route!=Work)))
  throw invalid_argument("solo requires least or work, APC off and stages or position clock");
 c.envelope=opt.cover()&&method!="kv-width";
 c.mode=method=="adaptive"?121:120;
 c.jump=!elastic&&(!fees||clock.starts_with("@offline:")||clock.starts_with("@replay-offline:"))
        &&method!="kv-live-step"&&method!="kv-limit-step"&&method!="step"&&method!="reference";
 if(fees&&c.jump)fees->index_decode();
 c.suppress=c.gap=!elastic&&method!="kv-limit-step"&&method!="reference"&&method!="kv-live-step";
 c.mixed_jump=!fees&&method!="local";
 c.calendar=method=="wheel"||method=="calendar"?1:method=="adaptive"?-1:0;
 if(fees)c.calendar=0;
 c.wheel=method=="wheel";c.trim=true;
 c.gate=method=="adaptive";
 if(opt.graph23.enabled){c.ordered23=true;c.mixed_jump=false;}
 if(bridge&&bridge->dirty23){
  c.ordered23=true;c.jump=bridge->span23;c.mixed_jump=false;
  c.calendar=bridge->wheel23?1:0;c.wheel=bridge->wheel23;
 }
 Input a;
 if(opt.graph23.enabled)opt.graph23.load(a,path);
 else if((!compact||!supports22(method)||!compact22(a,path,c.apc))&&!flat16(a,path,c.apc,true))a=Input(path,c.apc,true);
 for(int w:a.widths)if(w>strong_width)throw invalid_argument("path too wide");
 int n=a.count(),need=0;i64 last=0;
 if(n<1||!a.size.empty())throw invalid_argument("cluster needs external requests");
 for(int i=0;i<n;++i){
  auto r=arrival17(a,i);
  if(r.ts<last||r.p<=0||r.d<=0||work17(r)>=524288)
   throw invalid_argument("invalid length or unsorted arrival");
  if(fees&&work17(r)>40960)throw invalid_argument("AISim Qwen3 context exceeds 40960");
  last=r.ts;need=max(need,pages(work17(r)));
 }
 if(method.starts_with("kv-live")){
  if(opt.delay||opt.period||profile||fees||c.fixed)throw invalid_argument("live needs immediate feedback and position clock");
  c.auxiliary_bytes+=filesystem::file_size(argv[9]);
 }
 if(opt.route==Map){
  ifstream routes(argv[9]);
  c.auxiliary_bytes+=filesystem::file_size(argv[9]);
  opt.owners.resize(n);
  for(int& v:opt.owners)if(!(routes>>v))throw invalid_argument("missing assignment");
  string extra;
  if(routes>>extra)throw invalid_argument("too many assignments");
 }
 Footprint f;f.inspect(a);
 int cells;
 if(!(cin>>cells)||cells<1||(cells>1&&(output!="-"||!opt.routes.empty())))throw invalid_argument("invalid grid or detail path");
 if(online&&cells!=1)throw invalid_argument("online20 requires a single cell");
 unique_ptr<sf22::Exact> exact;
 if(measure){
  if(cells!=1||opt.plane())throw invalid_argument("--measure22 requires a single cell");
  exact=make_unique<sf22::Exact>(n,argv+12,buffer,table?argv[16]:"",bounded,inplace);
  opt.exact=exact.get();
 }
 Catalog18 catalog;
 for(int k=0;k<cells;k++){
  int count;
  if(!(cin>>count)||count<1)throw invalid_argument("missing instances");
  vector<Conf> cfg(count,c);bool single=true;
  for(auto& x:cfg){
   if(!(cin>>x.batch>>x.budget>>x.cap>>x.chunk)||x.chunk<0||x.cap<need||
      x.batch<1||x.batch>MaxBatch||x.budget<x.batch||x.budget>65536||
      (x.profile&&(x.batch>64||x.budget>4096)))
    throw invalid_argument("invalid instance or sequence larger than pool");
   if(!x.chunk)x.chunk=INT_MAX;
   if(method=="append"&&(a.ids||x.chunk<x.budget||i64(min(n,x.batch))*need>x.cap))
    throw invalid_argument("append needs private pages, chunk >= budget and capacity for batch worst-case sequences");
   single&=x.chunk>=x.budget||x.chunk<=P;
  }
  if(opt.plane()){
   if(count!=1||cells!=1||output!="-"||!opt.routes.empty())
    throw invalid_argument("kv-plane needs a single template and summary output");
   if(opt.priced()){
    if(a.ids)prices18<FrontPool>(a,opt,cfg,f);
    else if(single)prices18<Private15>(a,opt,cfg,f);
    else prices18<Anon15>(a,opt,cfg,f);
   }else if(a.ids)plane18<FrontPool>(a,opt,cfg,f);
   else if(single)plane18<Private15>(a,opt,cfg,f);
   else plane18<Anon15>(a,opt,cfg,f);
   continue;
  }
  if(opt.priced()&&(!(cin>>opt.price.p>>opt.price.q)||opt.price.p<0||opt.price.q<1))
   throw invalid_argument("invalid page value");
  if(opt.gated()&&(!(cin>>opt.limit)||opt.limit<0))throw invalid_argument("missing affinity limit");
  if((opt.cover()||opt.frontier())&&catalog.served(k,cfg,opt.limit)){cout.flush();continue;}
  // Every catalog hit refers to an earlier result. If it had met both
  // thresholds this search would already have returned at that result.
  pair<i64,i64> latency;
  if(a.ids)latency=execute<FrontPool>(a,opt,cfg,output,k,f,catalog);
  else if(!c.apc||single)latency=execute<Private15>(a,opt,cfg,output,k,f,catalog);
  else latency=execute<Anon15>(a,opt,cfg,output,k,f,catalog);
  cout.flush();
  if(first&&latency.first<=ttft_limit&&latency.second<=e2e_limit){
   cerr<<"{\"first_feasible\":"<<k<<",\"searched\":"<<k+1<<"}\n";
   return 0;
  }
 }
 if(first)cerr<<"{\"first_feasible\":null,\"searched\":"<<cells<<"}\n";
}catch(const exception& e){
 cerr<<"cluster: "<<e.what()<<"\n";return 2;
}

#endif
