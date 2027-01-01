// Replay measured edge times. This executable receives no observed placements or grants.
#include "kernel.hpp"
#include "online20.hpp"
#include "d23_link.hpp"
#include <set>
#include "j1_23.hpp"

int main(int argc,char** argv) try {
 if(argc!=3) throw invalid_argument("align23 input.kvt new-directory < schedule");
 ios::sync_with_stdio(false);
 cin.exceptions(ios::badbit|ios::failbit);
 sfj1::Config c{};
 c.n=2;c.batch=12;c.budget=384;c.page_bytes=2359296;c.threshold=1;c.shared=true;c.feedback_ns=0;
 int count;
 cin>>c.cap>>c.route>>c.override_id>>c.target>>c.batch_alias>>count;
 Input input(argv[1],true);
 if(!input.count()||!input.size.empty()||(c.cap!=144&&c.cap!=288)||
    (c.route!=0&&c.route!=2&&c.route!=5)||count<2LL*input.count()||
    !((c.override_id==-1&&c.target==-1)||(c.override_id>=0&&c.override_id<input.count()&&c.target>=0&&c.target<c.n)))
  throw invalid_argument("unsupported TP1 geometry, route or intervention");
 for(auto& r:input.rows)
  if(r.p<1||r.d<1||i64(r.p)+r.d>2048||int(r.path.size())>r.p/P)
   throw invalid_argument("requires prompt-only keys and valid context <= 2048");
 filesystem::path root=argv[2];
 if(!filesystem::create_directory(root))throw invalid_argument("use a fresh directory");
 sfj1::Engine e(input,c,root);
 vector<bool> queued(input.count());
 int sent=0,added=0;
 bool running[2]={};
 i64 last[2]={};
 for(int n=0;n<count;++n){
  i64 at,ack;int x;char action;
  cin>>at>>action>>x>>ack;
  if(at<e.now)throw invalid_argument("nonmonotonic edges");
  e.now=at;
  if(action=='s'){
   if(x!=sent||x>=input.count()||at<input.rows.at(x).ts)
    throw invalid_argument("expected stable physical send order, at/after planned arrival");
   ++sent;
   e.dispatch(x);
   auto& queue=e.workers[e.jobs[x].worker]->waiting;
   queue.pop_back(); // In the sender channel until the enqueue edge.
  }else if(action=='q'){
   if(x<0||x>=sent||queued[x])throw invalid_argument("enqueue must follow one send");
   e.workers[e.jobs[x].worker]->waiting.push_back(x);
   queued[x]=true;++added;
  }else{
   auto& w=*e.workers.at(x);
   if(action=='b'&&!running[x]){
    running[x]=true;
    e.launch(x);
    cout<<"b "<<at<<' '<<x<<' '<<w.pool.freeN;
    for(int i:w.issued){
     auto& j=e.jobs[i];
     cout<<' '<<i<<' '<<j.grant<<' '<<j.c<<' '<<j.out;
    }
    cout<<'\n';
   }else if(action=='e'&&running[x]&&ack>=at&&ack>=last[x]){
    running[x]=false;last[x]=ack;
    e.cfg.feedback_ns=ack-at;
    e.retire(x);
    cout<<"e "<<at<<' '<<x<<' '<<w.pool.freeN<<'\n';
   }else throw invalid_argument("expected alternating start/end and ordered reports per replica");
  }
 }
 if(added!=input.count()||running[0]||running[1])throw invalid_argument("incomplete measured schedule");
 for(auto& j:e.jobs)
  cout<<"r "<<j.id<<' '<<j.worker<<' '<<j.hits<<' '<<j.computed<<' '<<j.preempt
      <<' '<<j.first<<' '<<j.end<<'\n';
 e.router.close();
 for(auto f:{&e.views,&e.events,&e.feedback})f->close();
 return 0;
} catch(const exception& ex){cerr<<"align23: "<<ex.what()<<'\n';return 1;}
