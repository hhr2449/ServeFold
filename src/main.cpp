#include "kernel.hpp"
#include "ledger.hpp"
#include "sampling.hpp"
#include "length_only.hpp"
#include "range.hpp"
#include "segments.hpp"
#include "memory.hpp"
#include "plan.hpp"
#ifdef STRONG
#include "../baselines/strong.hpp"
#include "layout.hpp"
#include "fuse.hpp"
#include "index5.hpp"
#include "../baselines/front.hpp"
#include "hot.hpp"
#include "chunk.hpp"
#include "adaptive.hpp"
#include "epoch.hpp"
#include "../baselines/physical.hpp"
#include "private15.hpp"
#include "threshold16.hpp"
#include "window16.hpp"
#include "prepare16.hpp"
#include "tiles.hpp"
#endif
#ifdef RESIDENT
#include "resident.hpp"
#endif
#ifdef ARRAY
#include "../baselines/array.hpp"
#endif
#include <filesystem>
#include <random>
#include <ctime>
#include <optional>

using Stamp=Clock::time_point;
double secs(Stamp t){return chrono::duration<double>(Clock::now()-t).count();}
vector<int> ints(const char* arg){
 istringstream in(arg);vector<int> result;
 for(string s;getline(in,s,',');)result.push_back(stoi(s));
 if(result.empty())throw invalid_argument("empty mode or capacity list");
 return result;
}
struct Summary {
 i64 delivered=0,cancel=0,p90=-1,late=-1;
 i64 first_send=INT64_MAX,last_send=0,last_finish=0;
 i64 queue=-1,tpot_sum=0,tpot_count=0;
 size_t rank_bytes=0;
 template<class T> void collect(const Input& a,const vector<T>& qs,bool details){
  vector<i64> waiting;
  vector<pair<i64,i64>> tpot;
  vector<i64> ttft,e2e;
  for(auto &r:qs){
   if(r.ts>=0){first_send=min(first_send,r.ts);last_send=max(last_send,r.ts);}
   if(r.end>=0){
    last_finish=max(last_finish,r.end);
    int d=a.rows[r.id].d;
    delivered+=d;
    if(details){
     waiting.push_back(r.admit-r.ts);
     if(d>1)tpot.emplace_back(r.end-r.first,d-1);
    }
    ttft.push_back(r.first-r.ts);e2e.push_back(r.end-r.ts);
   }else if(r.ts>=0)cancel++;
  }
  rank_bytes=capacity_bytes(ttft)+capacity_bytes(e2e)+capacity_bytes(waiting)+capacity_bytes(tpot);
  if(ttft.empty()){last_finish=-1;return;}
  auto p=[](auto& v){
   auto it=v.begin()+(v.size()*9-1)/10;
   nth_element(v.begin(),it,v.end());return *it;
  };
  p90=p(ttft);late=p(e2e);
  if(details)queue=p(waiting);
  if(!tpot.empty()){
   auto it=tpot.begin()+(tpot.size()*9-1)/10;
   nth_element(tpot.begin(),it,tpot.end(),[](auto a,auto b){
    return __int128(a.first)*b.second<__int128(b.first)*a.second;
   });
   tpot_sum=it->first;tpot_count=it->second;
  }
 }
};
template<class T>void save(const string& file,const vector<T>& qs,i64 stop,const vector<i64>* canceled,Footprint& bytes){
 ofstream out(file,ios::binary);out.exceptions(ios::failbit|ios::badbit);
 out<<"id,send,admit,first,finish,hit,preempt,computed";
 if(canceled||stop<INT64_MAX)out<<",generated,cancel_ns";
 out<<"\n";
 string b;b.reserve(1<<18);
 for(auto &r:qs){
  auto field=[&](i64 n,char sep=','){
   char raw[32];auto p=to_chars(raw,raw+sizeof raw,n).ptr;b.append(raw,p);b+=sep;
  };
  field(r.id);field(r.ts);field(r.admit);field(r.first);field(r.end);field(r.hits);
  field(r.preempt);
  if(canceled){field(r.computed);field(r.out);field((*canceled)[r.id],'\n');}
  else if(stop<INT64_MAX){field(r.computed);field(r.out);field(r.ts>=0&&r.end<0?stop:-1,'\n');}
  else field(r.computed,'\n');
  if(b.size()>=(1<<17)){out<<b;b.clear();}
 }
 out<<b;bytes.output=out.tellp();out.close();
 bytes.output_buffer=b.capacity();
}

