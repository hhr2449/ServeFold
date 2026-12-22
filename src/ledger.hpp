#pragma once
// Diagnostics only, one process per observation. "at" is the sequence of
// cache operations. "step" counts completed logical scheduler rounds.
// Holder sets are exact masks of live lease slots (batch limit 64).
#ifdef LINEAGE
#include <bit>
#include <cstdlib>
struct Ledger {
 enum Category {live, covered, frontier, same, adjacent, interleaved, copies, classes};
 struct Life {
  int serial,slot,group,offset,who,lease,from;
  const char* reason;
  i64 born,clock,dead=0,closed=0,lost=0,again=0,old=0,required=0;
  i64 hits[classes]={},fails[classes]={};
  i64 reads=0,post=0,postold=0,bridge=0,explicit_right=0,gap=0;
  i64 rewalk=0,writes=0,release=0,fragment=0;
  bool diff=false;
 };
 struct Piece {int start=0,id=0;uint64_t held=0,begun=0;i64 idle=0;};
 struct Visit {int id,type;bool bridge,explicit_right;};
 vector<Piece> meta;
 vector<Life> history;
 vector<Visit> pending;
 vector<int> dirty;
 vector<int> owner;
 vector<i64> exit_at{0};
 ofstream events;
 i64 step=0,at=0,success=0,failures=0,hit_records=0,pub_records=0,commit_calls=0;
 i64 repass=0,pub_search=0,rel_nodes=0,chase=0,slid=0,retired=0;
 int who=-1,lease=0,actor=-1;
 const char* why="unknown";
 void init(int groups,int n){
  meta.resize(groups);owner.resize(n);
  events.exceptions(ios::failbit|ios::badbit);
  events.open(getenv("KV6_RANGES"),ios::binary);
 }
 // Externally compare the entire ordered stream of (operation,request,
 // begin,end). Counts are measured from actual writes to each executor.
 void commit(int kind,int req,int lo,int hi,i64 added){
  int row[4]={kind,req,lo,hi};
  events.write((const char*)row,sizeof row);
  if(kind)pub_records+=added;
  else hit_records+=added;
  ++commit_calls;
 }
 void begin(const Req* r,const char* reason){
  ++at;who=r?r->id:-1;actor=r?r->slot:-1;why=reason;
  lease=r?owner[who]:0;
 }
 void open(const Req& r){
  assert(r.slot>=0&&r.slot<64);
  owner[r.id]=exit_at.size();exit_at.push_back(0);
  begin(&r,"adopt");
 }
 void close(){exit_at[lease]=at;}
 void born(int k,int g,int off,int from,const char* reason){
  int id=history.size()+1;
  meta[k].id=id;meta[k].start=off;
  history.push_back({id,k,g,off,who,lease,from,reason,at,step});
  dirty.push_back(k);
 }
 void death(int k){
  auto &q=history[meta[k].id-1];
  q.dead=at;q.closed=step;meta[k].id=0;++retired;
 }
 void moved(int k,int amount,const char* cause){
  int old=meta[k].id,g=history[old-1].group;
  death(k);born(k,g,meta[k].start+amount,old,cause);++slid;
 }
 template<class T>void split(const T&p,int k,int z,int left,const char* reason){
  if(z==int(meta.size()))meta.emplace_back();
  meta[z]=meta[k];meta[z].begun=0;
  born(z,p.parts[k].base,meta[k].start+left,0,reason);
  touch(p,k);touch(p,z);
 }
 template<class T>void touch(const T&p,int k){
  if(meta[k].id)dirty.push_back(k);
  int t=p.parts[k].next;
  if(t!=-1)dirty.push_back(t);
 }
 template<class T>void pin(const T&p,int k,bool hit){
  auto &a=meta[k];
  auto bit=uint64_t(1)<<actor;
  assert(!(a.held&bit));a.held|=bit;a.begun|=bit;
  if(a.id){
   auto &q=history[a.id-1];
   if(hit){if constexpr(!T::reuse)++q.rewalk;}
   else ++q.writes;
  }
  if(hit&&!T::reuse)++repass;
  touch(p,k);
 }
 template<class T>void unpin(const T&p,int k){
  auto &a=meta[k];auto bit=uint64_t(1)<<actor;
  assert(a.held&bit);
  if(a.id){
   auto &q=history[a.id-1];++q.release;
   if(!(a.begun&bit)){++q.fragment;++chase;}
  }
  ++rel_nodes;
  a.held&=~bit;a.begun&=~bit;
  if(!a.held)a.idle=at;
  touch(p,k);
 }
 // Settle once per atomic update, never between visiting its two sides.
 template<class T>void settle(const T&p){
  for(int k:dirty)if(meta[k].id){
   auto &q=history[meta[k].id-1];
   auto a=meta[p.parts[k].prev].held,b=meta[k].held;
   assert(!(b&~a));
   bool diff=a!=b;
   if(diff&&!q.diff){
    if(q.lost&&!q.again)q.again=at;
    ++q.required;
   }
   if(!diff&&q.diff){
    if(!q.lost)q.lost=at;
    ++q.old;
   }
   q.diff=diff;
  }
  dirty.clear();
 }
 template<class T>void visit(const T&p,int k,Node*b){
  if(!meta[k].id)return;
  auto &q=history[meta[k].id-1];
  ++q.reads;
  if(!b){++q.gap;return;}
  auto l=p.parts[k].prev;
  Node* a=p.keys[l].first;assert(a);
  const auto &x=meta[l],&y=meta[k];
  int cl;
  if(a->dup||b->dup)cl=copies;
  else{
   assert(popcount(x.held)==a->refs&&popcount(y.held)==b->refs);
   if(y.held)cl=x.held!=y.held?live:covered;
   else if(x.held)cl=frontier;
   else if(x.idle==y.idle){assert(b->next==a);cl=same;}
   else cl=b->next==a?adjacent:interleaved;
  }
  pending.push_back({q.serial,cl,bool(y.held&~y.begun),bool(y.begun)});
 }
 void finish(bool ok){
  if(ok)++success;else ++failures;
  for(auto [id,cl,bridge,explicit_right]:pending){
   auto &q=history[id-1];
   if(!ok){++q.fails[cl];continue;}
   ++q.hits[cl];q.bridge+=bridge;q.explicit_right+=explicit_right;
   if(q.lease&&exit_at[q.lease]){
    ++q.post;
    if(cl==covered||cl==same||cl==adjacent)++q.postold;
   }
  }
  pending.clear();
 }
 void report(ostream&o){
  events.close();assert(pending.empty()&&dirty.empty());
  o<<",\"hit_records\":"<<hit_records<<",\"pub_records\":"<<pub_records
   <<",\"range_calls\":"<<commit_calls<<",\"probe_ok\":"<<success<<",\"probe_fail\":"<<failures
   <<",\"hit_rewalk\":"<<repass<<",\"pub_search\":"<<pub_search
   <<",\"unpin_nodes\":"<<rel_nodes<<",\"fragment_hops\":"<<chase
   <<",\"moved\":"<<slid<<",\"retired\":"<<retired<<",\"events\":"<<at;
  ofstream f;f.exceptions(ios::failbit|ios::badbit);f.open(getenv("KV6_CUTS"));
  f<<"id,slot,group,offset,request,lease,from,reason,born,step,dead,end_step,creator_exit,lost,again,losses,distinct,visits,post,post_old,bridged,explicit_right,miss,rewalk,published,released,fragment";
  for(string prefix:{"hit_","fail_"})for(string kind:{"live","covered","frontier","same","adjacent","interleaved","copies"})f<<','<<prefix<<kind;
  f<<'\n';
  for(const auto &q:history){
   f<<q.serial<<','<<q.slot<<','<<q.group<<','<<q.offset<<','<<q.who<<','<<q.lease<<','<<q.from<<','<<q.reason<<','<<q.born
    <<','<<q.clock<<','<<q.dead<<','<<q.closed<<','<<exit_at[q.lease]<<','<<q.lost<<','<<q.again<<','<<q.old<<','<<q.required
    <<','<<q.reads<<','<<q.post<<','<<q.postold<<','<<q.bridge<<','<<q.explicit_right<<','<<q.gap
    <<','<<q.rewalk<<','<<q.writes<<','<<q.release<<','<<q.fragment;
   for(auto x:q.hits)f<<','<<x;
   for(auto x:q.fails)f<<','<<x;
   f<<'\n';
  }
 }
};
inline Ledger book;
#define BOOK(...) do{__VA_ARGS__;}while(0)
#else
#define BOOK(...) ((void)0)
#endif
