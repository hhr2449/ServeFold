// Explicit-retirement replica mode. Shared inputs, leases and route ABI with cluster17.
#define SF_GRID23
#include "kernel.hpp"
#include "online20.hpp"
#include "d23_link.hpp"
#include <set>
#include "j1_23.hpp"

int main(int argc,char** argv) try {
 if(argc!=5&&argc!=6) throw invalid_argument("transfer-grid23 input.kvt new-dir cache|cover|each full|compact [tp1.txt] < parameters");
 ios::sync_with_stdio(false);
 cin.exceptions(ios::failbit|ios::badbit);
 sfj1::Config c;
 c.buffer23=true;
 cin>>c.n>>c.cap>>c.batch>>c.budget>>c.route>>c.override_id>>c.target
    >>c.page_bytes>>c.ns_per_page>>c.setup>>c.shared>>c.threshold>>c.estimate>>c.recycle;
 if(c.n<2||c.n>4||c.cap<1||c.batch<1||c.budget<1||c.threshold<1)
  throw invalid_argument("invalid replica settings");
 if(argc==6){
  if(c.n!=2||c.batch!=12||c.budget!=384||(c.cap!=144&&c.cap!=288)||c.estimate)
   throw invalid_argument("tp1-4090 needs two replicas, B12 Q384, 144 or 288 pages and transfer.policy=always");
  c.clock.load(argv[5]);
 }
 Input input(argv[1],true);
 if(!input.count()||!input.size.empty()) throw invalid_argument("expected a nonempty external trace");
 if(c.override_id>=input.count() || c.target>=c.n) throw invalid_argument("override out of range");
 vector<pair<i64,int>> cancel;
 int k; cin>>k;
 for(int i=0;i<k;++i){
  int id;i64 at;cin>>id>>at;
  if(at<input.rows.at(id).ts)throw invalid_argument("cancellation before arrival");
  cancel.emplace_back(at,id);
 }
 sort(cancel.begin(),cancel.end());
 i64 last=0;
 for(auto& r:input.rows){
  if(c.recycle&&int(r.path.size())>r.p/P)
   throw invalid_argument("recycle requires a trace with prompt-only prefix keys");
  if(r.ts<last||r.p<1||r.d<1||r.p>524288||r.d>524288-r.p)
   throw invalid_argument("unsorted or invalid request");
  if(c.clock.enabled()&&r.p+r.d>2048)
   throw invalid_argument("tp1-4090 needs prompt + output <= 2048");
  last=r.ts;
 }
 filesystem::path dest=argv[2];
 if(!filesystem::create_directory(dest))throw invalid_argument("use a fresh output directory");
 string method=argv[3],detail=argv[4];
 if((method!="each"&&method!="cache"&&method!="cover")||(detail!="full"&&detail!="compact"))
  throw invalid_argument("unknown search or detail mode");
 // Same parse, same buffers, same ordered independent files in all methods.
 int m;cin>>m;
 if(m<1)throw invalid_argument("empty grid");
 int upper=0;
 for(const auto& r:input.rows)
  upper=max(upper,min((r.p-1)/P,int(r.path.size())));
 if(!c.ns_per_page)upper=0;
 ofstream index;
 index.exceptions(ios::failbit|ios::badbit);
 index.open(dest/"index.csv");
 index<<"min_pages,source,lo,hi,checks,fail_id,fail_ns,fail_src,fail_dst,fail_local,fail_end,pass_id,pass_ns,pass_src,pass_dst,pass_local,pass_end\n";
 int leader=-1,prev=0,executions=0;
 sfj1::Gate23 gate;
 for(int i=0;i<m;++i){
  int q;cin>>q;
  if(q<=prev)throw invalid_argument("need increasing positive thresholds");
  prev=q;
  auto path=dest/to_string(q);
  if(leader<0||q>gate.high){
   filesystem::create_directory(path);
   c.threshold=q;
   sfj1::Engine engine(input,c,path);
   engine.collect23=method=="cover";engine.detail23=detail=="full";
   engine.run(cancel);
   gate=engine.gate23;leader=q;++executions;
   if(method!="cover"){
    gate.low=q;
    gate.high=(method=="cache"&&q>upper)?INT_MAX:q;
   }
   if(q<gate.low||q>gate.high)throw logic_error("unbound representative");
  }else{
   filesystem::create_directory(path);
   for(auto& file:filesystem::directory_iterator(dest/to_string(leader)))
    filesystem::copy_file(file.path(),path/file.path().filename());
  }
  index<<q<<','<<leader<<',';gate.write(index);index<<'\n';
 }
 index.close();
 cout<<"{\"executions\":"<<executions<<",\"candidates\":"<<m<<",\"upper\":"<<upper<<"}\n";
 return 0;
} catch(const exception& e){cerr<<"J1: "<<e.what()<<'\n';return 1;}
