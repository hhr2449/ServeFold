// J1 transfer thresholds. Exact minimum allocated GPU time, all ties.
#define SF_GRID23
#include "kernel.hpp"
#include "online20.hpp"
#include "d23_link.hpp"
#include <future>
#include <set>
#include "j1_select23.hpp"

namespace {
struct Best {
 i64 cap;
 vector<int> ties;
 int good=0;
 void offer(i64 cost,int hits,int q){
  if(cost>cap)return;
  if(cost<cap){cap=cost;ties.clear();}
  if(ties.empty())good=hits;
  ties.push_back(q);
 }
};
struct Entry {
 int pos,end,lane,finished,witness;
 i64 now,events,transfers;
 bool stopped,failed;
 sfj1::Gate23 gate;
 vector<int> misses;
 int jumps=0,reused=0,writes=0;
 i64 saved_transfers=0;
};
struct Result {
 vector<Best> answers;
 vector<Entry> proof;
};
}

int main(int argc,char** argv) try {
 auto start=Clock::now();
 if(argc!=5)throw invalid_argument("select23 trace.kvt out cache|stop|cover|cut|local|splice|emit 1|2 < params");
 ios::sync_with_stdio(false);
 cin.exceptions(ios::failbit|ios::badbit);
 sfj1::Config c{};
 c.buffer23=true;
 cin>>c.n>>c.cap>>c.batch>>c.budget>>c.route>>c.override_id>>c.target
    >>c.page_bytes>>c.ns_per_page>>c.setup>>c.shared>>c.threshold>>c.estimate>>c.recycle;
 if(c.n<2||c.n>4||c.cap<1||c.batch<1||c.batch>2048||c.budget<1||
    (c.route!=0&&c.route!=2&&c.route!=5)||c.page_bytes<1||c.ns_per_page<0||c.setup<0||
    c.estimate<0||c.estimate>2)throw invalid_argument("invalid J1 settings");
 Input input(argv[1],true);
 const int n=input.count();
 if(!n||!input.size.empty())throw invalid_argument("need external nonempty input");
 if(c.override_id>=n||c.override_id< -1||
    (c.override_id>=0&&(c.target<0||c.target>=c.n)))throw invalid_argument("invalid override");
 int k;cin>>k;
 if(k<0||k>n)throw invalid_argument("invalid cancellation count");
 vector<pair<i64,int>> cancel;
 set<int> ids;
 for(int z=0;z<k;++z){
  int id;i64 at;cin>>id>>at;
  i64 birth=input.rows.at(id).ts;
  if(!ids.insert(id).second||at<birth||(id==c.override_id&&at==birth))
    throw invalid_argument("repeated cancellation, early cancellation or impossible override");
  cancel.emplace_back(at,id);
 }
 sort(cancel.begin(),cancel.end());
 int m;cin>>m;
 if(m<1)throw invalid_argument("empty grid");
 vector<int> points(m);
 int prev=0;
 for(int& q:points){cin>>q;if(q<=prev)throw invalid_argument("need increasing positive thresholds");prev=q;}
 int count;cin>>count;
 if(count<1)throw invalid_argument("empty contracts");
 vector<sfj1::Target23> rules(count);
 for(auto& r:rules){
  cin>>r.first>>r.finish>>r.percent>>r.budget;
  if(r.first<0||r.finish<0||r.percent<1||r.percent>100||r.budget<0)
   throw invalid_argument("invalid deadlines, rate or GPU budget");
  r.need=(i64(n)*r.percent+99)/100;
 }
 string method=argv[3],cores=argv[4];
 bool emit=method=="emit",early=method=="stop"||method=="cut",cover=method=="cover"||method=="cut";
 bool segments=method=="local"||method=="splice";
 if(segments)early=cover=true;
 if(!early&&!cover&&!emit&&method!="cache")throw invalid_argument("invalid method");
 if(cores!="1"&&cores!="2")throw invalid_argument("invalid lanes");
 int upper=0;
 i64 last=0;
 for(auto& r:input.rows){
  if(r.ts<last||r.p<1||r.d<1||r.p>524288||r.d>524288-r.p||
     (c.recycle&&int(r.path.size())>r.p/P))throw invalid_argument("invalid request");
  last=r.ts;
  if(c.ns_per_page)upper=max(upper,min((r.p-1)/P,int(r.path.size())));
 }
 // Only one representative is needed for the entire statically disabled tail.
 int unique=min<i64>(m,upper_bound(points.begin(),points.end(),upper)-points.begin()+1LL);
 int lanes=(cores=="2"&&unique>1)?2:1;
 filesystem::path root=argv[2];
 if(!filesystem::create_directory(root))throw invalid_argument("need fresh output path");
 sfj1::Necessary23 bound(input,c.cap,c.budget,c.n,rules,cancel);
 const bool screened=!emit&&!bound.possible;
 sfj1::Cuts23 cuts;
 if(segments&&!screened&&cancel.empty()&&unique>1)cuts.build(input);
 if(screened)lanes=1;
 auto prepared=Clock::now();
 auto run=[&](int lane){
  int pos=unique*lane/lanes,limit=(lane+1==lanes?m:unique/2);
  Result out;
  for(auto& r:rules)out.answers.push_back({r.budget,{},0});
  sfj1::Memo23 memo(cuts,method=="splice");
  if(screened)return out;
  while(pos<limit){
   int q=points[pos];
   sfj1::Config cfg=c;cfg.threshold=q;
   filesystem::path dest;
   if(emit){dest=root/to_string(q);filesystem::create_directory(dest);}
   sfj1::Engine engine(input,cfg,dest);
   engine.collect23=cover;
   auto& judge=engine.judge;
   judge.early=early;
   for(int j=0;j<count;++j)judge.add(rules[j],out.answers[j].cap,n,c.n);
   engine.cursor.bind(memo,rules.size());
   engine.run(cancel);
   engine.cursor.close(engine);
   auto gate=engine.gate23;
   if(!cover){gate.low=q;gate.high=q>upper?INT_MAX:q;}
   if(q<gate.low||q>gate.high)throw logic_error("unbound representative");
   int end=upper_bound(points.begin()+pos,points.begin()+limit,gate.high)-points.begin();
   Entry row{pos,end,lane,engine.finished,judge.witness,engine.now,engine.seq,engine.transfers,
             judge.stopped,judge.failed,gate,{}};
   row.jumps=engine.cursor.jumps;row.reused=engine.cursor.reused;
   row.writes=engine.cursor.writes;row.saved_transfers=engine.cursor.skipped_transfers;
   for(int j=0;j<count;++j){
    auto& x=judge.tests[j];
    row.misses.push_back(x.misses);
    if(!judge.stopped&&!judge.failed&&x.misses<=x.allowed&&engine.now<=x.latest)
     for(int i=pos;i<end;++i)out.answers[j].offer(engine.now*c.n,n-x.misses,points[i]);
   }
   out.proof.push_back(move(row));
   pos=end;
  }
  return out;
 };
 future<Result> second;
 if(lanes==2)second=async(launch::async,run,1);
 Result result=run(0);
 if(lanes==2){
  Result other=second.get();
  for(int j=0;j<count;++j){
   auto& x=other.answers[j];
   for(int q:x.ties)result.answers[j].offer(x.cap,x.good,q);
  }
  for(auto& x:other.proof)result.proof.push_back(move(x));
 }
 auto solved=Clock::now();
 ofstream choice,ledger;
 choice.exceptions(ios::failbit|ios::badbit);ledger.exceptions(ios::failbit|ios::badbit);
 ofstream bounds;
 bounds.exceptions(ios::failbit|ios::badbit);
 bounds.open(root/"bounds.csv");
 bounds<<"contract,max_good,drain_lower_ns,overflow,capacity_id,cancel_id,screened\n";
 for(int j=0;j<count;++j)bounds<<j<<','<<bound.upper[j]<<','<<i64(min(bound.drain,WideTime(INT64_MAX)))<<','
   <<(bound.drain>INT64_MAX)<<','<<bound.capacity<<','<<bound.cancelled<<','<<screened<<'\n';
 bounds.close();
 choice.open(root/"choice.csv");
 choice<<"contract,status,needed,gpu_ns,selected,good,ties\n";
 for(int j=0;j<count;++j){
  auto& x=result.answers[j];
  bool found=!x.ties.empty();
  choice<<j<<','<<(!found?"infeasible":x.ties.size()==1?"selected":"tie")<<','<<rules[j].need<<',';
  if(!found)choice<<",,,";
  else{
   choice<<x.cap<<','<<x.ties[0]<<','<<x.good<<',';
   for(size_t p=0;p<x.ties.size();++p){if(p)choice<<'|';choice<<x.ties[p];}
  }
  choice<<'\n';
 }
 choice.close();
 ledger.open(root/"proof.csv");
 ledger<<"lane,source,last,finished,at_ns,events,transfers,stopped,failed,witness,lo,hi,checks,fail_id,fail_ns,fail_src,fail_dst,fail_local,fail_end,pass_id,pass_ns,pass_src,pass_dst,pass_local,pass_end";
 for(int j=0;j<count;++j)ledger<<",miss_"<<j;
 ledger<<",jumps,reused,writes,saved_transfers";
 ledger<<'\n';
 i64 jumps=0,reused=0,writes=0,saved=0;
 int stops=0;
 i64 events=0;
 for(auto& x:result.proof){
  ledger<<x.lane<<','<<points[x.pos]<<','<<points[x.end-1]<<','<<x.finished<<','<<x.now<<','
        <<x.events<<','<<x.transfers<<','<<x.stopped<<','<<x.failed<<','<<x.witness<<',';
  x.gate.write(ledger);
  for(auto v:x.misses)ledger<<','<<v;
  ledger<<','<<x.jumps<<','<<x.reused<<','<<x.writes<<','<<x.saved_transfers;
  jumps+=x.jumps;reused+=x.reused;writes+=x.writes;saved+=x.saved_transfers;
  ledger<<'\n';
  stops+=x.stopped;events+=x.events;
 }
 ledger.close();
 auto ns=[](auto t){return chrono::duration_cast<chrono::nanoseconds>(t).count();};
 cout<<"{\"requests\":"<<n<<",\"lanes\":"<<lanes<<",\"executions\":"<<result.proof.size()
     <<",\"stops\":"<<stops<<",\"events\":"<<events<<",\"upper\":"<<upper
     <<",\"cuts\":"<<cuts.count<<",\"jumps\":"<<jumps<<",\"reused\":"<<reused
     <<",\"writes\":"<<writes<<",\"saved_transfers\":"<<saved<<",\"screened\":"<<screened
     <<",\"parse_ns\":"<<ns(prepared-start)<<",\"kernel_ns\":"<<ns(solved-prepared)
     <<",\"save_ns\":"<<ns(Clock::now()-solved)<<"}\n";
 return 0;
} catch(const exception& e){cerr<<"select23: "<<e.what()<<'\n';return 1;}
