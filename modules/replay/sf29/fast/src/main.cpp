// ServeFold V29. Standalone adapter for the V24 CPU Engine and Pool.
#include <bit>
#include <unordered_map>
#include "kernel.hpp"
#include "sampling.hpp"
#include "receipt.hpp"
#include "sim.hpp"

static_assert(endian::native==endian::little && sizeof(int)==4 && (P==32 || P==64));
template<class T>T take(){
 T value;
 cin.read(reinterpret_cast<char*>(&value),sizeof(value));
 return value;
}

// A page depends on the exact history. Hash collisions only add comparisons.
struct Key{
 int parent;
 array<uint16_t,P> page;
 bool operator==(const Key&)const=default;
};
struct Index{
 size_t operator()(const Key& key)const{
  size_t h=size_t(key.parent);
  for(auto v:key.page)h=(h^v)*1099511628211ULL;
  return h;
 }
};

// Adapt the original explicit-key pool to Engine::cross_publications.
// The event loop already charged all previous opening events. Publishing
// a completed page exposes its prefix without consuming a second page.
struct CrossPool:Pool{
 using Pool::Pool;
 void publish_to(const Row& row, Req& request, int end){
  assert(end<=row.shared);
  for(int j=int(request.held.size());j<end;j++)publish(request,row.path[j]);
 }
};

Input input(Conf& cfg,Receipt& record){
 if(take<u32>()!=0x30020000u+P)throw invalid_argument("Fast protocol mismatch");
 const auto n=take<int>(),edges=take<int>();
 cfg.cap=take<int>();
 cfg.batch=take<int>();
 cfg.budget=take<int>();
 cfg.apc=take<int>();
 cfg.reserve=take<int>();
 cfg.by_priority=take<int>();
 int threshold=take<int>();
 if(threshold)cfg.chunk=threshold;
 cfg.revision=take<int>();
 cfg.rate=1;
 cfg.fixed=true;
 cfg.cross=true;
 cfg.mode=26; // Enable Engine's phase-ordered publication path.
 record.audit=take<int>();
 record.linear=take<int>();
 cfg.interval=take<i64>();
 record.base=take<i64>();
 record.pre=take<i64>();
 record.dec=take<i64>();
 record.kv=take<i64>();
 if(n<=0||edges<0||cfg.cap<1||cfg.batch<1||cfg.batch>MaxBatch||cfg.budget<cfg.batch||
    cfg.budget>65536||record.base<=0||min({record.pre,record.dec,record.kv})<0||
    unsigned(cfg.revision)>=Conf::revisions.size()||cfg.interval<1)
  throw invalid_argument("invalid Fast header");
 Input in;
 in.size.push_back(n);
 in.roots.resize(1);
 in.rows.resize(n);
 record.rows.resize(n);
 unordered_map<Key,int,Index> ids;
 vector<uint16_t> words;
 for(int i=0;i<n;i++){
  auto& a=in.rows[i];
  a.tree=0;
  a.ts=take<i64>();
  a.p=take<int>();a.d=take<int>();
  a.priority=take<int>();
  if(a.ts<0||a.p<=0||a.d<=0||a.p>65536||a.d>65536-a.p||pages(a.p+a.d-1)>cfg.cap)
   throw invalid_argument("unsupported Fast sequence");
  words.resize(a.p+a.d);
  cin.read(reinterpret_cast<char*>(words.data()),words.size()*sizeof(uint16_t));
  record.rows[i].script.assign(words.begin()+a.p,words.end());
  record.rows[i].output.reserve(a.d);
  record.rows[i].tokens.reserve(a.d);
  if(!cfg.apc)continue;
  int parent=-1;
  for(int pos=0;pos+P<=a.p+a.d-1;pos+=P){
   Key key;
   key.parent=parent;
   copy_n(words.begin()+pos,P,key.page.begin());
   parent=ids.try_emplace(key,int(ids.size())).first->second;
   a.path.push_back(parent);
  }
  a.shared=int(a.path.size());
 }
 in.ids=int(ids.size());
 for(int i=0;i<edges;i++){
  int u=take<int>(),v=take<int>();
  auto lag=take<i64>();
  in.rows.at(u).after.push_back({v,lag});
  ++in.rows.at(v).incoming;
 }
 for(int i=0;i<n;++i)if(!in.rows[i].incoming)in.roots[0].push_back(i);
 in.plan(false);
 return in;
}

int main(){
 ios::sync_with_stdio(false);
 cin.tie(nullptr);
 cin.exceptions(ios::failbit|ios::badbit);
 try{
  Conf cfg{};
  Receipt record{};
  auto data=input(cfg,record);
  record.begin();
  auto start=Clock::now();
  Engine<CrossPool,Histogram> engine(data,cfg,record);
  engine.run();
  auto elapsed=chrono::duration_cast<chrono::nanoseconds>(Clock::now()-start).count();
  record.finish(engine,elapsed);
 }catch(const ClockDomainExceeded&){
  cerr<<"SF29_TIME_LIMIT "<<SF29_SOURCE<<'\n';
  return 65;
 }catch(const exception& ex){
  cerr<<"Fast: "<<ex.what()<<'\n';
  return 1;
 }
}
