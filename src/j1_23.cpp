// Explicit-retirement replica mode. Shared inputs, leases and route ABI with cluster17.
#include "kernel.hpp"
#include "online20.hpp"
#include "d23_link.hpp"
#include <set>
#include "j1_23.hpp"

int main(int argc,char** argv) try {
 int price_arg=argc>=7 && string_view(argv[argc-4])=="--quote"?argc-4:0;
 if(price_arg)argc=price_arg;
 bool parents=argc>3&&string_view(argv[argc-1])=="--parents";
 bool frozen=argc>3&&string_view(argv[argc-1])=="--frozen";
 if(parents||frozen)--argc;
 bool alias=argc>3&&string_view(argv[argc-1])=="--batch-alias";
 if(alias)--argc;
 if(argc<3||argc>6) throw invalid_argument("j1_23 input.kvt new-output-dir [tp1.txt|- [feedback_ns]] [buffer|span|combined] [--batch-alias] < parameters");
 ios::sync_with_stdio(false);
 cin.exceptions(ios::failbit|ios::badbit);
 sfj1::Config c;
 c.batch_alias=alias;
 c.parents=parents;c.frozen=frozen;
 cin>>c.n>>c.cap>>c.batch>>c.budget>>c.route>>c.override_id>>c.target
    >>c.page_bytes>>c.ns_per_page>>c.setup>>c.shared>>c.threshold>>c.estimate>>c.recycle;
 if(c.n<2||c.n>4||c.cap<1||c.batch<1||c.budget<1||c.threshold<1)
  throw invalid_argument("invalid replica settings");
 if(argc>=4){
  string_view mode=argv[argc-1];
  if(mode=="buffer"||mode=="span"||mode=="combined"){
   c.buffer23=mode!="span"; c.span23=mode!="buffer";
   --argc;
  }
 }
 if(argc>5)throw invalid_argument("unknown J1 advance mode");
 if(c.span23&&(c.batch_alias||argc>3))
  throw invalid_argument("J1 spans require the position clock without feedback or batch_alias");
 if(argc>=4&&string_view(argv[3])!="-"){
  if(c.n!=2||c.batch!=12||c.budget!=384||(c.cap!=144&&c.cap!=288)||c.estimate)
   throw invalid_argument("tp1-4090 needs two replicas, B12 Q384, 144 or 288 pages and transfer.policy=always");
  c.clock.load(argv[3]);
 }
 Input input(argv[1],true);
 if(!input.count()||((parents||frozen)==input.size.empty()))
  throw invalid_argument("tree inputs require --parents or --frozen; external inputs use the original mode");
 if((parents||frozen)&&(c.span23||c.clock.enabled()||argc==5||price_arg||c.recycle))
  throw invalid_argument("tree mode expects position, native cache, immediate feedback and reference or buffer");
 if(price_arg){
  c.quote_ns=stoll(argv[price_arg+1]);c.quote_id=stoi(argv[price_arg+2]);c.quote_time=stoll(argv[price_arg+3]);
  if(c.quote_ns<1 || c.ns_per_page<1 || !c.estimate || c.quote_id>=input.count() ||
     !((c.quote_id==-1 && c.quote_time==-1)||(c.quote_id>=0 && c.quote_time>=0)))
   throw invalid_argument("invalid transfer quote");
 }
 if(c.override_id>=input.count() || c.target>=c.n) throw invalid_argument("override out of range");
 vector<pair<i64,int>> cancel;
 int k; cin>>k;
 if(frozen&&k)throw invalid_argument("frozen control requires no cancellation");
 if(c.batch_alias&&(c.ns_per_page||k))
  throw invalid_argument("batch_alias requires no transfer or cancellation");
 if(argc==5){
  string_view lag=argv[4];
  auto [last,ec]=from_chars(lag.data(),lag.data()+lag.size(),c.feedback_ns);
  if(ec!=errc{}||last!=lag.data()+lag.size()||c.feedback_ns<0||c.ns_per_page||k)
   throw invalid_argument("feedback_ns requires nonnegative lag, no transfer or cancellation");
 }
 for(int i=0;i<k;++i){
  int id;i64 at;cin>>id>>at;
  if(at<input.rows.at(id).ts)throw invalid_argument("cancellation before arrival");
  cancel.emplace_back(at,id);
 }
 sort(cancel.begin(),cancel.end());
 vector<i64> times;
 if(frozen)times.resize(input.count());
 i64 last=0;
 for(int i=0;i<input.count();++i){
  auto& r=input.rows[i];
  if(parents||frozen){
   for(auto e:r.after)
    if(e.id<=i||r.tree<0||input.rows.at(e.id).tree!=r.tree||e.delay<0)
     throw invalid_argument("edges must point forward within one tree, with nonnegative delays");
   if(frozen){
    cin>>times[i];
    if(times[i]<r.ts)throw invalid_argument("frozen arrival below external floor");
   }
  }
  if(c.recycle&&int(r.path.size())>r.p/P)
   throw invalid_argument("recycle requires a trace with prompt-only prefix keys");
  if(c.batch_alias&&int(r.path.size())>r.p/P)
   throw invalid_argument("batch_alias requires prompt-only prefix keys");
  if(r.ts<0||(!(parents||frozen)&&r.ts<last)||r.p<1||r.d<1||r.p>524288||r.d>524288-r.p)
   throw invalid_argument("unsorted or invalid request");
  if(c.clock.enabled()&&r.p+r.d>2048)
   throw invalid_argument("tp1-4090 needs prompt + output <= 2048");
  if(c.feedback_ns>=0&&pages(r.p+r.d-1)>c.cap)
   throw invalid_argument("feedback_ns requires each request to fit alone");
  last=r.ts;
 }
 filesystem::path dest=argv[2];
 if(!filesystem::create_directory(dest))throw invalid_argument("use a fresh output directory");
 sfj1::Engine engine(input,c,dest);
 if(parents||frozen)engine.start_tree(times);
 engine.run(cancel);
 if(c.span23)cerr<<"{\"ranges\":"<<engine.ranges23<<",\"advanced\":"<<engine.advanced23<<"}\n";
 return 0;
} catch(const exception& e){cerr<<"J1: "<<e.what()<<'\n';return 1;}
