#pragma once
#include "writer23.hpp"
#include "f23_clock.hpp"
#ifdef SF_GRID23
#include "interval23.hpp"
#endif
namespace sfj1 {
struct Config {
 bool buffer23=false,span23=false;
 sf23::StepClock clock;
 int n,cap,batch,budget,route,override_id,target,page_bytes;
 i64 ns_per_page,setup;
 bool shared;
 int threshold;
 int estimate;
 i64 quote_ns=0,quote_time=-1;
 int quote_id=-1;
 bool recycle;
 i64 feedback_ns=-1;
 bool batch_alias=false;
 bool parents=false,frozen=false;
};

struct Gate {
 i64 ready=0,delay=0;
 int pending=0,critical=-1,failed=-1;
 void update(i64 time,int parent,i64 gap){
  if(time>ready||(time==ready&&(critical<0||parent<critical))){
   ready=time;critical=parent;delay=gap;
  }
 }
};

struct Job : Req {
 int worker=-1,extra=0;
 i64 remote=0,private_tokens=0;
 bool stop=false,fetched=false;
 string status;
};

struct Report {
 i64 step_end,received;
 int free,done;
 vector<pair<int,bool>> changes;
};

struct Replica {
 struct Promise { int producer; vector<int> consumers; };
 map<int,Promise> offers;
 Pool pool;
 int unfinished=0;
 deque<int> waiting;
 vector<int> active,issued;
 vector<pair<int,bool>> origin; // most recent publisher of a physical page
 map<Node*,int> private_owner;
 i64 busy_until=-1;
 int fetching=-1;
 // Dispatch sees the latest delivered step, plus its own later sends.
 deque<Report> pending;
 vector<int> dirty;
 vector<unsigned char> visible;
 int outstanding=0,reported_free=0;
 i64 step_end=-1,received=-1;
 Replica(const Input& a,int pages):pool(pages,a),origin(pool.nodes.size()){}
 pair<int,bool>& source(Node* p){return origin[p-pool.nodes.data()];}
};

struct Copy {
 int id,src,dst,local,end;
 i64 start;
 vector<Node*> pins;
 Req dst_prefix;
};

struct Engine {
 const Input& input;
 Config cfg;
 filesystem::path root;
 Online20 router;
 sf23::Link link;
 vector<Job> jobs;
 vector<unique_ptr<Replica>> workers;
 map<i64,Copy> moving;
 ofstream repriced,events,views,batches,copies,slices,requests,quotes,feedback;
 i64 now=0,seq=0,transfers=0;
 long double paid_bytes=0;
 int arrivals=0,finished=0;
 bool overridden=false;
 vector<Gate> gates;
 set<pair<i64,int>> calendar;

