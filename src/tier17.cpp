#include "tier17.hpp"
#include "prepare16.hpp"
#include <ctime>
#include <filesystem>

namespace tier17 {
struct Options {
 Route route;
 vector<Instance> specs;
 vector<Link> links;
 explicit Options(const string& path){
  ifstream f(path);
  f.exceptions(ios::badbit|ios::failbit);
  auto read=[&](i64 lo,i64 hi)->i64{
   i64 n;f>>n;
   if(n<lo||n>hi)throw invalid_argument("invalid tier configuration value "+to_string(n));
   return n;
  };
  int count=read(1,65536),groups=read(1,65536);
  route=Route(read(0,2));
  i64 kib=read(1,1048576);
  specs.resize(count);
  for(auto& a:specs){
   a.cap=read(1,1000000000);a.host=read(0,1000000000);
   a.batch=read(1,MaxBatch);a.budget=read(a.batch,65536);a.chunk=read(0,65536);
   a.known=read(0,1);a.link=read(0,groups-1);a.policy=Policy(read(0,2));
  }
  links.resize(groups);
  for(auto& link:links){
   link.setup=read(0,INT64_MAX);link.work=kib*1953125;
   int n=read(1,INT_MAX);
   i64 repeat=read(0,INT64_MAX);
   i64 prev=-1;
   for(int j=0;j<n;j++){
    i64 t=read(0,j?INT64_MAX:0);
    if(t<=prev)throw invalid_argument("rates must have increasing times");
    prev=t;
    i64 units=read(1,1000000)*2048;
    link.rates.push_back({t,units,(link.work+units-1)/units});
   }
   link.repeat(repeat);
  }
  f.exceptions(ios::badbit);
  string extra;if(f>>extra)throw invalid_argument("extra tier configuration fields");
 }
};

// Preserve only arrivals and lengths. Shared paths are not private hits.
Metadata16 load(Input& input,const string& path){
 ifstream f(path,ios::binary);
 f.exceptions(ios::badbit|ios::failbit);
 int h[4];f.read(reinterpret_cast<char*>(h),sizeof h);
 if(h[1]<0||h[1]>1||h[2]<0||h[3]<0)throw invalid_argument("expected KVT1");
 check_pages(h[0],h[2],h[3]);
 if(!flat16(input,path,h[1],true)){
  f.seekg(4LL*h[3],ios::cur);
  f.read(reinterpret_cast<char*>(&input.flat_count),4);
  if(input.flat_count<1)throw invalid_argument("empty KVT1");
  input.resident.resize(input.flat_count);
  for(auto& row:input.resident){
   int attr[3];
   f.read(reinterpret_cast<char*>(&row),16);
   f.read(reinterpret_cast<char*>(attr),12);
   if(attr[0]!=-1||attr[1]||attr[2]<0)throw invalid_argument("tier requires external KVT1");
   f.seekg(4LL*attr[2],ios::cur);
  }
  if(uintmax_t(f.tellg())!=filesystem::file_size(path))throw invalid_argument("inconsistent KVT1 length");
 }
 Metadata16 meta;
 for(auto a:input.resident)meta.accept(a,524288);
 return meta;
}

template<bool Page>
void run(const string& path,const string& config,bool jump,const string& requests,const string& events){
 using Server=Actor<Page>;
 Options opt(config);
 bool audit=events!="-";
 if(audit&&jump)throw invalid_argument("tier events require stepping");
 ofstream trace;
 if(audit){
  trace.exceptions(ios::badbit|ios::failbit);
  trace.open(events);
 }
 Input input;
 auto meta=load(input,path);
 Output17 out;
 out.start(input.count(),requests);
 int count=opt.specs.size();
 vector<unique_ptr<Server>> servers;
 servers.reserve(count);
 auto cpu=clock();
 auto begin=Clock::now();
 for(int i=0;i<count;i++){
  const auto& a=opt.specs[i];
  if(a.cap<pages(meta.longest))throw invalid_argument("sequence larger than tier instance "+to_string(i));
  Conf c{1,a.cap,a.batch,a.budget,0,a.known,120,int(audit)};
  c.chunk=a.chunk?a.chunk:INT_MAX;
  c.suppress=c.jump=jump;
  servers.push_back(make_unique<Server>(input,c,a,opt.links[a.link],i,out,audit?&trace:nullptr));
 }
 // A heap entry means this actor has another dispatch, not necessarily
 // that its last dispatch has delivered. A tied arrival sees deliveries
 // but precedes all dispatches starting at that same timestamp.
 using Event=pair<i64,int>;
 vector<Event> heap;
 heap.reserve(count);
 auto push=[&](int i){
  heap.emplace_back(servers[i]->m.now,i);
  push_heap(heap.begin(),heap.end(),greater<Event>());
 };
 int cursor=0;
 while(cursor<input.count()||!heap.empty()){
  if(cursor<input.count()&&(heap.empty()||input.resident[cursor].ts<=heap.front().first)){
   const auto row=input.resident[cursor];
   int i=0;
   if(opt.route==RoundRobin)i=cursor%count;
   else{
    auto score=[&](int j){
     auto& a=*servers[j];
     return opt.route==Least?a.unfinished(row.ts):a.backlog(row.ts);
    };
    i64 best=score(0);
    for(int j=1;j<count;j++){
     i64 n=score(j);
     if(n<best){best=n;i=j;}
    }
   }
   auto& s=*servers[i];
   if(s.idle()){
    if(s.m.now<row.ts){s.m.idle_ns+=row.ts-s.m.now;s.m.now=row.ts;}
    push(i);
   }
   s.attach(cursor,row);
   if(audit)trace<<"A "<<i<<' '<<row.ts<<' '<<cursor<<'\n';
   ++cursor;
  }else{
   pop_heap(heap.begin(),heap.end(),greater<Event>());
   int i=heap.back().second;heap.pop_back();
   auto& s=*servers[i];
   s.dispatch(cursor<input.count()?input.resident[cursor].ts:-1);
   if(!s.idle())push(i);
  }
 }
 double cpu_s=double(clock()-cpu)/CLOCKS_PER_SEC;
 double wall_s=chrono::duration<double>(Clock::now()-begin).count();
 assert(out.done==input.count()&&out.delivered==meta.outputs);
 Footprint bytes;bytes.inspect(input);
 bytes.input+=capacity_bytes(opt.specs);
 bytes.calendar=capacity_bytes(heap);
 bytes.ranks=out.ttft.bytes()+out.e2e.bytes();
 Conf report{};
 report.source_bytes=filesystem::file_size(path);
 report.auxiliary_bytes=filesystem::file_size(config);
 if(out.file.is_open()){
  out.file.close();bytes.output+=filesystem::file_size(requests);
 }
 if(audit){
  trace.close();bytes.output+=filesystem::file_size(events);
 }
 auto& o=audit?cerr:cout;
 o<<setprecision(10)<<"{\"cpu_s\":"<<cpu_s<<",\"wall_s\":"<<wall_s
  <<",\"requests\":"<<out.done<<",\"output_tokens\":"<<out.delivered
  <<",\"last_finish_ns\":"<<out.finish<<",\"finish_ns\":"<<out.finish-meta.first
  <<",\"drain_ns\":"<<out.finish-meta.last<<",\"p90_ttft_ns\":"<<out.ttft.prune()
  <<",\"p90_e2e_ns\":"<<out.e2e.prune()<<",\"instances\":[";
 for(int i=0;i<count;i++){
  auto& s=*servers[i];s.check();
  const auto& m=s.m;const auto& d=s.pool.d;
  Footprint local;local.runtime(s);
  bytes.state+=local.state;bytes.request_index+=local.request_index+s.tape.peak;
  bytes.cache+=local.cache;bytes.work+=local.work;
  if(i)o<<',';
  o<<"{\"id\":"<<i<<",\"state_slots\":"<<s.qs.size()
   <<",\"tape_peak_bytes\":"<<s.tape.peak<<",\"peak_backlog\":"<<s.peak_backlog;
#define FIELD(object,key) o<<",\"" #key "\":"<<object.key
  FIELD(m,now);FIELD(m,done);FIELD(m,steps);FIELD(m,evict);FIELD(m,computed);
  FIELD(m,idle_ns);FIELD(m,hits);FIELD(m,redo_tokens);FIELD(m,jumps);FIELD(m,skipped);
  FIELD(d,out_pages);FIELD(d,in_pages);FIELD(d,writes);FIELD(d,drop_pages);FIELD(d,peak_host);
  FIELD(d,space_ns);FIELD(d,sync_ns);FIELD(d,read_queue_ns);FIELD(d,read_ns);
  FIELD(d,compute_ns);FIELD(d,busy_ns);FIELD(d,foreign_ns);FIELD(d,pending_compute_ns);FIELD(d,overlap_ns);
  FIELD(d,updates);FIELD(d,peak_records);
#undef FIELD
  o<<'}';
 }
 o<<"],\"links\":[";
 for(size_t i=0;i<opt.links.size();i++){
  const auto& l=opt.links[i];
  bytes.input+=capacity_bytes(l.rates);
  if(i)o<<',';
  o<<"{\"id\":"<<i<<",\"busy_ns\":"<<l.busy<<",\"commands\":"<<l.commands
   <<",\"tail_ns\":"<<l.tail<<'}';
 }
 o<<']';
 bytes.report(o,report,sizeof(opt)+capacity_bytes(opt.links)+sizeof(out)+sizeof(servers)
      +capacity_bytes(servers)+servers.size()*sizeof(Server)+sizeof(heap));
 o<<"}\n";
}

} // namespace tier17

int main(int argc,char** argv){
 try{
  if(argc!=7||(string(argv[3])!="span"&&string(argv[3])!="page")||
     (string(argv[4])!="0"&&string(argv[4])!="1"))
   throw invalid_argument("servefold-tier INPUT.kvt CONFIG.txt span|page JUMP REQUESTS|- EVENTS|-");
  auto run=string(argv[3])=="page"?tier17::run<true>:tier17::run<false>;
  run(argv[1],argv[2],string(argv[4])=="1",argv[5],argv[6]);
 }catch(const exception& e){
  cerr<<e.what()<<'\n';return 2;
 }
}
