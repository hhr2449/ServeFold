#pragma once
#include "pd_evict20.h"
#ifndef _WIN32
#include <dlfcn.h>
#endif
#include <unordered_set>

namespace pd17 {

// The host path runs only at explicit event boundaries. A command owns all
// of its source and destination pages until retirement. PD, write and read
// each have one queue per configured physical link, never independent clocks
// on a shared link.
struct Host20 {
 enum Kind { PD, Write, Read };
 struct Stats {i64 commands=0,pages=0,wait=0,busy=0;};
 struct Command {
  Kind kind;
  int id,key,pages;
  i64 serial,start,end,cause;
 };
 struct Reservation {
  Job* job;
  vector<int> keys;
  int restored=0,remaining=0;
 };
 enum Location { Writing, Idle, Reading };
 struct Slot {
  Location state;
  list<int>::iterator age;
 };
 struct Node {int parent=-1,children=0;};
 int cap=0,page_bytes=0;
 bool shared=true;
 ofstream events;
 i64 serial=0,last_event=-1,seq=0,event_id=0,last_inference=-1;
 i64 deferred=0,refetch=0,discard=0,host_evict=0,choices=0;
 int used=0,writing=0,reading=0,peak=0,peak_d=0;
 Stats work[3];
 deque<Command> lanes[2];
 unordered_map<int,Slot> host;
 list<int> lru;
 unordered_map<int,Node> tree;
 unordered_map<int,Reservation> owners;
 unordered_map<int,int> pending;
 void* library=nullptr;
 decltype(&sf_pd_evict20) pick=nullptr;
 ~Host20(){
#ifndef _WIN32
  if(library)dlclose(library);
#endif
 }
 // Read only this small configuration before allocating or loading a plugin.
 void configure(const string& filename){
  ifstream f(filename);
  string mode,path,lib,extra;
  if(!(f>>cap>>page_bytes>>mode)||cap<0||cap>1000000000||page_bytes<1||
     (mode!="shared"&&mode!="separate"))
   throw invalid_argument("host config expects HOST_PAGES PAGE_BYTES shared|separate EVENT_CSV|-");
  shared=mode=="shared";
  getline(f,path);
  auto trim=[](string& x){
   x.erase(x.find_last_not_of(" \r\t")+1);
   x.erase(0,x.find_first_not_of(" \r\t"));
  };
  trim(path);
  if(path.empty())throw invalid_argument("missing host event file");
  getline(f,lib);trim(lib);
  if(f>>extra)throw invalid_argument("extra host configuration fields");
  if(cap==0){
   if(!lib.empty()||path!="-")throw invalid_argument("host=0 requires '-' events and no eviction plugin");
   return;
  }
  if(!lib.empty()){
#ifdef _WIN32
   throw invalid_argument("PD eviction plugin requires Linux or WSL");
#else
   library=dlopen(lib.c_str(),RTLD_NOW|RTLD_LOCAL);
   if(!library)throw invalid_argument(dlerror());
   pick=reinterpret_cast<decltype(pick)>(dlsym(library,"sf_pd_evict20"));
   if(!pick)throw invalid_argument("missing sf_pd_evict20");
#endif
  }
  if(path!="-"){
   events.exceptions(ios::badbit|ios::failbit);
   events.open(path);
   events<<"event_id,time_ns,seq,kind,id,resource_id,amount,unit,cause,cmd_id,key,"
           "d_pinned,d_idle,d_write_locked,host_used,host_write_locked,host_read_locked,host_visible,p_used\n";
  }
 }
 static void require(bool ok,const char* why){
  if(!ok)throw logic_error(string("PD host invariant: ")+why);
 }
 template<class S> i64 emit(S& s,const string& name,int id,const string& res,i64 amt,
                            const char* unit,i64 cause=-1,i64 cmd=-1,int key=-1){
  if(!events.is_open())return -1;
  if(last_event!=s.now){seq=0;last_event=s.now;}
  auto& kv=s.dst[0].kv;
  i64 p=0;
  for(auto& a:s.src)p+=a.used;
  events<<event_id<<','<<s.now<<','<<seq++<<','<<name<<',';
  if(id>=0)events<<id;
  events<<','<<res<<',';
  if(amt>=0)events<<amt;
  events<<','<<unit<<',';
  if(cause>=0)events<<cause;
  events<<',';
  if(cmd>=0)events<<cmd;
  events<<',';
  if(key>=0)events<<key;
  events<<','<<kv.pinned<<','<<kv.kept<<','<<writing<<','<<used<<','<<writing
        <<','<<reading<<','<<used-writing-reading<<','<<p<<'\n';
  return event_id++;
 }
 static string label(Kind k){return k==PD?"pd":k==Write?"write":"read";}
 static string wire(int lane){return lane?"link1":"link0";}
 bool flight()const{return !lanes[0].empty()||!lanes[1].empty();}
 i64 next()const{
  if(lanes[0].empty())return lanes[1].front().end;
  if(lanes[1].empty())return lanes[0].front().end;
  return min(lanes[0].front().end,lanes[1].front().end);
 }
 template<class S>void start(S& s,int lane){
  auto& c=lanes[lane].front();
  require(c.start==s.now,"FIFO start");
  c.cause=emit(s,label(c.kind)+"_start",c.id,wire(lane),i64(c.pages)*page_bytes,
               "bytes",c.cause,c.serial,c.key);
 }
 template<class S>void submit(S& s,Job& j,Kind k,int pages,int key,i64 cause){
  int lane=shared||k==PD?0:1;
  auto& q=lanes[lane];
  i64 at=q.empty()?s.now:q.back().end;
  i64 cost=s.link.setup+s.link.delta*pages;
  i64 end=time_after(at,cost);
  auto& a=work[k];
  a.busy=time_after(a.busy,cost);
  a.pages+=pages;
  a.wait=time_after(a.wait,at-s.now);
  ++a.commands;
  if(k==PD){
   ++s.link.count;
   s.link.copied+=pages;
   s.link.busy+=cost;
   s.link.peak=max(s.link.peak,s.link.count-s.link.updates);
  }
  if(k!=Write){
   if(j.start<0)j.start=at;
   j.ready=max(j.ready,end);
   ++owners.at(j.id).remaining;
  }
  i64 id=serial++;
  i64 e=emit(s,label(k)+"_queue",j.id,wire(lane),i64(pages)*page_bytes,"bytes",cause,id,key);
  q.push_back({k,j.id,key,pages,id,at,end,e});
  if(q.size()==1)start(s,lane);
 }
 // Publish only after every contributing transfer has arrived. All incoming
 // keys are hidden, so even a later duplicate must wait for registration.
 template<class S>void publish(S& s,Job& j){
  int prev=-1;
  for(auto [key,end]:s.path(j.id)){
   if(end>j.hit){
    require(pending.at(key)==j.id,"register owner");
    pending.erase(key);
    require(tree.emplace(key,Node{prev,0}).second,"register twice");
    if(prev!=-1)++tree.at(prev).children;
   }
   prev=key;
  }
  s.commit(j);
  emit(s,"register",j.id,"D0",j.prompt(),"pages");
 }
 template<class S>void advance(S& s){
  // Old commands that tie retire by issue number, before any P completion.
  for(;;){
   int i=-1;
   for(int k=0;k<2;k++)if(!lanes[k].empty()&&lanes[k].front().end==s.now&&
      (i<0||lanes[k].front().serial<lanes[i].front().serial))i=k;
   if(i<0)return;
   auto& q=lanes[i];
   auto c=q.front();
   q.pop_front();
   if(c.kind==Write){
    auto& b=host.at(c.key);
    require(b.state==Writing,"duplicate write");
    b.state=Idle;
    writing-=c.pages;
    lru.push_back(c.key);
    b.age=prev(lru.end());
   }else{
    auto& r=owners.at(c.id);
    if(c.kind==PD){
     auto& p=s.src[r.job->p];
     p.used-=c.pages;
     --p.outstanding;
     ++s.link.visits;++s.link.updates;
    }else{
     for(int key:r.keys){
      require(host.at(key).state==Reading,"read ownership");
      host.erase(key);
     }
     reading-=c.pages;used-=c.pages;
    }
   }
   emit(s,label(c.kind)+"_done",c.id,wire(i),i64(c.pages)*page_bytes,"bytes",c.cause,c.serial,c.key);
   if(c.kind!=Write){
    auto& r=owners.at(c.id);
    if(--r.remaining==0)publish(s,*r.job);
   }
   if(!q.empty())start(s,i);
   auto& d=s.dst[0];
   if(!d.blocked.empty())d.retry=true;
  }
 }
 // Keeps D prefix-closed even for a non-LRU plugin. A referenced key, the
 // incoming request's hits, and ancestors of retained keys are ineligible.
 template<class S>int victim(S& s,Job& j,int hit,int gap){
  auto& kv=s.dst[0].kv;
  unordered_set<int> keep;
  for(auto [key,end]:s.path(j.id)){
   if(end>hit)break;
   keep.insert(key);
  }
  vector<SfPdVictim20> pool;
  for(int key:kv.idle)if(!keep.count(key)&&!tree.at(key).children){
   if(!pick)return key;
   pool.push_back({key,s.in.widths[key]});
   emit(s,"eligible",j.id,"D0",s.in.widths[key],"pages",-1,-1,key);
  }
  require(!pool.empty(),"no idle leaf for capacity deficit");
  SfPdEviction20 view{s.now,j.id,gap,int32_t(pool.size()),pool.data()};
  int chosen=pick(&view);
  ++choices;
  // Validate the key against engine state, not mutable memory loaned to the plugin.
  auto b=kv.active.find(chosen);
  if(b==kv.active.end()||b->second.refs||keep.count(chosen)||tree.at(chosen).children){
   emit(s,"reject",j.id,"D0",-1,"",-1,-1,chosen);
   throw invalid_argument("illegal sf_pd_evict20 key "+to_string(chosen)+
                          " for request "+to_string(j.id));
  }
  return chosen;
 }
 template<class S>bool room(S& s,Job& j,Prefixes::Match m){
  auto& d=s.dst[0];
  auto& kv=d.kv;
  if(j.full()-m.shared>d.cap-kv.pinned){
   emit(s,"pinned_wait",j.id,"D0",j.full()-m.shared-(d.cap-kv.pinned),"pages");
   return false;
  }
  int needed=j.full()-m.pages;
  while(kv.pinned+kv.kept+needed>d.cap){
   int gap=kv.pinned+kv.kept+needed-d.cap;
   int key=victim(s,j,m.pages,gap);
   int n=s.in.widths[key];
   if(n<=cap){
    // No busy eviction. Retry when a lock drops. Host victims are whole runs.
    if(cap-reading-writing<n){
     emit(s,"host_wait",j.id,"H0",n,"pages");
     return false;
    }
    while(used+n>cap){
     int old=lru.front();lru.pop_front();
     require(host.at(old).state==Idle,"evicted a locked host source");
     host.erase(old);used-=s.in.widths[old];
     host_evict+=s.in.widths[old];
     emit(s,"host_evict",j.id,"H0",s.in.widths[old],"pages",-1,-1,old);
    }
   }
   auto& b=kv.active.at(key);
   require(!b.refs,"evicted a busy source");
   kv.idle.erase(b.age);
   kv.active.erase(key);
   kv.kept-=n;
   kv.evicted+=n;
   auto parent=tree.at(key).parent;
   if(parent!=-1)--tree.at(parent).children;
   tree.erase(key);
   if(n>cap){
    discard+=n;
    emit(s,"discard",j.id,"D0",n,"pages",-1,-1,key);
   }else{
    require(host.emplace(key,Slot{Writing,{}}).second,"duplicate residency");
    writing+=n;used+=n;peak=max(peak,used);
    auto e=emit(s,"spill_lock",j.id,"D0",n,"pages",-1,-1,key);
    submit(s,j,Write,n,key,e);
   }
  }
  if(kv.pinned+kv.kept+writing+needed>d.cap){
   emit(s,"write_wait",j.id,"D0",kv.pinned+kv.kept+writing+needed-d.cap,"pages");
   return false;
  }
  return true;
 }
 template<class S>bool admit(S& s,Job& j){
  auto& d=s.dst[0];
  auto& path=s.path(j.id);
  auto m=d.kv.lookup(path);
  for(auto [key,end]:path)if(end>m.pages){
   auto h=host.find(key);
   if(pending.count(key)||(h!=host.end()&&h->second.state==Writing)){
    ++deferred;
    emit(s,"key_wait",j.id,"D0",s.in.widths[key],"pages",-1,-1,key);
    return false;
   }
  }
  if(!room(s,j,m))return false;
  auto& r=owners.emplace(j.id,Reservation{&j,{}}).first->second;
  for(auto [key,end]:path)if(end>m.pages){
   pending.emplace(key,j.id);
   auto h=host.find(key);
   if(h==host.end())continue;
   auto& b=h->second;
   require(b.state==Idle,"host read before write commit");
   lru.erase(b.age);
   b.state=Reading;
   r.keys.push_back(key);
   r.restored+=s.in.widths[key];
  }
  reading+=r.restored;
  d.blocked.pop_front();
  d.kv.reserve(path,s.in.widths,m,j.full(),d.cap);
  peak_d=max(peak_d,d.kv.pinned+d.kv.kept+writing);
  j.reserve=s.now;j.hit=m.pages;
  s.hits+=m.pages;s.delayed+=s.now>j.first;
  auto& p=s.src[j.p];
  p.used-=m.pages+r.restored;
  int pd=j.prompt()-m.pages-r.restored;
  if(!pd)--p.outstanding;
  auto e=emit(s,"reserve",j.id,"D0",j.full()-m.shared,"pages");
  if(m.pages)emit(s,"hit",j.id,"D0",m.pages,"pages",e);
  if(pd)submit(s,j,PD,pd,-1,e);
  if(r.restored){
   refetch+=r.restored;
   for(int key:r.keys)emit(s,"restore_lock",j.id,"H0",s.in.widths[key],"pages",e,-1,key);
   submit(s,j,Read,r.restored,-1,e);
  }
  if(!r.remaining)j.start=j.ready=s.now;
  s.log('R',j.id,m.pages,j.start,j.ready);
  if(!r.remaining)publish(s,j);
  return true;
 }
 template<class S>void reserve(S& s){
  auto& d=s.dst[0];
  d.retry=false;
  while(!d.blocked.empty()){
   ++d.probes;
   if(!admit(s,*d.blocked.front()))break;
  }
 }
 template<class S>void finish(S& s,const Job& j){
  last_inference=s.now;
  int h=j.d<0?0:owners.at(j.id).restored;
  if(s.rows.is_open())s.rows<<','<<h<<','<<(j.d<0?0:j.prompt()-j.hit-h);
  if(j.d>=0)owners.erase(j.id);
  emit(s,"finish",j.id,j.d<0?"P"+to_string(j.p):"D0",j.a.d,"tokens");
 }
 // Reconstruct allocations from their owners when detailed events are
 // requested. Reject accounting drift even in builds compiled with NDEBUG.
 template<class S>void audit(S& s){
  auto& d=s.dst[0];
  auto& kv=d.kv;
  require(writing>=0&&reading>=0&&used>=writing+reading&&used<=cap,"host bounds");
  require(kv.pinned>=0&&kv.kept>=0&&kv.pinned+kv.kept+writing<=d.cap,"D bounds");
  if(!events.is_open())return;
  auto& widths=s.in.widths;
  int w=0,r=0,v=0;
  for(auto& [k,b]:host){
   require(!kv.active.count(k),"host and D simultaneously visible");
   (b.state==Writing?w:b.state==Reading?r:v)+=widths[k];
  }
  require(w==writing&&r==reading&&v+w+r==used,"host page owners");
  vector<int> src(s.src.size());
  for(size_t i=0;i<s.src.size();i++)for(auto j:s.src[i].active)src[i]+=j->prompt();
  for(auto j:d.blocked)src[j->p]+=j->prompt();
  for(auto& q:lanes)for(auto& c:q)if(c.kind==PD)src[owners.at(c.id).job->p]+=c.pages;
  for(size_t i=0;i<src.size();i++)
   require(src[i]==s.src[i].used&&src[i]>=0&&src[i]<=s.src[i].cap,"P source owners");
  int pinned=0,idle=0;
  unordered_map<int,int> refs;
  for(auto& [id,o]:owners){
   auto& j=*o.job;
   int shared=0;
   for(auto [key,end]:s.path(id)){
    if(o.remaining&&end>j.hit)require(pending.at(key)==id,"unpublished ownership");
    else {++refs[key];shared=end;}
   }
   pinned+=j.full()-shared;
  }
  for(auto& [k,b]:kv.active){
   require(b.refs==refs[k],"D reference count");
   (b.refs?pinned:idle)+=widths[k];
  }
  require(pinned==kv.pinned&&idle==kv.kept&&tree.size()==kv.active.size(),"D page owners");
 }
 template<class S>void close(S& s){
  audit(s);
  require(!writing&&!reading&&!flight()&&pending.empty()&&owners.empty(),"undrained transfers");
  if(events.is_open())events.close();
 }
 void report(ostream& out,i64 now)const{
  out<<",\"host\":{\"mode\":\""<<(shared?"shared":"separate")<<"\",\"capacity_pages\":"<<cap
     <<",\"page_bytes\":"<<page_bytes<<",\"peak_pages\":"<<peak<<",\"peak_d_physical_pages\":"<<peak_d
     <<",\"visible_pages\":"<<used<<",\"locked_pages\":"<<writing+reading
     <<",\"restored_pages\":"<<refetch<<",\"discarded_pages\":"<<discard<<",\"evicted_pages\":"<<host_evict
     <<",\"key_wait_probes\":"<<deferred<<",\"plugin_calls\":"<<choices
     <<",\"last_inference_ns\":"<<last_inference<<",\"drained_at_ns\":"<<now;
  for(Kind k:{PD,Write,Read}){
   auto& x=work[k];
   out<<",\""<<label(k)<<"\":{\"commands\":"<<x.commands<<",\"pages\":"<<x.pages
      <<",\"bytes\":"<<time_after(0,WideTime(x.pages)*page_bytes)
      <<",\"busy_ns\":"<<x.busy<<",\"wait_ns\":"<<x.wait<<'}';
  }
  out<<'}';
 }
};
} // namespace pd17