 void start_tree(const vector<i64>& frozen){
  gates.resize(jobs.size());
  for(int i=0;i<input.count();++i){
   auto& a=input.rows[i];
   jobs[i].id=i;
   auto& g=gates[i];
   g.ready=a.ts;g.pending=a.incoming;
   if(cfg.frozen)calendar.emplace(frozen.at(i),i);
   else if(!g.pending)calendar.emplace(a.ts,i);
  }
 }
 void successors(int parent,bool ok){
  if(ok){
   for(auto e:input.rows[parent].after){
    auto& child=jobs[e.id];
    if(child.end>=0||child.stop)continue;
    auto& g=gates[e.id];
    i64 ready=time_after(now,e.delay);
    g.update(ready,parent,e.delay);
    event("parent_done",e.id,-1,parent,ready);
    if(!--g.pending)calendar.emplace(g.ready,e.id);
   }
   return;
  }
  // A failed prerequisite cuts off the whole branch. No recursive call stack.
  vector<int> lost{parent};
  for(size_t j=0;j<lost.size();++j){
   int p=lost[j];
   for(auto e:input.rows[p].after){
    auto& child=jobs[e.id];
    if(child.end>=0||child.stop)continue;
    child.end=now;child.status="blocked_parent";
    gates[e.id].failed=p;
    ++finished;event("blocked_parent",e.id,-1,p);
    lost.push_back(e.id);
   }
  }
 }
 void write_arrivals(){
  // Frozen arrivals deliberately do not wait. Compute the counterfactual barriers
  // only after drain, so these diagnostics cannot change any placement.
  if(cfg.frozen){
   for(int i=0;i<input.count();++i)for(auto e:input.rows[i].after){
    auto& g=gates[e.id];
    if(jobs[i].status!="ok")g.failed=i;
    else g.update(time_after(jobs[i].end,e.delay),i,e.delay);
   }
  }
  ofstream f;
  open(f,"arrivals","id,tree,floor_ns,arrival_ns,critical_parent,delay_ns,status,required_ns,early_by_ns,failed_parent");
  for(auto& j:jobs){
   auto& a=input.rows[j.id];auto& g=gates[j.id];
   i64 required=(g.failed>=0||j.ts<0)?-1:g.ready;
   f<<j.id<<','<<a.tree<<','<<a.ts<<','<<j.ts<<','<<(required<0?-1:g.critical)
    <<','<<(required<0?0:g.delay)<<','<<j.status
    <<','<<required<<','<<(required<0?-1:max(i64(0),required-j.ts))<<','<<g.failed<<'\n';
  }
  f.close();
 }

