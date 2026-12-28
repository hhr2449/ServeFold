#include "pd_transfer17.hpp"
#include "fees18.hpp"
#include "sampling.hpp"
#include "input16.hpp"
#include "results16.hpp"
#include <ctime>

namespace pd17 {

struct NodeConfig {
 int cap,width;
 i64 launch,token;
 void read(istream& in){
  if(!(in>>cap>>width>>launch>>token)||cap<1||cap>1000000000||width<1||width>MaxBatch||
     min(launch,token)<0||max(launch,token)>1000000000)
   throw invalid_argument("invalid PD worker");
 }
};

struct Source:NodeConfig {
 int budget,chunk;
 deque<int> wait;
 vector<Job*> active;
 int used=0,peak=0,outstanding=0,sending=0;
 int gap=0;
 WideTime wake=0;
 i64 end=-1,rounds=0,computed=0,busy=0,assigned=0,backlog=0;
};

struct Decoder:NodeConfig {
 deque<Job*> blocked,ready;
 Prefixes kv;
 int outstanding=0;
 bool retry=false;
 i64 end=-1,round=0,first_cost=0,start=0,busy=0;
 int span=0;
 Fees18::Slice fees{};
 i64 assigned=0,joined=0,peak_wait=0,peak_ready=0,computed=0;
 i64 visits=0,segments=0,cuts=0,pushes=0,comparisons=0,probes=0;
 struct Member {Job* j; i64 due; int serial;};
 vector<Member> active;
 // due is absolute, in this decoder's local round coordinates.
 struct Later {
  i64& comparisons;
  bool operator()(const Member& a,const Member& b)const{
   ++comparisons;
   return a.due!=b.due?a.due>b.due:a.serial>b.serial;
  }
 };
 i64 cost(int k)const{
  if(fees.start)return fees.cost(k);
  return k*first_cost+i64(active.size())*k*(k-1)/2;
 }
 // Split a forecast only if the newly arrived message can join.
 // The batch executing at t retains its membership through that round.
 void receive(Job* j,i64 t){
  // Measured rounds need not get slower with context length.
  if(end>t&&span>1&&ready.empty()&&int(active.size())<width&&(fees.start||t<=end-first_cost)){
   int lo=1,hi=span;
   while(lo<hi){
    int m=(lo+hi)/2;
    if(cost(m)>=t-start)hi=m;
    else lo=m+1;
   }
   if(lo<span){++cuts;span=lo;end=start+cost(span);}
  }
  ready.push_back(j);
  peak_ready=max(peak_ready,i64(ready.size()));
 }
};

enum Mode {Page,Step,Span,Heap};
enum Route {Least,RR,Cache,Fixed};

} // namespace pd17
#include "pd20.hpp"
namespace pd17 {

struct System {
 unique_ptr<Host20> host;
 Input in;
 Mode mode;
 Route route;
 bool reuse;
 Link link{};
 Sharing fair;
 vector<Source> src;
 vector<Decoder> dst;
 vector<pair<int,int>> mapping;
 deque<Job> slots;
 vector<Job*> vacant;
 vector<Run> empty;
 Rank16 ttft,e2e;
 i64 now=0,done=0,delivered=0,hits=0,delayed=0,loops=0,source_wakes=0;
 i64 d_routes=0;
 ofstream rows,events;
 unique_ptr<Fees18> fees;