template<class E,class... Args> void one(const Input&a,Conf c,const string& path,double model,Args&&... args){
 MARK(init);
 auto init=Clock::now();
 optional<E> state;
 state.emplace(a,c,forward<Args>(args)...);
 unique_ptr<RankReplay16> replay;
 if constexpr(requires{E::windowed;}){
  if(c.rank_replay){
   replay=make_unique<RankReplay16>();
   replay->start(a.count());
  }
  state->result.start(a.count(),c,path,replay.get());
 }
 auto start=Clock::now();
#ifdef _WIN32
 ULONG64 begin_cycles,end_cycles;
 QueryThreadCycleTime(GetCurrentThread(),&begin_cycles);
#else
 auto cpu=std::clock();
#endif
 state->run();
 if constexpr(requires{E::windowed;})if(replay){
  while(replay->refine()){
   replay->blocks+=state->flat.blocks;replay->input_s+=state->flat.seconds;
   state.emplace(a,c);
   state->result.start(a.count(),c,path,replay.get());
   state->run();
  }
  state->flat.blocks+=replay->blocks;state->flat.seconds+=replay->input_s;
 }
 auto& engine=*state;
#ifdef _WIN32
 QueryThreadCycleTime(GetCurrentThread(),&end_cycles);
#else
 double thread_s=double(std::clock()-cpu)/CLOCKS_PER_SEC;
#endif
 MARK(rank);
 auto mid=Clock::now();
 Summary score;
 ostringstream grid;
 size_t grid_bytes=0;
 if constexpr(requires{E::windowed;}){
  engine.reject_query();
  if(!engine.m.rejected)engine.result.collect(score);
 }else{
  if(!engine.m.rejected)score.collect(a,engine.qs,path!="-");
  if(c.target[0])grid_bytes=plan_grid(grid,a,engine.qs,c,score.p90);
 }
 auto last=Clock::now();
 MARK(writing);
 Footprint bytes;
 bytes.ranks=score.rank_bytes;
 bytes.diagnostics=grid_bytes;
 const vector<i64>* canceled=nullptr;
 if constexpr(requires{engine.canceled;})if(c.cancel)canceled=&engine.canceled;
 if constexpr(!requires{E::windowed;})if(path!="-"&&!engine.m.rejected)save(path,engine.qs,c.timeout,canceled,bytes);
 if(c.flow&&path!="-")bytes.output+=c.flow->save_tools(path);
 MARK(outside);
 double output=secs(last);
 auto &m=engine.m;
#ifdef _WIN32
 long peak=peak_kib();
#else
 rusage u;getrusage(RUSAGE_SELF,&u);long peak=u.ru_maxrss;
#endif
 auto &o=c.dump?cerr:cout;
 o<<fixed<<setprecision(9)<<"{\"mode\":"<<c.mode<<",\"pages\":"<<c.cap<<",\"lanes\":"<<c.lanes
  <<",\"batch\":"<<c.batch<<",\"budget\":"<<c.budget<<",\"apc\":"<<c.apc<<",\"reserve\":"<<c.reserve
  <<",\"n\":"<<a.count()<<",\"ids\":"<<a.ids<<",\"sent\":"<<m.client<<",\"steps\":"<<m.steps
  <<",\"done\":"<<m.done<<",\"cancel\":"<<score.cancel<<",\"delivered\":"<<score.delivered
  <<",\"generated\":"<<m.generated<<",\"admissions\":"<<m.admit<<",\"hit\":"<<m.hits
  <<",\"preempt\":"<<m.evict<<",\"computed\":"<<m.computed<<",\"virtual_ns\":"<<m.now
  <<",\"first_send_ns\":"<<score.first_send<<",\"last_send_ns\":"<<score.last_send
  <<",\"last_finish_ns\":"<<score.last_finish<<",\"rejected\":"<<m.rejected
  <<",\"peak_live\":"<<m.peak_live<<",\"min_free\":"<<(m.min_free==INT_MAX?-1:m.min_free)
  <<",\"misses\":"<<m.misses<<",\"expired\":"<<m.expired<<",\"cursor\":"<<m.cursor
  <<",\"p90_ttft\":"<<score.p90<<",\"p90_e2e\":"<<score.late
  <<",\"pure\":"<<m.pure<<",\"jumps\":"<<m.jumps<<",\"jump_steps\":"<<m.skipped
  <<",\"visits\":"<<m.visits<<",\"stops\":"<<m.stops<<",\"checks\":"<<m.checks
  <<",\"guards\":"<<m.guards<<",\"avoided\":"<<m.avoided;
 o<<",\"page_size\":"<<P<<",\"fixed\":"<<c.fixed<<",\"atomic_prefill\":"<<c.atomic_prefill;
 if constexpr(requires{m.direct_guards;})
  o<<",\"direct_guards\":"<<m.direct_guards<<",\"mixed_guards\":"<<m.mixed_guards
   <<",\"guard_jumps\":"<<m.guard_jumps<<",\"depth_guards\":"<<m.depth_guards
   <<",\"overlap_scans\":"<<m.overlap_scans;
 if(score.queue>=0)o<<",\"p90_queue_ns\":"<<score.queue;
 if(score.tpot_count)o<<",\"p90_tpot_numerator_ns\":"<<score.tpot_sum
                       <<",\"p90_tpot_denominator\":"<<score.tpot_count;
 o<<",\"registration\":"<<c.registration<<",\"jump\":"<<c.jump<<",\"suppress\":"<<c.suppress
  <<",\"failed\":"<<m.failed<<",\"wake_pub\":"<<m.wake_pub<<",\"blocked_rounds\":"<<m.blocked_rounds
  <<",\"gap\":"<<c.gap<<",\"cross\":"<<c.cross<<",\"ignored_pub\":"<<m.ignored_pub<<",\"idle_ns\":"<<m.idle_ns
  <<",\"iterations\":"<<([&](){if constexpr(requires{engine.physical;})return engine.physical;else return m.steps-m.skipped+m.jumps;})()<<grid.str();
#ifdef STRONG
 if constexpr(requires{m.cross_pubs;})
  o<<",\"cross_pubs\":"<<m.cross_pubs<<",\"cross_jumps\":"<<m.cross_jumps<<",\"stop_wake\":"<<m.stop_wake
   <<",\"stop_arrival\":"<<m.stop_arrival<<",\"stop_capacity\":"<<m.stop_capacity
   <<",\"stop_finish\":"<<m.stop_finish<<",\"stop_timeout\":"<<m.stop_timeout
   <<",\"stop_pub\":"<<m.stop_pub<<",\"stop_mixed\":"<<m.stop_mixed;
 if(c.mode==25||c.mode==26||c.mode==30)o<<",\"width\":"<<strong_width;
#endif
 if constexpr(requires{engine.pool;}){
  auto &p=engine.pool;
  if constexpr(requires{p.v3_stats(o);})p.v3_stats(o);
  if constexpr(requires{p.cuts;})
    o<<",\"online\":"<<p.deferred<<",\"flushes\":"<<p.flushes<<",\"deferrable\":"<<a.deferrable<<",\"runs\":"<<a.widths.size()<<",\"cuts\":"<<p.cuts<<",\"holds\":"<<p.recs<<",\"logical_visits\":"<<p.logical_visits;
  o<<",\"prefix_visits\":"<<p.visited<<",\"alloc\":"<<p.allocs<<",\"publications\":"<<p.pubs
   <<",\"duplicates\":"<<p.dups<<",\"release_refs\":"<<p.released<<",\"dropped\":"<<p.dropped;
 }
#ifdef TAIL_LRU
 o<<",\"anonymous_tail\":true";
#endif
 bytes.inspect(a);
 describe(o,bytes,engine);
 bytes.report(o,c,sizeof(E));
 if(c.flow)c.flow->report(o,m.now);
 DIAG11(diag11.report(o);)
 if constexpr(requires{engine.v8(o);})engine.v8(o);
 if constexpr(requires{m.chosen;})o<<",\"selected\":"<<(m.chosen?m.chosen:c.mode)
   <<",\"hot_rounds\":"<<m.hot_rounds<<",\"summary_rounds\":"<<m.summary_rounds
   <<",\"entered\":"<<m.entered<<",\"exited\":"<<m.exited<<",\"moved\":"<<m.moved;
 if constexpr(requires{m.temp_step;})
  o<<",\"temp_step\":"<<m.temp_step<<",\"temp_started\":"<<m.temp_started
   <<",\"temp_restored\":"<<m.temp_restored<<",\"temp_expired\":"<<m.temp_expired
   <<",\"temp_reader\":"<<m.temp_reader<<",\"event_rows\":"<<m.event_rows
   <<",\"event_fallback\":"<<m.event_fallback<<",\"event_scans\":"<<m.event_scans
   <<",\"event_paid\":"<<m.event_paid<<",\"event_short\":"<<m.event_short;
#ifdef TRACK
 if constexpr(requires{engine.opportunity(o);})engine.opportunity(o);
 if constexpr(requires{m.group_calls;})
  o<<",\"group_calls\":"<<m.group_calls<<",\"group_pages\":"<<m.group_pages
   <<",\"group_scan\":"<<m.group_scan<<",\"group_attached\":"<<m.group_attached
   <<",\"group_short\":"<<m.group_short;
#endif
#ifdef LINEAGE
 book.report(o);
#endif
#ifdef _WIN32
 o<<",\"kernel_cycles\":"<<end_cycles-begin_cycles;
#else
 o<<",\"kernel_cpu_s\":"<<thread_s;
#endif
 o<<",\"fill\":"<<c.fill<<",\"fill_cases\":"<<m.fill_cases<<",\"fill_front_stop\":"<<m.fill_front_stop
  <<",\"fill_arrival\":"<<m.fill_arrival<<",\"fill_capacity\":"<<m.fill_capacity<<",\"fill_cut\":"<<m.fill_cut
  <<",\"fill_present\":"<<m.fill_present<<",\"fill_runs\":"<<m.fill_runs<<",\"fill_rounds\":"<<m.fill_rounds
  <<",\"fill_visits\":"<<m.fill_visits<<",\"fill_wait\":"<<m.fill_wait<<",\"fill_mixed\":"<<m.fill_mixed;
 o<<",\"chunk\":"<<(c.chunk==INT_MAX?0:c.chunk);
 o<<",\"profile\":"<<bool(c.profile);
 o<<",\"group_step\":"<<m.group_step<<",\"group_jump\":"<<m.group_jump<<",\"group_fill\":"<<m.group_fill
  <<",\"group_victims\":"<<m.group_victims;
 o<<",\"join_s\":"<<a.join_s<<",\"joins\":"<<a.joins<<",\"splits\":"<<a.splits<<",\"removed\":"<<a.removed;
 o<<",\"layout_s\":"<<a.layout_s<<",\"extra_runs\":"<<a.extra_runs
  <<",\"parse_s\":"<<a.read_s<<",\"prep_s\":"<<a.index_s<<",\"model_s\":"<<model
  <<",\"init_s\":"<<chrono::duration<double>(start-init).count()
  <<",\"run_s\":"<<chrono::duration<double>(mid-start).count()
  <<",\"metrics_s\":"<<chrono::duration<double>(last-mid).count()<<",\"output_s\":"<<output
  <<",\"rss_kb\":"<<peak<<"}\n";
}
int main(int argc,char**argv)try{
#ifdef _WIN32
 _setmode(_fileno(stdout),_O_BINARY);
#endif
 ios::sync_with_stdio(false);
 if(argc==3&&string_view(argv[1])=="--bounds16"){
  vector<int> rates;
  int g;
  while(cin>>g){
   if(g<1||g>65536)throw invalid_argument("grant outside 1..65536");
   rates.push_back(g);
  }
  if(!cin.eof()||rates.empty())throw invalid_argument("expected integer grants on stdin");
  bounds16(argv[2],rates);return 0;
 }
 if(argc==4&&string_view(argv[1])=="--inspect16"){inspect16(argv[2],stoi(argv[3]));return 0;}
 if(argc==5&&string_view(argv[1])=="--azure16"){azure16(argv[2],argv[3],stoi(argv[4]));return 0;}
 Conf opt{};
 string layout,join,cert,cancel_file,tails,flow_file;
 bool scan=false,registration_set=false,keep16=false,cells16=false,direct16=false,dense16=false;
 int tiles_mask=-1;
 int pos=1,runs=1;
 for(int i=1;i<argc;i++){
  string s=argv[i];
  if(s=="--scan7")scan=true;
  else if(s.starts_with("--runs=")){
   runs=stoi(s.substr(7));
   if(runs<1)throw invalid_argument(s);
  }
  else if(s.starts_with("--tiles="))tiles_mask=stoi(s.substr(8));
  else if(s.starts_with("--flow16="))flow_file=s.substr(9);
  else if(s.starts_with("--tails="))tails=s.substr(8);
  else if(s.starts_with("--calendar="))opt.calendar=stoi(s.substr(11));
  else if(s=="--wheel")opt.wheel=true;
  else if(s=="--trim")opt.trim=true;
  else if(s=="--no-gate")opt.gate=false;
  else if(s=="--audit-gate")opt.audit_gate=true;
  else if(s=="--no-compound")opt.compound=false;
  else if(s=="--resident16")keep16=true;
  else if(s=="--verdict")opt.verdict=true;
  else if(s=="--rank-replay")opt.rank_replay=true;
  else if(s=="--full-rank")opt.full_rank=true;
  else if(s=="--deadlines")opt.deadlines=true;
  else if(s=="--no-pure")opt.pure_jump=false;
  else if(s=="--no-mixed")opt.mixed_jump=false;
  else if(s.starts_with("--first-limit="))opt.first_limit=stoll(s.substr(14));
  else if(s.starts_with("--end-limit="))opt.end_limit=stoll(s.substr(12));
  else if(s=="--direct16")direct16=true;
  else if(s=="--dense16")dense16=true;
  else if(s=="--envelope16")opt.envelope=true;
  else if(s=="--cells16")cells16=true;
  else if(s.starts_with("--fair-chunk=")){
   policy8.fair=stoi(s.substr(13));
   if(policy8.fair<1||policy8.fair>65536)throw invalid_argument("fair-chunk=1..65536");
  }
  else if(s.starts_with("--surge=")){
   auto p=ints(s.c_str()+8);
   if(p.size()!=3||p[0]<1||p[1]<1||p[2]<0||p[2]>65536)throw invalid_argument("surge=threshold,budget,chunk");
   policy8.surge=p[0];policy8.surge_budget=p[1];policy8.surge_chunk=p[2]?p[2]:INT_MAX;
  }
  else if(s=="--decode-first")policy8.df=true;
  else if(s=="--once")policy8.once=true;
  else if(s.starts_with("--qtime="))policy8.times=s.substr(8);
  else if(s.starts_with("--epoch=")){
   auto p=ints(s.c_str()+8);
   if(p.size()!=3||p[0]<1||p[1]<1||p[2]<0)throw invalid_argument("epoch=rounds,budget,chunk");
   policy8.period=p[0];policy8.b=p[1];policy8.c=p[2]?p[2]:INT_MAX;
  }
  else if(s.starts_with("--reg=")){
   registration_set=true;
   auto v=s.substr(6);
   if(v=="now")opt.registration=Conf::Immediate;
   else if(v=="dag")opt.registration=Conf::DAG;
   else if(v=="online")opt.registration=Conf::Online;
   else if(v=="depth")opt.registration=Conf::Depth;
   else throw invalid_argument(s);
  }else if(s.starts_with("--prefill=")){
   auto v=s.substr(10);
   if(v=="observe")opt.fill=1;
   else if(v=="replay")opt.fill=2;
   else if(v=="bulk")opt.fill=3;
   else throw invalid_argument(s);
  }else if(s.starts_with("--chunk=")){
   opt.chunk=stoi(s.substr(8));
   if(opt.chunk<1)throw invalid_argument(s);
  }else if(s=="--atomic-prefill")opt.atomic_prefill=true;
  else if(s=="--no-direct")opt.direct=false;
  else if(s.starts_with("--retry="))opt.retry=stoi(s.substr(8));
  else if(s.starts_with("--cancel="))cancel_file=s.substr(9);
  else if(s=="--step")opt.jump=false;
  else if(s=="--cross=1")opt.cross=true;
  else if(s=="--guard")opt.suppress=true;
  else if(s=="--guard=gap")opt.gap=opt.suppress=true;
  else if(s.starts_with("--limits=")){
   istringstream args(s.substr(9));string v;
   for(auto& x:opt.target){
    if(!getline(args,v,',')||(x=llround(stod(v)*1e9))<=0)throw invalid_argument(s);
   }
   if(getline(args,v,','))throw invalid_argument(s);
  }
#ifdef STRONG
  else if(s.starts_with("--layout="))layout=s.substr(9);
  else if(s.starts_with("--join="))join=s.substr(7);
  else if(s.starts_with("--cert="))cert=s.substr(7);
  else if(s.starts_with("--width=")){
   strong_width=stoi(s.substr(8));
   if(strong_width<2||strong_width>65536)throw invalid_argument(s);
  }
#endif
  else if(s.starts_with("--")&&s!="--pack")throw invalid_argument(s);
  else argv[pos++]=argv[i];
 }
 argc=pos;
#ifdef CORE7
 bool automatic=argc>5&&string(argv[5])=="auto";
 bool changing=policy8.period||policy8.df||policy8.feedback();
 if(automatic){
  if(!registration_set)opt.registration=Conf::Depth;
  opt.suppress=opt.gap=true;
  if(!changing&&!opt.fill&&opt.chunk==INT_MAX)opt.fill=3;
  if(join.empty())join="protect";
  strong_width=32768;
 }
#else
 bool automatic=false;
 (void)registration_set;
#endif
 auto load=[&](const string& name,bool apc,bool compact){
#ifdef STRONG
  if(join=="bulk"){Input a;a.unpack(name,apc,compact,true);return a;}
  if(join=="index"||join=="protect"){
   if(!apc||!compact)throw invalid_argument("compiled paths need compact APC");
   return compile_paths(name,join=="protect");
  }
#endif
  Input a(name,apc,compact);
#ifdef STRONG
  if(!join.empty()){
   if(!compact||!apc)throw invalid_argument("joins require compact paths with APC");
   a.fuse(join);
  }
#endif
  return a;
 };
 if(argc==5&&string(argv[1])=="--pack"){
  const int apc=stoi(argv[4]);
  Input a=load(argv[2],apc,true);
  auto start=Clock::now();a.pack(argv[3],apc);
  cout<<"{\"parse_s\":"<<a.read_s<<",\"prep_s\":"<<a.index_s<<",\"pack_s\":"<<secs(start)
      <<",\"rows\":"<<a.rows.size()<<",\"runs\":"<<a.widths.size()<<",\"ids\":"<<a.ids
      <<",\"join_s\":"<<a.join_s<<",\"joins\":"<<a.joins<<",\"removed\":"<<a.removed<<"}\n";
  return 0;
 }
 if(argc<6){
  cerr<<"sim FILE OUT_PREFIX PAGES LANES MODE [BATCH BUDGET APC RESERVE DUMP CUTOFF_NS TIMEOUT_NS PROFILE PRIORITY] [--reg=now|dag|online] [--step] [--guard|--guard=gap] [--width=N] [--limits=JCT,QUEUED,ALL,TTFT]\n";
  return 1;
 }
 auto number=[&](int i,int v){return i<argc?stoi(argv[i]):v;};
 Conf c{1000000,0,number(6,64),number(7,8192),number(8,1),number(9,0),0,number(10,0)};
 auto lanes=ints(argv[4]);c.lanes=lanes.front();
 c.pure_jump=opt.pure_jump;c.mixed_jump=opt.mixed_jump;
 c.envelope=opt.envelope;
 c.rank_replay=opt.rank_replay;
 c.wheel=opt.wheel;c.trim=opt.trim;
 c.calendar=opt.calendar;c.gate=opt.gate;c.audit_gate=opt.audit_gate;c.compound=opt.compound;
 c.deadlines=opt.deadlines;c.verdict=opt.verdict;c.full_rank=opt.full_rank;
 c.first_limit=opt.first_limit;c.end_limit=opt.end_limit;
 c.chunk=opt.chunk;
 c.atomic_prefill=opt.atomic_prefill;c.direct=opt.direct;c.retry=opt.retry;
 c.fill=opt.fill;
 c.registration=opt.registration;c.jump=opt.jump&&c.dump!=2;c.suppress=opt.suppress;c.target=opt.target;
 c.gap=opt.gap;c.cross=opt.cross;
 if(argc>11)c.cutoff=stoll(argv[11]);
 if(argc>12)c.timeout=stoll(argv[12]);else c.timeout=c.cutoff;
 if(c.batch<1||c.budget<c.batch||c.lanes<1||c.cutoff<1||c.timeout<c.cutoff)
  throw runtime_error("invalid budget, batch, lanes or window");
 auto modes=automatic?vector<int>{changing?73:58}:ints(argv[5]),caps=ints(argv[3]);
 try{
  for(int mode:modes)policy8.validate(c,mode,scan,argc>13&&string(argv[13])!="fixed");
 }catch(const invalid_argument& e){
  cerr<<e.what()<<'\n';
  return 2;
 }
 if(scan&&(lanes.size()!=1||modes.size()!=1||c.dump||argc>13))throw invalid_argument("scan7 uses one lane count, one mode, synthetic clock, output files");
 if(c.fill)for(int m:modes)if(m!=29&&m!=31&&m<33)
  throw invalid_argument("prefill jump requires slide or endpoints");
#ifdef LINEAGE
 if(modes.size()!=1||caps.size()!=1||lanes.size()!=1||c.batch>64||
    !getenv("KV6_RANGES")||!getenv("KV6_CUTS")||
    (modes[0]!=29&&modes[0]!=31&&modes[0]<33))throw invalid_argument("ledger requires one trace, a supported mode and two output paths");
#endif
 auto compact=[](int m){return m>=13&&m!=20;};
 bool slim=compact(modes.front());
 for(int m:modes)if(compact(m)!=slim)throw runtime_error("keep range and flat runs separate");
 if(!slim&&c.registration!=Conf::Immediate)throw invalid_argument("delay requires compact paths");
 if(c.dump==2&&c.registration!=Conf::Immediate)throw invalid_argument("internal snapshots require immediate registration");
 if(c.dump==4&&c.registration!=Conf::Immediate)throw invalid_argument("jump snapshots require immediate registration");
 bool windowed=modes.size()==1&&(modes[0]==120||modes[0]==121);
 if(c.envelope&&(!windowed||policy8.feedback()||policy8.period||c.atomic_prefill))
  throw invalid_argument("grant envelope needs a static stream replay");
 if((keep16||direct16||dense16||cells16||c.rank_replay||c.verdict||c.full_rank)&&!windowed)throw invalid_argument("stream option without stream engine");
#ifdef SAMPLING
 sampling::start();
 MARK(reading);
#endif
 Input a;
 if(!windowed||!flat16(a,argv[1],c.apc,keep16,direct16)){
#ifdef STRONG
  if(windowed&&!dense16&&(join=="protect"||join=="index"))a=compile_paths(argv[1],join=="protect",true);
  else
#endif
  a=load(argv[1],c.apc,slim);
 }
 if(c.reserve<0||c.reserve>3)throw invalid_argument("admission must be 0..3");
 if(c.reserve>=2&&(!a.size.empty()||!flow_file.empty()||!cancel_file.empty()||argc>14))
  throw invalid_argument("align and slack require external arrivals without cancellation or priority");
 unique_ptr<Flow16> flow;
 if(!flow_file.empty()){
  if((modes!=vector<int>{1}&&modes!=vector<int>{2}&&modes!=vector<int>{112})||
     !c.apc||c.registration!=Conf::Immediate||caps.size()!=1||lanes.size()!=1||runs!=1||
     scan||!cancel_file.empty()||argc>14||string(argv[2])=="stream"||!a.arrivals.empty())
   throw invalid_argument("workflow requires one immediate APC template replay");
  a.size.clear();a.roots.clear();
  flow=make_unique<Flow16>(flow_file,a,string(argv[2])!="-");
  c.flow=flow.get();
  if(flow->ranked)c.suppress=false;
 }
 vector<pair<i64,int>> cancel;
 if(!cancel_file.empty()){
  if(!a.size.empty()||modes!=vector<int>{1})throw invalid_argument("cancellation requires external reference");
  ifstream src(cancel_file);
  int id;i64 at;
  while(src>>id>>at){
   if(at<a.rows.at(id).ts)throw invalid_argument("cancel before arrival");
   cancel.emplace_back(at,id);
  }
  if(!src.eof()||cancel.empty())throw invalid_argument("invalid cancellation input");
  sort(cancel.begin(),cancel.end());c.cancel=&cancel;
 }
 if(c.registration==Conf::Depth)for(int m:modes)
   if(m!=26&&m!=29&&m!=31&&m<33)throw invalid_argument("depth requires S1, slide or endpoints");
#ifdef STRONG
 for(int m:modes)if((m==31||m==38||m==39||(m>=41&&m<110))&&(!c.apc||c.registration==Conf::DAG))
  throw invalid_argument("endpoints require immediate or online APC");
 if(!a.merged.empty()&&slim){
  if(c.registration==Conf::DAG)throw invalid_argument("joined paths require immediate or online registration");
  for(int m:modes){
   if(m!=26&&m!=30&&m!=29&&m!=31&&m!=32&&m<33)throw invalid_argument("unsupported joined representation");
  }
 }
 if(!cert.empty()){
  if(modes!=vector<int>{32}||c.registration!=Conf::Immediate||c.chunk!=INT_MAX||strong_width!=16384)
   throw invalid_argument("certificate requires 32, greedy immediate, width 16384");
  if(cert=="read"||cert=="dep")a.certify(cert=="dep");
  else if(cert!="off")throw invalid_argument("unknown certificate");
 }
 if(find(modes.begin(),modes.end(),32)!=modes.end()&&cert.empty())throw invalid_argument("mode 32 requires --cert=");
#endif
 a.plan(c.registration==Conf::DAG);
 if(c.deadlines&&!a.size.empty())throw invalid_argument("deadline order requires external arrivals");
#ifdef STRONG
 if(!layout.empty()){
  for(int m:modes)if(m!=26&&m!=30)throw invalid_argument("layout requires S1/S2");
  if(argc>14&&layout=="order")throw invalid_argument("order requires FCFS without priority override");
  a.layout(layout);
 }
#endif
 unique_ptr<Profile> profile;
 auto t=Clock::now();
 if(argc>13&&string(argv[13])=="fixed")c.fixed=true;
 else if(argc>13){
  if(c.budget>4096||c.batch>64)throw runtime_error("profile dimensions");
  profile=make_unique<Profile>(argv[13]);c.profile=profile.get();
 }
 vector<int> priority;
 if(argc>14){
  ifstream order(argv[14]);int j;
  while(order>>j)priority.push_back(j);
  if(priority.size()!=a.rows.size())throw runtime_error("priority count");
  c.priority=&priority;
 }
 double model=secs(t);
 c.source_bytes=filesystem::file_size(argv[1]);
 if(c.profile)c.auxiliary_bytes+=filesystem::file_size(argv[13]);
 if(c.priority)c.auxiliary_bytes+=filesystem::file_size(argv[14]);
 if(c.flow)c.auxiliary_bytes+=filesystem::file_size(flow_file);
 if(c.cancel)c.auxiliary_bytes+=filesystem::file_size(cancel_file);
 string prefix=argv[2];
 bool stream=prefix=="stream";
 int np=0,nb=0,nc=0;
 i64 ordinal=0;
 unique_ptr<tiles::Index> index;
 if(tiles_mask>=0){
  if(!stream||changing||!c.apc||a.ids||!a.widths.empty()||!a.size.empty()||argc>13||
     modes.size()!=1||(modes[0]!=71&&modes[0]!=82))
   throw invalid_argument("tiles require static private FCFS with synthetic clock and mode 71/82");
  index=make_unique<tiles::Index>(a,tiles_mask&1,tiles_mask&2);
 }
 auto more=[&](){
  if(!stream)return true;
  if(!(cin>>np>>nb>>nc>>prefix))return false;
  if(cells16&&!(cin>>c.budget>>policy8.df))throw invalid_argument("cells16 requires budget and decode-first");
  if(index&&!(cin>>ordinal))throw invalid_argument("tiles require an ordinal");
  return true;
 };
 for(int run=0;(stream||run<runs)&&more();++run)for(int grid=0;grid<(scan?4:1);++grid)for(int slots:lanes)for(int cap:caps)for(int mode:modes){
  if(stream){
   cap=np;c.batch=nb;c.chunk=nc?nc:INT_MAX;
   c.fill=automatic&&!changing&&!nc?3:0;
   policy8.validate(c,mode,false,bool(c.profile));
  }
  if(scan){c.batch=32<<(grid/2);c.budget=1024<<(grid%2);}
  if(slots<1||cap<1)throw invalid_argument("capacity or lanes");
  if(c.batch<1||c.batch>MaxBatch||c.budget<c.batch||c.budget>65536||
     (mode<110&&mode!=0&&mode!=1&&mode!=2&&c.batch>64)||(c.profile&&c.batch>64))
   throw invalid_argument("invalid batch or token budget for selected engine");
  if(c.profile&&c.budget>4096)throw invalid_argument("profile budget");
  if(c.atomic_prefill&&(policy8.period||(mode!=1&&mode!=2&&mode!=110&&!windowed)))
   throw invalid_argument("atomic prefill requires static reference or exact");
  c.lanes=slots;
  c.cap=cap;c.mode=mode;
  if(!tails.empty()){
   if(!windowed||!c.apc||a.ids||(tails!="stack"&&tails!="threshold"&&tails!="anonymous"))
    throw invalid_argument("tails method requires a private APC stream");
#ifdef TAIL_LRU
   if(tails=="threshold"&&policy8.df)throw invalid_argument("threshold requires FCFS");
#else
   if(tails!="anonymous")throw invalid_argument("stack/threshold require TAIL");
#endif
  }
  if(mode==0&&(opt.suppress||opt.registration!=Conf::Immediate))throw invalid_argument("R is step-only");
  c.jump=opt.jump&&mode!=0&&mode!=1&&mode!=2&&c.dump!=2;
  string out=prefix=="-"?"-":prefix+(lanes.size()>1?"."+to_string(slots):"")+"."+to_string(cap)+"."+to_string(mode)+".csv";
  if(scan&&prefix!="-")out=prefix+"."+to_string(cap)+"."+to_string(c.batch)+"."+to_string(c.budget)+"."+to_string(mode)+".csv";
  if(runs>1&&out!="-")out+="."+to_string(run);
  if(mode==95||mode==96||mode==101||mode==102){
   c.fill=c.chunk==INT_MAX?3:0;
   c.mode=c.fill?58:(mode==95?85:mode==96?92:mode==101?93:102);
  }
  if(index){
   one<tiles::Replay>(a,c,out,model,*index,ordinal);
   cout.flush();
   continue;
  }
#ifdef REQUEST_OFFSETS
  if(c.mode!=73)throw invalid_argument("individual pause experiment requires mode 73");
#endif
  switch(c.mode){
   case 120: case 121:
   case 110: case 111: case 112:{
    auto replay=[&]<class M>(){
     if(windowed)one<ArrayEngine<M,MaxBatch,Window16<M>>>(a,c,out,model);
     else one<ArrayEngine<M,MaxBatch>>(a,c,out,model);
    };
    if(a.ids||mode==112){
     if(!c.apc)throw invalid_argument("shared pool requires APC");
     replay.template operator()<FrontPool>();
    }else{
     int grant=max(min(c.budget,c.chunk),min(policy8.b,policy8.c));
#ifdef TAIL_LRU
     bool single=!policy8.period||grant<=2*P;
#else
     bool single=grant<=P;
#endif
     single|=c.chunk>=c.budget&&(!policy8.period||policy8.c>=policy8.b);
     if(policy8.feedback())single=false;
#ifdef TAIL_LRU
     if(windowed&&c.apc&&tails=="threshold"&&!policy8.df)
      one<ArrayEngine<Threshold16,MaxBatch,Window16<Threshold16>>>(a,c,out,model);
     else if(windowed&&c.apc&&(tails=="stack"||(!single&&tails.empty())))
      one<ArrayEngine<TailStack16,MaxBatch,Window16<TailStack16>>>(a,c,out,model);
     else
#endif
     if((mode==110||windowed)&&(!c.apc||single)&&tails!="anonymous")replay.template operator()<Private15>();
     else replay.template operator()<Anon15>();
    }
    break;
   }
   case 2: one<Physical>(a,c,out,model);break;
   case 1: one<Reference8>(a,c,out,model);break;
   case 71: case 82: case 83: case 84: case 85: case 86: case 87: case 90: case 91: case 97: case 98: case 99: case 100: one<Array8>(a,c,out,model);break;
#ifdef SPAN8
   case 72: one<Epoch8<true>>(a,c,out,model);break;
   case 73: case 77: case 78: one<Epoch8<false>>(a,c,out,model);break;
   case 79: case 80: case 81: case 88: case 89: case 92: case 93: case 94: case 102: one<Epoch8<false,true>>(a,c,out,model);break;
   case 74: one<Head8<Permanent>>(a,c,out,model);break;
   case 75: one<Head8<Calendar>>(a,c,out,model);break;
   case 76: one<Head8<Ordered>>(a,c,out,model);break;
#endif
   case 0: one<Engine<Pool,Binary,OnFailure>>(a,c,out,model);break;
#ifndef CORE7
   case 17: one<Engine<Segments<true>,Histogram,OnFailure>>(a,c,out,model);break;
   case 18: one<Engine<Segments<true,true>,Histogram,OnFailure>>(a,c,out,model);break;
   case 29: one<Engine<Segments<true,true,false,true>,Histogram,OnFailure>>(a,c,out,model);break;
   case 33: one<Engine<Segments<true,true,false,true,1>,Histogram,OnFailure>>(a,c,out,model);break;
   case 34: one<Engine<Segments<true,true,false,true,2>,Histogram,OnFailure>>(a,c,out,model);break;
   case 35: one<Engine<Segments<true,true,false,true,3>,Histogram,OnFailure>>(a,c,out,model);break;
   case 36: one<Engine<Segments<true,true,false,true,4>,Histogram,OnFailure>>(a,c,out,model);break;
   case 37: one<Engine<Segments<true,true,false,true,5>,Histogram,OnFailure>>(a,c,out,model);break;
   case 23: one<Engine<Segments<true,true,true>,Histogram,OnFailure>>(a,c,out,model);break;
#endif
#ifdef STRONG
   case 31: one<Engine<FrontPool,Histogram,OnFailure>>(a,c,out,model);break;
   case 41:
   case 39: one<Engine<FrontPool,Histogram,OnFailure,true>>(a,c,out,model);break;
   case 51: one<HotEngine<FrontPool,Histogram,OnFailure>>(a,c,out,model);break;
   case 52: one<Engine<FrontPool,Histogram,OnFailure,Individual>>(a,c,out,model);break;
   case 53: one<Engine<FrontPool,Histogram,OnFailure,Combined>>(a,c,out,model);break;
   case 54: one<Engine<FrontPool,Histogram,OnFailure,Window>>(a,c,out,model);break;
   case 55: one<Engine<FrontPool,Histogram,OnFailure,Visible>>(a,c,out,model);break;
   case 56: one<Engine<FrontPool,Histogram,OnFailure,Calendar>>(a,c,out,model);break;
   case 57: one<ChunkEngine<FrontPool,Histogram,OnFailure>>(a,c,out,model);break;
   case 59: one<ChunkEngine<FrontPool,Histogram,OnFailure,false>>(a,c,out,model);break;
   case 60: one<Engine<FrontPool,Histogram,OnFailure,Ordered>>(a,c,out,model);break;
   case 58:
    if(c.reserve||c.fill==1)throw invalid_argument("auto uses on-demand allocation and standard jumps");
    if(c.chunk!=INT_MAX&&c.batch>=8)one<AutoChunk>(a,c,out,model);
    else if(c.batch<8)one<AutoHot>(a,c,out,model);
    else if(a.generation_shared)one<Adaptive<Ordered>>(a,c,out,model);
    else one<Adaptive<Permanent>>(a,c,out,model);
    break;
#ifndef CORE7
   case 38: one<Engine<FrontPoolT<true>,Histogram,OnFailure>>(a,c,out,model);break;
   case 40: one<Engine<Segments<true,true,false,true,3>,Histogram,OnFailure,true>>(a,c,out,model);break;
   case 32: one<Engine<StrongPool<true,false,false,true>,Histogram,OnFailure>>(a,c,out,model);break;
   case 25: one<Engine<StrongPool<false>,Histogram,OnFailure>>(a,c,out,model);break;
   case 26:
    if(layout.empty())one<Engine<StrongPool<true>,Histogram,OnFailure>>(a,c,out,model);
    else one<Engine<StrongPool<true,false,true>,Histogram,OnFailure>>(a,c,out,model);
    break;
   case 30:
    if(layout.empty())one<Engine<StrongPool<true,true>,Histogram,OnFailure>>(a,c,out,model);
    else one<Engine<StrongPool<true,true,true>,Histogram,OnFailure>>(a,c,out,model);
    break;
#endif
#endif
#ifdef RESIDENT
   case 27: one<Engine<ResidentPool<false>,Histogram,OnFailure>>(a,c,out,model);break;
   case 28: one<Engine<ResidentPool<true>,Histogram,OnFailure>>(a,c,out,model);break;
#endif
#ifdef ARRAY
   case 21: one<Engine<CompactPool<1>,Histogram,OnFailure>>(a,c,out,model);break;
   case 24: one<Engine<CompactPool<64,true>,Histogram,OnFailure>>(a,c,out,model);break;
#endif
   default: throw runtime_error("unknown mode");
  }
  cout.flush();
 }
#ifdef SAMPLING
 sampling::stop();
#endif
 return 0;
}catch(const overflow_error& error){
 cerr<<error.what()<<'\n';
 return 2;
}