 void open(ofstream& stream,const string& name,const char* heading){
  stream.exceptions(ios::failbit|ios::badbit);
  stream.open(root/(name+".csv"));
  stream<<heading<<'\n'<<setprecision(20);
 }
 Engine(const Input& a,Config c,filesystem::path out):
     input(a),cfg(c),root(out),link(c.page_bytes,c.ns_per_page,c.setup,c.shared),jobs(a.count()){
  for(int w=0;w<c.n;++w)workers.emplace_back(make_unique<Replica>(a,c.cap));
  router.replace=c.override_id;router.target=c.target;
  router.event_path="-"; // J1 emits the event stream at execution, not retrospectively.
  router.decision_path=(root/"decisions.csv").string();
  router.start(a.count(),c.n);
  open(events,"events","event_id,time_ns,kind,id,instance,cause,amount,free_pages");
  open(views,"views","dispatch_id,id,time_ns,instance,unfinished,visible_prefix_pages,free_pages,route");
  open(batches,"batches","instance,start_ns,end_ns,tokens,decode,context,pairs,batch");
  open(copies,"transfers","transfer_id,id,source,target,start_ns,end_ns,local_pages,pages,bytes,paid_bytes,status");
  open(slices,"slices","transfer_id,source,target,start_ns,end_ns,served_bytes,remaining_bytes,contenders");
  open(requests,"requests","id,attempt,instance,arrival_ns,dispatch_ns,admit_ns,first_ns,finish_ns,ttft_ns,status,hit_tokens,computed,preemptions,remote_tokens,generated,private_tokens");
  if(cfg.quote_ns) open(repriced,"repriced","time_ns,id,source,target,inflight,physical_ns_per_page,quote_ns_per_page,physical_delay_ns,quote_delay_ns,changed");
  open(quotes,"quotes","time_ns,id,source,target,local_pages,remote_pages,inflight,transfer_ns,saved_ns,action,batch_ns,local_ns,after_copy_ns");
  if(cfg.feedback_ns>=0){
   open(feedback,"feedback","id,instance,dispatch_ns,step_end_ns,received_ns,live_unfinished,live_prefix_pages,live_free_pages");
   for(auto& w:workers){w->reported_free=c.cap;w->visible.resize(a.ids);}
  }
 }
#ifdef SF_GRID23
 Gate23 gate23;
 bool collect23=true,detail23=true;
#endif
 Csv23 event_csv23,batch_csv23;
 i64 ranges23=0,advanced23=0;
 void batch23(int worker,i64 end,int tokens,int db,i64 ctx,i64 pairs,int count){
#ifdef SF_GRID23
  if(!detail23)return;
#endif
  if(cfg.buffer23)batch_csv23.line(batches,worker,now,end,tokens,db,ctx,pairs,count);
  else batches<<worker<<','<<now<<','<<end<<','<<tokens<<','<<db<<','<<ctx<<','<<pairs<<','<<count<<'\n';
 }
 void event(const char* type,int i,int w,i64 cause=-1,i64 amount=0){
#ifdef SF_GRID23
  if(!detail23){++seq;return;}
#endif
  if(cfg.buffer23){
   event_csv23.line(events,seq++,now,type,i,w,cause,amount,w<0?-1:workers[w]->pool.freeN);
   return;
  }
  events<<seq++<<','<<now<<','<<type<<','<<i<<','<<w<<','<<cause<<','<<amount<<','
        <<(w<0?-1:workers[w]->pool.freeN)<<'\n';
 }
 int prefix(int w,int i)const{
  auto& a=input.rows[i];auto& p=workers[w]->pool;
  int h=0,limit=min((a.p-1)/P,int(a.path.size()));
  while(h<limit&&p.keys[a.path[h]].first)++h;
  return h;
 }
 void finish(int i,string status){
  Job& j=jobs[i];int w=j.worker;
  if(j.end>=0)throw logic_error("double retirement");
  j.end=now;j.status=status;
  if(w>=0)--workers[w]->unfinished;
  ++finished;event(status=="ok"?"finish":status.c_str(),i,w,-1,j.out);
  if(cfg.parents)successors(i,status=="ok");
 }
 void receive(Replica& w){
  while(!w.pending.empty()&&w.pending.front().received<=now){
   auto& r=w.pending.front();
   w.outstanding-=r.done;
   for(auto [key,present]:r.changes)w.visible[key]=present;
   w.reported_free=r.free;w.step_end=r.step_end;w.received=r.received;
   w.pending.pop_front();
  }
 }
 void report(Replica& w,int done){
  receive(w);
  Report r{now,time_after(now,cfg.feedback_ns),w.pool.freeN,done,{}};
  for(int key:w.dirty)r.changes.emplace_back(key,w.pool.keys[key].first!=nullptr);
  w.dirty.clear();
  w.pending.push_back(move(r));
 }
 void dispatch(int i){
  auto& r=jobs[i];auto& a=input.rows[i];
  r.id=i;r.ts=gates.empty()?a.ts:now;
  if(r.stop){finish(i,"cancelled");return;}
  for(int k=0;k<cfg.n;k++){
   Replica& w=*workers[k];
   int h=prefix(k,i),load=w.unfinished,free=w.pool.freeN;
   if(cfg.feedback_ns>=0){
    receive(w);
    feedback<<i<<','<<k<<','<<now<<','<<w.step_end<<','<<w.received<<','<<load<<','<<h<<','<<free<<'\n';
    h=0;
    while(h<min((a.p-1)/P,int(a.path.size()))&&w.visible[a.path[h]])++h;
    load=w.outstanding;free=w.reported_free;
   }
   router.workers[k]={load,h};
   views<<router.ordinal<<','<<i<<','<<now<<','<<k<<','<<load<<','<<h<<','<<free<<','<<cfg.route<<'\n';
  }
  int dest=router.choose(i,now,now,a.p,cfg.route);r.worker=dest;
  if(cfg.override_id==i)overridden=true;
  Replica& w=*workers[dest];++w.unfinished;
  if(cfg.feedback_ns>=0)++w.outstanding;
  event("dispatch",i,dest,router.ordinal-1,router.workers[dest].visible_prefix_pages);
  if(pages(a.p)>cfg.cap){finish(i,"capacity");return;}
  w.waiting.push_back(i);
 }
 void publish(Replica& w,Req& r,int i,int pos,bool remote){
  int key=input.rows[i].path[pos];
  w.pool.publish(r,key);
  if(cfg.feedback_ns>=0)w.dirty.push_back(key);
  w.source(r.held.back())={i,remote};
  event(remote?"register":"publish",i,jobs[i].worker,key,pos+1);
  if(cfg.batch_alias){
   auto it=w.offers.find(key);
   if(it!=w.offers.end()&&it->second.producer==i){
    for(int id:it->second.consumers){
     auto& j=jobs[id];
     j.held[pos]=r.held.back();
     ++j.held[pos]->refs;
     j.hits+=P;
     event("batch_hit",id,j.worker,i,key);
    }
    w.offers.erase(it);
   }
  }
 }
 void release(int i,bool preempt=false){
  auto& j=jobs[i];auto& w=*workers[j.worker];int before=w.pool.freeN;
  if(cfg.recycle&&!preempt){
   // KVT1 can elide prompt keys based on future duplicates. Retain ALL
   // complete prompt pages, even when the packed trace has no key for them.
   int keep=min(j.c/P,input.rows[i].p/P);
   int dead=pages(j.c)-keep;
   w.pool.return_unhashed(dead);
   j.c=keep*P;
   if(dead)event("recycle",i,j.worker,-1,dead);
  }
  w.pool.release(j,true);
  if(j.tail.span)w.private_owner[&j.tail]=i;
  event("release",i,j.worker,-1,w.pool.freeN-before);
 }
 void reserve(int i,int count){
  int k=jobs[i].worker;auto& w=*workers[k];auto& pool=w.pool;
  int n=count-pool.unhashed;
  for(Node* b=pool.head.next;n>0;b=b->next){
   if(b==&pool.head)throw logic_error("invalid page reservation");
   if(b->key>=0){
    if(cfg.feedback_ns>=0)w.dirty.push_back(b->key);
    event("evict",i,k,w.source(b).first,b->key);
   }
   else{
    event("private_evict",i,k,w.private_owner.at(b),min(n,b->span));
    if(n>=b->span)w.private_owner.erase(b);
   }
   n-=b->span;
  }
  pool.consume(count);
 }
 i64 prefill(int p,int cursor)const{
  i64 left=p-cursor;
  if(!left)return 0;
  i64 batches=1+(left-1)/cfg.budget;
  return 5000000*batches+40000*left+left*(2*p-left+1)/2;
 }
 // Destination space and source leases are held from submission through retirement.
 bool fetch(int i,int h,int room,i64 occupied){
  auto& j=jobs[i];int dst=j.worker;
  if(!link.enabled()||j.fetched||j.preempt)return false;
  int src=-1,end=h;
  for(int s=0;s<cfg.n;++s){
   int n=prefix(s,i);
   if(n>end){end=n;src=s;}
  }
#ifdef SF_GRID23
  if(collect23)gate23.observe(cfg.threshold,i,src,dst,h,end,now);
#endif
  if(end-h<cfg.threshold)return false;
  auto& a=input.rows[i];auto& to=*workers[dst];auto& from=*workers[src];
  if(cfg.estimate){
   i64 bytes=i64(end-h)*cfg.page_bytes;
   i64 physical=link.estimate(now,bytes);
   bool selected=cfg.quote_ns && (cfg.quote_id<0 || (cfg.quote_id==i && cfg.quote_time==now));
   i64 ns=selected?link.quote_at(now,bytes,cfg.quote_ns):physical;
   i64 barrier=cfg.estimate==2?occupied:0;
   i64 local=prefill(a.p,h*P);
   if(barrier){
    i64 grant=min(room,a.p-h*P);
    local=barrier+40000*grant+grant*(2*h*P+grant+1)/2+prefill(a.p,h*P+int(grant));
   }
   i64 remote=prefill(a.p,end*P),saving=local-remote;
   bool move=saving>max(ns,barrier);
   if(selected)repriced<<now<<','<<i<<','<<src<<','<<dst<<','<<link.size()<<','<<cfg.ns_per_page<<','
       <<cfg.quote_ns<<','<<physical<<','<<ns<<','<<(move!=(saving>max(physical,barrier)))<<'\n';
   quotes<<now<<','<<i<<','<<src<<','<<dst<<','<<h<<','<<end<<','<<link.size()<<','
         <<ns<<','<<saving<<','<<(move?"copy":"local")<<','<<barrier<<','<<local<<','<<remote<<'\n';
   if(!move)return false;
  }
  auto& m=moving[i];m.id=i;m.src=src;m.dst=dst;m.local=h;m.end=end;m.start=now;
  to.pool.adopt(a,m.dst_prefix,h);
  reserve(i,end-h);
  for(int k=h;k<end;++k){
   Node* p=from.pool.keys[a.path[k]].first;
   if(!p->refs++){from.pool.unlink(p);--from.pool.freeN;}
   m.pins.push_back(p);
  }
  link.submit(now,i,src,dst,i64(end-h)*cfg.page_bytes);
  ++transfers;to.fetching=i;j.fetched=true;
  event("pin",i,src,i,end-h);event("receive_reserve",i,dst,src,end-h);
  return true;
 }
 void deliver(int i,bool complete){
  Copy& m=moving.at(i);Replica& dst=*workers[m.dst];Replica& src=*workers[m.src];
  int n=m.end-m.local;i64 bytes=i64(n)*cfg.page_bytes;
  long double paid=complete?bytes:link.cancel(now,i);
  paid_bytes+=paid;
  bool drop=jobs[i].stop;
  if(drop)dst.pool.return_unhashed(n);
  else{
   for(int k=m.local;k<m.end;++k)publish(dst,m.dst_prefix,i,k,true);
   m.dst_prefix.c=m.end*P;
  }
  dst.pool.release(m.dst_prefix,true);
  for(auto it=m.pins.rbegin();it!=m.pins.rend();++it)
   if(!--(*it)->refs)src.pool.append(*it);
  dst.fetching=-1;
  event("unpin",i,m.src,i,n);event(drop?"discard":"received",i,m.dst,m.src,n);
  copies<<i<<','<<i<<','<<m.src<<','<<m.dst<<','<<m.start<<','<<now<<','<<m.local<<','<<n
        <<','<<bytes<<','<<paid<<','<<(drop?"cancelled":"ok")<<'\n';
  moving.erase(i);
 }
 void cancel(int i){
  Job& j=jobs[i];int k=j.worker;
  if(j.end>=0)return;
  if(k<0){
   if(cfg.parents){
    calendar.erase({gates[i].ready,i});
    finish(i,"cancelled");
   }
   return;
  }
  Replica& w=*workers[k];
  if(j.grant)return; // issued compute still owns the pages
  if(w.fetching==i)deliver(i,false);
  if(erase(w.active,i))release(i);
  else{
   erase(w.waiting,i);
   if(cfg.recycle&&j.tail.span){
    // Already unpinned when preempted. Move surviving private pages to the front.
    int keep=input.rows[i].p/P-int(input.rows[i].path.size());
    int dead=max(0,j.tail.span-keep);
    if(dead){
     j.tail.span-=dead;
     if(!j.tail.span){w.pool.unlink(&j.tail);w.private_owner.erase(&j.tail);}
     w.pool.unhashed+=dead;
     event("recycle",i,k,-1,dead);
    }
   }
  }
  finish(i,"cancelled");
 }
 void retire(int k){
  auto& w=*workers[k];
  int before=w.unfinished;
  for(int i:w.issued){
   auto& j=jobs[i];auto& a=input.rows[i];
   event("retire",i,k,-1,j.grant);
   if(j.stop){
    w.pool.return_unhashed(j.extra);
    j.grant=0;release(i);finish(i,"cancelled");continue;
   }
   j.c+=j.grant;j.grant=0;
   int end=min(j.c/P,int(a.path.size()));
   for(int t=int(j.held.size());t<end;++t)publish(w,j,i,t,false);
   if(j.c==a.p+j.out){
    if(!j.out){j.first=now;event("first",i,k);}
    ++j.out;
    if(j.out==a.d){release(i);finish(i,"ok");}
   }
  }
  erase_if(w.active,[&](int i){return jobs[i].end>=0;});
  if(!w.offers.empty())throw logic_error("unretired same-batch prefix");
  w.issued.clear();w.busy_until=-1;
  if(cfg.feedback_ns>=0)report(w,before-w.unfinished);
 }
 void launch(int k){
  auto& w=*workers[k];if(w.busy_until>=0)return;
  int room=cfg.budget,db=0;
  i64 ctx=0,pairs=0;
  auto issue=[&](int i,int n){
   auto& j=jobs[i];
   j.grant=n;j.computed+=n;room-=n;
   j.extra=pages(j.c+n)-pages(j.c);
   reserve(i,j.extra);
   if(cfg.batch_alias){
    auto& path=input.rows[i].path;
    int end=min((j.c+n)/P,int(path.size()));
    for(int pos=int(j.held.size());pos<end;++pos)
     w.offers.try_emplace(path[pos],Replica::Promise{i,{}});
   }
   if(n==1&&j.out){++db;ctx+=j.c;}
   else pairs+=i64(n)*(2*j.c+n+1)/2;
   w.issued.push_back(i);
   event("grant",i,k,j.c,n);
  };
  bool lost=false;
  for(size_t p=0;p<w.active.size()&&room;){
   int i=w.active[p];Job& j=jobs[i];auto& a=input.rows[i];
   if(pages(a.p+j.out)>cfg.cap){
    release(i);finish(i,"capacity");w.active.erase(w.active.begin()+p);continue;
   }
   int n=min(room,a.p+j.out-j.c),need=pages(j.c+n)-pages(j.c);
   while(w.pool.freeN<need&&p<w.active.size()){
    int id=w.active.back();w.active.pop_back();
    event("preempt",id,k,i,need);
    release(id,true);++jobs[id].preempt;w.waiting.push_front(id);lost=true;
   }
   if(p>=w.active.size())break;
   issue(i,n);++p;
  }
  if(!lost||w.issued.empty()){
   while(room&&int(w.active.size())<cfg.batch&&!w.waiting.empty()&&w.fetching<0){
    int i=w.waiting.front();auto& j=jobs[i];auto& a=input.rows[i];
    if(pages(a.p+j.out)>cfg.cap){
     w.waiting.pop_front();finish(i,"capacity");continue;
    }
    auto [h,pinned]=w.pool.probe(a,j);
    int cursor=h;
    if(!w.offers.empty()&&!j.tail.span){
     int limit=min((a.p+j.out-1)/P,int(a.path.size()));
     while(cursor<limit){
      int key=a.path[cursor];
      Node* b=w.pool.keys[key].first;
      if(b)pinned+=b->refs>0;
      else if(w.offers.contains(key))++pinned;
      else break;
      ++cursor;
     }
    }
    int need=pages(a.p+j.out)-pinned;
    if(need>w.pool.freeN){event("blocked",i,k,-1,need);break;}
    i64 occupied=w.issued.empty()?0:5000000+40000LL*(cfg.budget-room)+ctx+db+pairs;
    if(fetch(i,h,room,occupied))break;
    w.waiting.pop_front();
    int used=0;
    for(int pos=0;pos<min(h,int(a.path.size()));++pos){
     auto [producer,remote]=w.source(w.pool.keys[a.path[pos]].first);
     if(remote)used+=P;
     event(remote?"remote_hit":"local_hit",i,k,producer,a.path[pos]);
    }
    j.remote+=used;j.hits+=h*P;
    if(j.tail.span){
     event("private_resume",i,k,i,j.tail.span);
     j.private_tokens+=j.tail.span*P;
     w.private_owner.erase(&j.tail);
    }
    w.pool.adopt(a,j,h);w.active.push_back(i);
    // Dependency only. Never publish the grant or credit a hit ahead of its producer.
    for(int pos=h;pos<cursor;++pos){
     int key=a.path[pos];
     Node* b=w.pool.keys[key].first;
     j.held.push_back(b);
     if(b){
      if(!b->refs++){w.pool.unlink(b);--w.pool.freeN;}
      j.hits+=P;event("local_hit",i,k,w.source(b).first,key);
     }else{
      auto& offer=w.offers.at(key);
      offer.consumers.push_back(i);
      event("batch_bind",i,k,offer.producer,key);
     }
     j.c+=P;
    }
    if(j.admit<0)j.admit=now;
    event("admit",i,k,j.preempt,h*P);
    issue(i,min(room,a.p+j.out-j.c));
   }
  }
  if(!w.issued.empty()){
   int tokens=cfg.budget-room;
   i64 duration=cfg.clock.enabled()?cfg.clock.ns(k,tokens,db,ctx,pairs,w.issued.size())
                                  :5000000+40000LL*tokens+ctx+db+pairs;
   w.busy_until=time_after(now,duration);
   batch23(k,w.busy_until,tokens,db,ctx,pairs,w.issued.size());
  }
 }
 void run_ahead23(i64 next_cancel){
  if(!link.empty())return; // each link slice is observable
  int k=-1;
  i64 end=next_cancel;
  if(arrivals<input.count())end=min(end,input.rows[arrivals].ts);
  for(int z=0;z<cfg.n;++z){
   auto& u=*workers[z];
   if(u.busy_until>=0){end=min(end,u.busy_until);continue;}
   if(u.active.empty()&&u.waiting.empty())continue;
   if(k>=0)return; // a blocked actor also has an observable attempt
   k=z;
  }
  if(k<0||end-now<=10000000)return;
  auto& w=*workers[k];
  int b=w.active.size();
  if(!b||b>cfg.budget||(!w.waiting.empty()&&b<cfg.batch&&b<cfg.budget))return;
  int n=P-1;
  i64 ctx=0;
  for(int i:w.active){
   auto& j=jobs[i];auto& a=input.rows[i];
   int phase=j.c%P;
   if(!j.out||j.c+1!=a.p+j.out||!phase||j.stop)return;
   n=min({n,P-1-phase,a.d-j.out-1});
   if(n<2)return;
   ctx+=j.c;
  }
  // Every member stays inside its existing page. No publish, consume,
  // admission, completion, change in membership or counter-visible eviction.
  const i64 dt=5000000+40001LL*b+ctx;
  auto cost=[&](int h){return dt*h+i64(b)*h*(h-1)/2;};
  while(n>=2&&cost(n)>=end-now)--n;
  if(n<2)return;
  ++ranges23;advanced23+=n;
  for(int t=0;t<n;++t){
   for(int i:w.active)event("grant",i,k,jobs[i].c+t,1);
   auto finish=now+dt+i64(t)*b;
   batch23(k,finish,b,b,ctx+i64(t)*b,0,b);
   now=finish;
   for(int i:w.active)event("retire",i,k,-1,1);
  }
  for(int i:w.active){
   auto& j=jobs[i];j.c+=n;j.computed+=n;j.out+=n;j.extra=0;
  }
 }
 void save(){
  event_csv23.flush(events);batch_csv23.flush(batches);
  i64 first=0,hits=0,remote=0,computed=0,preempt=0,done=0,stopped=0,failed=0;
  for(auto& j:jobs){
   auto ttft=j.first<0?-1:j.first-j.ts;
   requests<<j.id<<",0,"<<j.worker<<','<<j.ts<<','<<(j.worker<0?-1:j.ts)<<','<<j.admit<<','
           <<j.first<<','<<j.end<<','<<ttft<<','<<j.status<<','<<j.hits<<','<<j.computed<<','
           <<j.preempt<<','<<j.remote<<','<<j.out<<','<<j.private_tokens<<'\n';
   hits+=j.hits;computed+=j.computed;remote+=j.remote;preempt+=j.preempt;
   first=max(first,ttft);done+=j.status=="ok";stopped+=j.stop;failed+=j.status=="capacity"||j.status=="blocked_parent";
  }
  if(done+stopped+failed!=input.count())throw logic_error("request accounting");
  if(!gates.empty())write_arrivals();
  for(auto& w:workers)if(w->pool.freeN!=cfg.cap||w->unfinished||w->busy_until!=-1||!w->waiting.empty()||!w->active.empty())
    throw logic_error("live replica state at drain");
  if(!moving.empty()||!link.empty())throw logic_error("live transfer at drain");
  if(cfg.override_id>=0&&!overridden)throw invalid_argument("override never dispatched");
  router.close();
  if(feedback.is_open())feedback.close();
  if(cfg.quote_ns)repriced.close();
  for(auto f:{&events,&views,&batches,&copies,&slices,&requests,&quotes})f->close();
  ofstream sum;sum.exceptions(ios::failbit|ios::badbit);sum.open(root/"summary.json");
  sum<<setprecision(20)<<"{\"requests\":"<<jobs.size()<<",\"completed\":"<<done<<",\"failed\":"<<failed
     <<",\"cancelled\":"<<stopped<<",\"drained_ns\":"<<now<<",\"max_ttft_ns\":"<<first
     <<",\"hit_tokens\":"<<hits<<",\"computed\":"<<computed<<",\"remote_tokens\":"<<remote
     <<",\"preemptions\":"<<preempt<<",\"transfers\":"<<transfers<<",\"paid_bytes\":"<<paid_bytes<<"}\n";
  sum.close();
 }
 void run(const vector<pair<i64,int>>& cancels){
  size_t stop=0;
  while(finished<input.count()){
   i64 next=link.next_ns();
   auto offer=[&](i64 t){if(t>=0&&(next<0||t<next))next=t;};
   if(!gates.empty()){
    if(!calendar.empty())offer(calendar.begin()->first);
   }else if(arrivals<input.count())offer(input.rows[arrivals].ts);
   if(stop<cancels.size())offer(cancels[stop].first);
   for(auto& x:workers)offer(x->busy_until);
   if(next<now)throw logic_error("blocked replica with no future event");
   now=next;
   auto ready=link.advance(now);
   for(auto& sl:link.slices())
    slices<<sl.id<<','<<sl.src<<','<<sl.dst<<','<<sl.start_ns<<','<<sl.end_ns<<','<<sl.served_bytes
          <<','<<sl.remaining_bytes<<','<<sl.contenders<<'\n';
   size_t start=stop;
   while(stop<cancels.size()&&cancels[stop].first==now){
    int i=cancels[stop++].second;
    if(jobs[i].end<0){jobs[i].stop=true;event("cancel",i,jobs[i].worker);}
   }
   for(auto id:ready)deliver(id,true);
   for(int w=0;w<cfg.n;++w)if(workers[w]->busy_until==now)retire(w);
   for(;start<stop;++start)cancel(cancels[start].second);
   if(!gates.empty()){
    while(!calendar.empty()&&calendar.begin()->first==now){
     int i=calendar.begin()->second;
     calendar.erase(calendar.begin());
     event(cfg.frozen?"frozen_arrival":"arrival",i,-1,gates[i].critical,input.rows[i].ts);
     dispatch(i);
    }
   }else while(arrivals<input.count()&&input.rows[arrivals].ts==now)dispatch(arrivals++);
   if(cfg.span23)run_ahead23(stop<cancels.size()?cancels[stop].first:INT64_MAX);
   for(int w=0;w<cfg.n;++w)launch(w);
  }
  save();
 }
};
}