 void configure(const string& path,const string& engine,const string& transfer){
  if(engine=="page")mode=Page;
  else if(engine=="step")mode=Step;
  else if(engine=="span")mode=Span;
  else if(engine=="heap")mode=Heap;
  else throw invalid_argument("expected page, step, span or heap");
  ifstream f(path);
  int np,nd;
  string name;
  if(!(f>>np>>nd>>link.setup>>link.delta>>link.atomic>>reuse>>name)||
     min(np,nd)<1||max(np,nd)>1024||link.setup<0||link.setup>1000000000||
     link.delta<1||link.delta>1000000000)
   throw invalid_argument("invalid PD config");
  if(name=="least")route=Least;
  else if(name=="rr")route=RR;
  else if(name=="cache"&&reuse)route=Cache;
  else if(name=="fixed")route=Fixed;
  else throw invalid_argument("invalid routing or cache routing without reuse");
  src.resize(np);dst.resize(nd);
  for(auto& s:src){
   s.read(f);
   if(!(f>>s.budget>>s.chunk)||s.budget<s.width||s.budget>65536||s.chunk<1||s.chunk>65536)
    throw invalid_argument("invalid prefill budget or chunk");
  }
  for(auto& d:dst)d.read(f);
  int channels=1;
  f>>ws;
  if(!f.eof()&&!(f>>channels))throw invalid_argument("invalid PD channels");
  if(!transfer.empty()&&(channels==1||mode==Page))
   throw invalid_argument("transfer override requires channels > 1 and step, span or heap");
  fair.init(channels,link.delta,transfer.empty()?(mode==Page?"page":"phase"):transfer);
  if(f>>name)throw invalid_argument("extra PD configuration fields");
 }
 void routes(const string& filename){
  if(route!=Fixed)return;
  ifstream f(filename);
  mapping.assign(in.count(),{-1,-1});
  for(int i=0;i<in.count();++i){
   int id,p,d;
   if(!(f>>id>>p>>d)||id<0||id>=in.count()||mapping[id].first>=0||
      p<0||p>=int(src.size())||
      (get(id).d==1?d!=-1:d<0||d>=int(dst.size())))
    throw invalid_argument("invalid fixed PD route at entry "+to_string(i));
   mapping[id]={p,d};
  }
  string extra;
  if(f>>extra)throw invalid_argument("extra fixed PD routes");
 }
 Arrival16 get(int id)const{
  if(in.flat_count)return in.resident[id];
  auto& r=in.rows[id];
  return {r.ts,r.p,r.d};
 }
 const vector<Run>& path(int id)const{
  return reuse&&!in.flat_count?in.rows[id].runs:empty;
 }
 void load(const string& filename){
  if(filename.ends_with(".kvt")){
   ifstream f(filename,ios::binary);
   int h[2];
   if(!f.read(reinterpret_cast<char*>(h),sizeof h)||h[0]!=page_magic||(h[1]!=0&&h[1]!=1))
    throw invalid_argument("required 16-token KVT1");
   if(!flat16(in,filename,h[1],true)){
    in.unpack(filename,h[1],true);
    if(!in.size.empty())throw invalid_argument("PD needs external arrivals");
   }
  }else in=Input(filename,reuse,true);
  if(!in.count()||!in.size.empty())throw invalid_argument("PD needs external arrivals");
  i64 prev=-1;
  for(int i=0;i<in.count();++i){
   auto [ts,p,o]=get(i);
   if(ts<0||ts<prev||p<1||o<1||p>524288||o>524288-p)
    throw invalid_argument("invalid PD arrival or length at "+to_string(i));
   if(fees&&p+o-1>40960)throw invalid_argument("Qwen3-32B-FP8 context exceeds 40960");
   prev=ts;
   if(reuse&&!in.flat_count){
    auto& v=in.rows[i].runs;
    while(!v.empty()&&v.back().end>p/P)v.pop_back();
   }
  }
 }
 void output(const string& request_file,const string& event_file){
  if(request_file!="-"){
   rows.exceptions(ios::badbit|ios::failbit);
   rows.open(request_file);
   rows<<"id,p,d,send,admit,first,reserve,start,ready,decode,finish,hit_pages,transfer_pages";
   if(host)rows<<",host_pages,pd_pages";
   rows<<'\n';
  }
  if(event_file!="-"){
   events.exceptions(ios::badbit|ios::failbit);events.open(event_file);
  }
 }
 template<class... A>void log(char kind,A... args){
  if(events.is_open()){
   events<<now<<' '<<kind;
   ((events<<' '<<args),...);
   events<<'\n';
  }
 }
 void finish(Job& j){
  log('F',j.id);
  ttft.add(j.first-j.a.ts);e2e.add(now-j.a.ts);
  ++done;
  delivered+=j.a.d;
  if(rows.is_open())
   rows<<j.id<<','<<j.p<<','<<j.d<<','<<j.a.ts<<','<<j.admit<<','<<j.first<<','<<j.reserve
       <<','<<j.start<<','<<j.ready<<','<<j.decode<<','<<now<<','<<j.hit<<','
       <<(j.d<0?0:j.prompt()-j.hit);
  if(host)host->finish(*this,j);
  if(rows.is_open())rows<<'\n';
  vacant.push_back(&j);
 }
 // Only workers that can hold this request alone are eligible.
 template<class Pool>int choose(Pool& pool,int id,int need,i64 seq){
  if(route==Fixed){
   int i=is_same_v<Pool,vector<Decoder>>?mapping[id].second:mapping[id].first;
   if(pool[i].cap<need)throw invalid_argument("fixed worker too small for request "+to_string(id));
   return i;
  }
  int n=int(pool.size()),best=-1,match=-1;
  for(int k=0;k<n;++k){
   int i=route==RR?int((seq+k)%n):k;
   auto& s=pool[i];
   if(s.cap<need)continue;
   if(route==RR)return i;
   int h=0;
   if constexpr(is_same_v<Pool,vector<Decoder>>)
    if(route==Cache)h=s.kv.lookup(path(id)).pages;
   if(h>match||(h==match&&s.outstanding<pool[best].outstanding)){
    best=i;match=h;
   }
  }
  if(best<0)throw invalid_argument("no worker fits request "+to_string(id));
  return best;
 }
 void arrival(int id){
  int i=choose(src,id,pages(get(id).p),id);
  auto& s=src[i];
  ++s.assigned;++s.outstanding;
  s.wait.push_back(id);
  s.backlog=max(s.backlog,i64(s.wait.size()));
  log('A',id,i);
  if(host)host->emit(*this,"arrival",id,"P"+to_string(i),get(id).p,"tokens");
 }
 void launch(int i){
  auto& s=src[i];
  int q=s.budget;
  i64 cost=s.launch;
  auto grant=[&](Job& j){
   int k=min({q,s.chunk,j.a.p-j.pos});
   if(fees)fees->grant(j.pos,k,false);
   else cost+=k*(s.token+j.pos)+i64(k)*(k+1)/2;
   s.computed+=k;
   q-=k;j.pos+=k;
   log('G',j.id,k,j.pos);
   if(host)host->emit(*this,"grant",j.id,"P"+to_string(i),k,"tokens");
  };
  for(auto j:s.active){
   if(!q)break;
   grant(*j);
  }
  int credit=0;
  if(s.sending&&!link.atomic&&!s.wait.empty()){
   int gap=pages(get(s.wait.front()).p)+s.used-s.cap;
   credit=fair.credit(i,s,gap);
   if(credit<0)return;
  }
  while(!s.wait.empty()&&q&&int(s.active.size())<s.width){
   int id=s.wait.front();
   auto a=get(id);
   int need=pages(a.p);
   if(need>s.cap-s.used+credit){
    if(host)host->emit(*this,"p_wait",id,"P"+to_string(i),need-(s.cap-s.used),"pages");
    break;
   }
   s.used+=need;
   s.peak=max(s.peak,s.used-credit);
   s.wait.pop_front();
   Job* j;
   if(vacant.empty())j=&slots.emplace_back();
   else {j=vacant.back();vacant.pop_back();}
   *j=Job{a,id,i,-1,0,0,now};
   s.active.push_back(j);
   grant(*j);
  }
  if(q<s.budget){
   if(fees)cost=fees->finish();
   s.end=time_after(now,cost);
   ++s.rounds;s.busy+=cost;
   log('P',i,s.end);
  }
 }
 void retire(Source& s){
  s.end=-1;
  size_t keep=0;
  for(auto* j:s.active){
   if(j->pos<j->a.p){s.active[keep++]=j;continue;}
   j->first=now;
   if(host)host->emit(*this,"first",j->id,"P"+to_string(j->p),1,"tokens");
   if(j->a.d==1){
    log('T',j->id,-1);
    s.used-=j->prompt();--s.outstanding;
    finish(*j);
    continue;
   }
   j->d=choose(dst,j->id,j->full(),d_routes++);
   auto& d=dst[j->d];
   ++d.assigned;++d.outstanding;
   if(d.blocked.empty())d.retry=true;
   d.blocked.push_back(j);
   d.peak_wait=max(d.peak_wait,i64(d.blocked.size()));
   log('T',j->id,j->d);
  }
  s.active.resize(keep);
 }
 void reserve(Decoder& d){
  if(host)return host->reserve(*this);
  d.retry=false;
  while(!d.blocked.empty()){
   auto& j=*d.blocked.front();
   auto& v=path(j.id);
   ++d.probes;
   auto m=d.kv.lookup(v);
   if(j.full()-m.shared>d.cap-d.kv.pinned)break;
   d.blocked.pop_front();
   d.kv.reserve(v,in.widths,m,j.full(),d.cap);
   j.reserve=now;j.hit=m.pages;
   hits+=m.pages;
   delayed+=now>j.first;
   auto& s=src[j.p];
   s.used-=m.pages;
   if(j.prompt()==m.pages){
    j.start=j.ready=now;
    --s.outstanding;
   }else if(fair.channels==1)link.submit(j,now);
   else fair.submit(link,j);
   log('R',j.id,m.pages,j.start,j.ready);
   if(j.ready==now)commit(j);
  }
 }
 void commit(Job& j){
  auto& d=dst[j.d];
  d.kv.commit(path(j.id),in.widths,j.hit);
  log('C',j.id);
  d.receive(&j,now);
  // A new key may make a previously blocked head admissible.
  if(!d.blocked.empty()&&reuse&&j.ready>j.reserve)d.retry=true;
 }
 void dispatch(Decoder& d){
  while(!d.ready.empty()&&int(d.active.size())<d.width){
   auto j=d.ready.front();
   d.ready.pop_front();
   j->decode=now;
   log('D',j->id);
   if(host)host->emit(*this,"decode",j->id,"D0",j->a.d-1,"tokens");
   d.active.push_back({j,d.round+j->a.d-1,int(d.joined++)});
   if(mode==Heap){
    ++d.pushes;
    push_heap(d.active.begin(),d.active.end(),Decoder::Later{d.comparisons});
    d.first_cost+=d.token+j->a.p+1;
   }
  }
  if(d.active.empty())return;
  if(mode==Heap){
   d.span=int(d.active.front().due-d.round);
   d.first_cost+=d.launch;
  }else{
   d.first_cost=d.launch;
   d.span=mode==Span?INT_MAX:1;
   d.visits+=d.active.size();
   i64 past=0;
   for(auto& a:d.active){
    int old=int(a.j->a.p+a.j->a.d-1-(a.due-d.round));
    if(!fees)d.first_cost+=d.token+old+1;
    else if(mode==Span)past+=old;
    else fees->grant(old,1,true);
    d.span=min(d.span,int(a.due-d.round));
   }
   if(fees&&mode==Span){
    d.fees=fees->slice(d.active.size(),past);
    d.span=min(d.span,d.fees.size());
    d.first_cost=d.fees.cost(1);
   }else if(fees)d.first_cost=fees->finish();
  }
  ++d.segments;
  d.start=now;
  d.end=time_after(now,d.cost(d.span));
 }
 void retire(Decoder& d){
  d.end=-1;
  if(d.fees.start)fees->commit_span(d.span);
  d.round+=d.span;
  d.computed+=i64(d.active.size())*d.span;
  d.busy+=now-d.start;
  auto release=[&](Job& j){
   int before=d.kv.pinned;
   d.kv.release(path(j.id),in.widths,j.full());
   if(host)host->emit(*this,"release",j.id,"D0",before-d.kv.pinned,"pages");
   --d.outstanding;
   if(!d.blocked.empty())d.retry=true;
   finish(j);
  };
  if(mode==Heap){
   d.first_cost+=i64(d.active.size())*d.span-d.launch;
   while(!d.active.empty()&&d.active.front().due==d.round){
    pop_heap(d.active.begin(),d.active.end(),Decoder::Later{d.comparisons});
    auto& j=*d.active.back().j;
    d.active.pop_back();
    d.first_cost-=d.token+j.a.p+j.a.d;
    release(j);
   }
  }else{
   size_t keep=0;
   d.visits+=d.active.size();
   for(auto& a:d.active){
    if(a.due==d.round)release(*a.j);
    else d.active[keep++]=a;
   }
   d.active.resize(keep);
  }
 }

