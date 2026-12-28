#include "tier.hpp"
#include <ctime>
namespace tier16 {

template<Track track>
void run(Input& input,Conf cfg,const Options& opt,ostream* rows,ostream* trace){
 using Server=Actor<track>;
 int count=opt.route==One?1:2;
 vector<int> owner(input.rows.size());
 vector<int> arrivals;
 if(count>1){
  if(!input.size.empty())throw invalid_argument("two instances require external arrivals");
  arrivals.swap(input.arrivals);
 }
 Bus buses[2];
 unique_ptr<Server> servers[2];
 auto begin=Clock::now();
 auto cpu=clock();
 for(int i=0;i<count;i++)
  servers[i]=make_unique<Server>(input,cfg,opt,buses[opt.shared()?0:i],i,trace);
 if(count==1){
  auto& s=*servers[0];
  s.assigned=input.rows.size();
  for(;;){
   if(s.idle()){
    auto [at,j]=s.next();if(j<0)break;
    i64 pause=max<i64>(0,at-s.m.now);
    s.m.now+=pause;s.m.idle_ns+=pause;
   }
   s.drain();
   s.dispatch();
  }
 }else{
  // Every actor commits one noninterruptible dispatch. Other actors
  // see deliveries only once the corresponding end time has passed.
  size_t cursor=0;
  auto next=[&](){return cursor<arrivals.size()?input.rows[arrivals[cursor]].ts:INT64_MAX;};
  for(;;){
   i64 t=next();
   for(auto& s:servers)if(!s->idle())t=min(t,s->m.now);
   if(t==INT64_MAX)break;
   while(next()==t){
    int j=arrivals[cursor++];
    int i=opt.route==RoundRobin?(j&1):(servers[1]->outstanding(t)<servers[0]->outstanding(t));
    auto& s=*servers[i];
    if(s.m.now<t){
     s.m.idle_ns+=t-s.m.now;
     s.m.now=t;
    }
    owner[j]=i;
    s.wait.push_back(j);s.qs[j].ts=t;++s.assigned;
    if(trace)*trace<<"A "<<i<<' '<<t<<' '<<j<<'\n';
   }
   for(auto& s:servers)if(!s->idle()&&s->m.now==t)s->dispatch(next());
  }
 }
 double cpu_s=double(clock()-cpu)/CLOCKS_PER_SEC;
 double wall_s=chrono::duration<double>(Clock::now()-begin).count();
 if(rows)*rows<<"id,actor,send,admit,first,finish,hit,preempt,computed\n";
 vector<i64> ttft,e2e;
 for(int j=0;j<int(owner.size());j++){
  auto& r=servers[owner[j]]->qs[j];
  assert(r.end>=r.first&&r.first>=r.admit&&r.admit>=r.ts);
  ttft.push_back(r.first-r.ts);e2e.push_back(r.end-r.ts);
  if(rows)*rows<<j<<','<<owner[j]<<','<<r.ts<<','<<r.admit<<','<<r.first<<','
               <<r.end<<','<<r.hits<<','<<r.preempt<<','<<r.computed<<'\n';
 }
 auto p90=[](vector<i64>& v){
  auto it=v.begin()+(v.size()*9-1)/10;
  nth_element(v.begin(),it,v.end());return *it;
 };
 cout<<setprecision(10)<<"{\"cpu_s\":"<<cpu_s<<",\"wall_s\":"<<wall_s
     <<",\"ttft90\":"<<p90(ttft)<<",\"e2e90\":"<<p90(e2e)<<",\"actors\":[";
 for(int i=0;i<count;i++){
  auto& s=*servers[i];
  s.check();
  auto& m=s.m;
  auto& d=s.pool.m;
  if(i)cout<<',';
  cout<<"{\"id\":"<<i;
#define FIELD(object,key) cout<<",\"" #key "\":"<<object.key
  FIELD(m,now);FIELD(m,done);FIELD(m,steps);FIELD(m,evict);FIELD(m,computed);
  FIELD(m,idle_ns);FIELD(m,hits);FIELD(m,redo_tokens);FIELD(m,jumps);FIELD(m,skipped);
  FIELD(d,out);FIELD(d,in);FIELD(d,writes);FIELD(d,drop);FIELD(d,peak_host);
  FIELD(d,space);FIELD(d,sync);FIELD(d,readq);FIELD(d,read);FIELD(d,busy);
  FIELD(d,compute);FIELD(d,overlap);FIELD(d,foreign);
  FIELD(d,updates);FIELD(d,scanned);FIELD(d,peak_records);
#undef FIELD
  cout<<'}';
 }
 cout<<"]}\n";
}

int integer(const char* arg,int lo,int hi){
 int n;auto end=arg+char_traits<char>::length(arg);
 auto r=from_chars(arg,end,n);
 if(r.ec!=errc{}||r.ptr!=end||n<lo||n>hi)throw invalid_argument(arg);
 return n;
}

int index(const string& arg,initializer_list<string> names){
 int i=0;
 for(auto& name:names){if(name==arg)return i;++i;}
 throw invalid_argument(arg);
}

int main_entry(int argc,char** argv){
 if(argc<12||argc>14){
  cerr<<"tier16 INPUT GPU HOST BATCH BUDGET CHUNK GiBps sync|async|prefix|profit "
      <<"one|rr|least|separate page|span|reverse JUMP [ROWS.csv [AUDIT.txt]]\n";
  return 2;
 }
 int gpu=integer(argv[2],1,1000000000),host=integer(argv[3],0,1000000000);
 int batch=integer(argv[4],1,MaxBatch),budget=integer(argv[5],batch,65536);
 int chunk=integer(argv[6],0,65536);
 i64 bw=i64(integer(argv[7],1,1000000))<<30;
 i64 delta=((i64(2)<<20)*1000000000+bw-1)/bw;
 Options opt{host,delta,Policy(index(argv[8],{"sync","async","prefix","profit"})),
                         Route(index(argv[9],{"one","rr","least","separate"}))};
 auto track=Track(index(argv[10],{"page","span","reverse"}));
 Conf cfg{1,gpu,batch,budget,0,0,1,0};
 cfg.chunk=chunk?chunk:INT_MAX;
 cfg.suppress=cfg.jump=integer(argv[11],0,1);
 if(argc==14&&cfg.jump)throw invalid_argument("use JUMP=0 for full event output");
 ofstream rows,trace;
 auto open=[&](ofstream& f,int n)->ostream*{
  if(argc<=n)return nullptr;
  f.exceptions(ios::badbit|ios::failbit);f.open(argv[n]);return &f;
 };
 auto* results=open(rows,12);
 auto* audit=open(trace,13);
 string file=argv[1];
 bool apc=false;
 if(file.ends_with(".kvt")){
  ifstream f(file,ios::binary);
  int flags;f.seekg(4);
  if(!f.read((char*)&flags,sizeof flags))throw runtime_error("missing KVT header");
  apc=flags;
 }
 Input input(file,apc,true);
 for(auto& r:input.rows)r.eager=r.shared=0;
 if(track==Page)run<Page>(input,cfg,opt,results,audit);
 if(track==Span)run<Span>(input,cfg,opt,results,audit);
 if(track==Reverse)run<Reverse>(input,cfg,opt,results,audit);
 return 0;
}
} // namespace tier16
int main(int argc,char** argv){return tier16::main_entry(argc,argv);}