 void run(){
  ttft.start(in.count(),false);e2e.start(in.count(),false);
  int cursor=0;
  while(done<in.count()||(host&&host->flight())){
   i64 t=cursor<in.count()?get(cursor).ts:-1;
   auto offer=[&](i64 x){if(x>=0&&(t<0||x<t))t=x;};
   for(auto& s:src)offer(s.end);
   for(auto& d:dst)offer(d.end);
   if(host&&host->flight())offer(host->next());
   else if(!fair.lanes.empty())offer(fair.next(*this,t));
   else if(!link.queue.empty()){
    auto& s=src[link.queue.front()->p];
    int gap=0;
    if(s.end<0&&!s.wait.empty())
     gap=pages(get(s.wait.front()).p)-(s.cap-s.used);
    i64 wake=link.next(mode==Page,gap);
    if(wake<link.queue.front()->ready&&(t<0||wake<t))++source_wakes;
    offer(wake);
   }
   if(t<now)throw logic_error("PD stalled");
   i64 dt=t-now;
   now=t;++loops;
   for(auto& d:dst)if(d.end==now)retire(d);
   size_t sending=fair.lanes.size();
   if(host)host->advance(*this);
   else if(sending)fair.advance(*this,dt);
   else if(!link.queue.empty())
    if(auto* j=link.advance(t,src))commit(*j);
   for(auto& s:src)if(s.end==now)retire(s);
   for(auto& d:dst)if(d.retry)reserve(d);
   if(fair.channels>1){
    fair.start(*this);
    fair.changes+=sending!=fair.lanes.size();
   }
   while(cursor<in.count()&&get(cursor).ts==now)arrival(cursor++);
   for(int i=0;i<int(src.size());++i)if(src[i].end<0)launch(i);
   for(auto& d:dst)if(d.end<0)dispatch(d);
   if(host)host->audit(*this);
  }
  for(auto& s:src)assert(!s.outstanding&&!s.used);
  for(auto& d:dst)assert(!d.outstanding&&!d.kv.pinned);
  assert(link.queue.empty()&&fair.lanes.empty()&&vacant.size()==slots.size());
  if(host)host->close(*this);
  if(rows.is_open())rows.close();
  if(events.is_open())events.close();
 }
 void report(double cpu,double wall){
  size_t static_bytes=in.resident.capacity()*sizeof(Arrival16)+in.widths.capacity()*sizeof(int)
                      +in.rows.capacity()*sizeof(Row)+in.arrivals.capacity()*sizeof(int);
  for(auto& a:in.rows)static_bytes+=a.runs.capacity()*sizeof(Run);
  auto lo=get(0).ts,hi=get(in.count()-1).ts;
  i64 last=host?host->last_inference:now;
  cout<<setprecision(10)<<"{\"cpu_s\":"<<cpu<<",\"wall_s\":"<<wall
      <<",\"done\":"<<done<<",\"delivered\":"<<delivered
      <<",\"first_send_ns\":"<<lo<<",\"last_send_ns\":"<<hi
      <<",\"last_finish_ns\":"<<last<<",\"finish_ns\":"<<last-lo<<",\"drain_ns\":"<<last-hi
      <<",\"p90_ttft_ns\":"<<ttft.prune()<<",\"p90_e2e_ns\":"<<e2e.prune()
      <<",\"reuse_pages\":"<<hits<<",\"delayed_reservations\":"<<delayed
      <<",\"loops\":"<<loops<<",\"source_wakes\":"<<source_wakes
      <<",\"slots\":"<<slots.size()<<",\"job_payload_bytes\":"<<slots.size()*sizeof(Job)
      <<",\"route_bytes\":"<<mapping.capacity()*sizeof(mapping[0])
      <<",\"input_payload_bytes\":"<<static_bytes<<",\"rank_bytes\":"<<ttft.bytes()+e2e.bytes()
      <<",\"link\":{\"commands\":"<<link.count<<",\"pages\":"<<link.copied
      <<",\"peak_commands\":"<<link.peak<<",\"busy_ns\":"<<link.busy
      <<",\"visits\":"<<link.visits<<",\"release_updates\":"<<link.updates
      <<",\"channels\":"<<fair.channels<<",\"rate_changes\":"<<fair.changes
      <<",\"queries\":"<<fair.queries<<",\"multi_queries\":"<<fair.groups
      <<",\"divisions\":"<<fair.divisions<<",\"bisections\":"<<fair.trials
      <<",\"progress_reads\":"<<fair.reads<<",\"suppressed\":"<<fair.suppressed<<"},\"prefill\":[";
  for(auto& s:src){
   if(&s!=&src.front())cout<<',';
   cout<<"{\"assigned\":"<<s.assigned<<",\"rounds\":"<<s.rounds<<",\"tokens\":"<<s.computed
       <<",\"busy_ns\":"<<s.busy<<",\"peak_pages\":"<<s.peak<<",\"peak_wait\":"<<s.backlog<<'}';
  }
  cout<<"],\"decode\":[";
  for(auto& d:dst){
   if(&d!=&dst.front())cout<<',';
   cout<<"{\"assigned\":"<<d.assigned<<",\"rounds\":"<<d.round<<",\"tokens\":"<<d.computed
       <<",\"busy_ns\":"<<d.busy<<",\"peak_pages\":"<<d.kv.peak
       <<",\"peak_wait\":"<<d.peak_wait<<",\"peak_ready\":"<<d.peak_ready
       <<",\"peak_keys\":"<<d.kv.peak_keys<<",\"evicted_pages\":"<<d.kv.evicted
       <<",\"duplicate_pages\":"<<d.kv.duplicate<<",\"probes\":"<<d.probes
       <<",\"member_visits\":"<<d.visits<<",\"segments\":"<<d.segments<<",\"cuts\":"<<d.cuts
       <<",\"heap_pushes\":"<<d.pushes<<",\"heap_comparisons\":"<<d.comparisons<<'}';
  }
  cout<<"]";
  if(host)host->report(cout,now);
  if(fees){
   cout<<",\"gpus\":"<<fees->tp*(src.size()+dst.size());
   fees->report(cout);
  }
  cout<<"}\n";
 }
};

int execute(int argc,char** argv){
 if(argc<6||argc>8)
  throw invalid_argument("servefold-pd INPUT CONFIG ENGINE REQUESTS|- EVENTS|- [page|bisect|bound|phase] [@mode:file] or @host:HOST_CONFIG");
 System sys;
 string transfer=argc>=7?argv[6]:"";
 bool offload=transfer.starts_with("@host:");
 sys.configure(argv[2],argv[3],offload?"":transfer);
 if(offload){
  if(argc!=7||sys.mode!=Step||!sys.reuse||sys.dst.size()!=1||!sys.link.atomic||sys.fair.channels!=1)
   throw invalid_argument("host PD needs step, reuse=1, one D, command release, one channel and position costs");
  sys.host=make_unique<Host20>();
  sys.host->configure(transfer.substr(6));
  if(!sys.host->cap)sys.host.reset();
 }
 if(argc==8){
  string spec=argv[7];auto split=spec.find(':');
  if(!spec.starts_with('@')||split==string::npos||sys.mode==Heap)
   throw invalid_argument("expected @mode:file with page, step or offline span");
  sys.fees=make_unique<Fees18>(spec.substr(split+1),spec.substr(1,split-1));
  if(sys.mode==Span)sys.fees->index_decode();
 }
 sys.load(argv[1]);
 sys.routes(string(argv[2])+".routes");
 sys.output(argv[4],argv[5]);
 auto start=Clock::now();
 auto cpu=clock();
 sys.run();
 double elapsed=double(clock()-cpu)/CLOCKS_PER_SEC;
 double wall=chrono::duration<double>(Clock::now()-start).count();
 sys.report(elapsed,wall);
 return 0;
}
} // namespace pd17
int main(int argc,char** argv){
 try{return pd17::execute(argc,argv);}
 catch(const exception& e){cerr<<e.what()<<'\n';return 2;}
}
