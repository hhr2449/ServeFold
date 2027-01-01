#pragma once
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <psapi.h>
#include <fcntl.h>
#include <io.h>
#else
#include <sys/resource.h>
#endif
#include <climits>
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <numeric>
#include <vector>
#include <string>
#include <stdexcept>
#include <iomanip>
#include <limits>
using namespace std;
using i64=int64_t;
using WideTime=__int128_t;
using u32=uint32_t;
using Clock=chrono::steady_clock;
// Only materialized times use this function. Keep trial costs wide until
// the arrival, terminal and capacity cuts have selected the actual span.
struct ClockDomainExceeded {};
constexpr i64 ClockLimitNs=(i64{1}<<21)*1000000000;
inline i64 time_after(i64 now,WideTime delta){
 if(now<0||delta<0)throw logic_error("negative virtual time");
 if(delta>=ClockLimitNs-now)throw ClockDomainExceeded{};
 return now+i64(delta);
}
inline i64 event_ns(pair<i64,int> e){return e.second<0?-1:e.first;}
template<class E>inline i64 next_read_ns(const E& e,bool arrivals){
 i64 policy=e.cfg.policy_event;
 if(!arrivals)return policy;
 i64 t=event_ns(e.next());
 return t>=0&&(policy<0||t<policy)?t:policy;
}
#ifdef QWEN
constexpr int P=528;
#else
#ifndef SF_PAGE
#define SF_PAGE 16
#endif
constexpr int P=SF_PAGE;
static_assert(P==8||P==16||P==32||P==64);
#endif
constexpr int MaxBatch=2048;
// KVT1 identities are 16-token pages. KV08/KV32/KV64 use the same layout.
constexpr int page_magic=P==8?0x3830564b:P==32?0x3233564b:P==64?0x3436564b:0x3154564b;
inline void check_pages(int magic,int ids,int groups){
 if(magic==page_magic || (magic==0x3154564b&&!ids&&!groups))return;
 throw invalid_argument("trace page size or version mismatch");
}
int pages(int n){return (n+P-1)/P;}

#include <queue>
#include <charconv>
#include <sstream>
#include <memory>
#include <functional>
#ifdef SF_ROUTING18
#include <span>
#endif

struct Edge {int id; i64 delay;};
struct Run { int key, end; };
struct Row{
 i64 ts;
 int p,d;
 int priority=0;
 vector<u32> path;
 int tree=-1, incoming=0;
 vector<Edge> after;
 int shared=0,eager=0;
 int solo=INT_MAX,direct=INT_MAX;
 vector<Run> runs;
};
struct Arrival16 { i64 ts; int p,d; };
struct Path16 {int above,depth,key,cut,suffix;};
struct Input {
 vector<Path16> forest;
 vector<int> terminal;
 bool direct_paths=false;
 // External fixed-length KVT records can stay on disk or be shared by
 // successive configurations as immutable 16-byte arrival records.
 string flat_file;
 int flat_count=0;
 vector<Arrival16> resident;
 int count()const{return flat_count?flat_count:int(rows.size());}
 vector<Row> rows;
#ifdef SF_ROUTING18
 // Cluster routing borrows a path. Only admitted slots need a full Row.
 vector<u32> offsets22;
 vector<Run> runs22;
 struct Prefix22 {int p,shared;span<const Run> runs;};
 Prefix22 path22(int i)const{
  if(!flat_count){
   const auto& r=rows[i];
   return {r.p,r.shared,r.runs};
  }
  if(offsets22.empty())return {resident[i].p,0,{}};
  u32 start=offsets22[i];
  auto runs=span<const Run>(runs22).subspan(start,offsets22[i+1]-start);
  return {resident[i].p,runs.empty()?0:runs.back().end,runs};
 }
#endif
 int ids=0;
 i64 deferrable=0;
 bool generation_shared=false;
 vector<int> widths;
 // Optional subgroups. Keep original runs for dependency, observer and gap keys.
 vector<int> group_base,group_end;
 double layout_s=0;
 i64 extra_runs=0;
 void layout(const string& rule);
 // Each path entry can stop at a branch before the end of its group.
 // Bit 0 marks a joined group, bit 1 proves serial ownership.
 vector<unsigned char> merged;
#ifdef AUDIT
 vector<int> original;
#endif
 i64 joins=0,removed=0,splits=0;
 double join_s=0;
 void fuse(const string& rule);
 void certify(bool dependency){
  auto start=Clock::now();
  vector<char> readable(widths.size(),true);
  for(auto &a:rows){
   int pos=0;
   for(auto [g,end]:a.runs){
    if(end-pos<widths[g]||(a.p-1)/P<end)readable[g]=false;
    pos=end;
   }
  }
  for(auto &a:rows){
   int i=a.runs.size();
   while(i){
    int g=a.runs[i-1].key;
    if(!readable[g]&&!(dependency&&!merged.empty()&&(merged[g]&2)))break;
    --i;
   }
   if(i<(int)a.runs.size()){
    a.solo=i;a.direct=i?a.runs[i-1].end:0;
   }
  }
  layout_s+=chrono::duration<double>(Clock::now()-start).count();
 }
 vector<vector<int>> roots;
 vector<int> size;
 vector<int> arrivals;
 double read_s=0,index_s=0;
 Input()=default;
 explicit Input(const string &name,bool apc,bool compact=false){
  auto t=Clock::now();
  if(name.ends_with(".kvt")||name.ends_with(".kv5")){unpack(name,apc,compact);return;}
  ifstream f(name,ios::binary|ios::ate);
  if(!f)throw runtime_error(name);
  string data(f.tellg(),' ');
  f.seekg(0); f.read(data.data(),data.size());
  const char *cur=data.data(),*end=cur+data.size();
  auto skip=[&]{while(cur<end&&*cur<=' ')cur++;};
  auto read=[&](auto& v){
   skip();auto r=from_chars(cur,end,v);
   if(r.ec!=errc{})throw runtime_error("bad integer at row "+to_string(rows.size()));
   cur=r.ptr;
  };
  skip();
  while(cur!=end){
   int i=rows.size();auto &a=rows.emplace_back();
   read(a.tree);read(a.ts);read(a.p);read(a.d);read(a.incoming);
   if(a.ts<0||a.p<=0||a.d<=0||a.incoming<0||a.p>524288||a.d>524288-a.p)
    throw runtime_error("invalid task at "+to_string(i));
   if(a.tree==-1){assert(!a.incoming);arrivals.push_back(i);}
   else{
    assert(a.tree>=0&&a.tree<=(int)size.size());
    if(a.tree==(int)size.size()){roots.emplace_back();size.push_back(0);}
    size[a.tree]++;
    if(!a.incoming)roots[a.tree].push_back(i);
   }
   for(int k=0;k<a.incoming;k++){
    int j;i64 delay;read(j);read(delay);
    if(j<0||j>=i||rows[j].tree!=a.tree||delay<0)throw runtime_error("need topologically ordered tasks");
    rows[j].after.push_back({i,delay});
   }
   int h;read(h);assert(h>=0&&h<=(a.p+a.d-1)/P);
   if(apc){a.path.resize(h);for(auto& key:a.path)read(key);}
   else{u32 tmp;while(h--)read(tmp);}
   skip();
  }
  if(rows.empty())throw runtime_error("empty input");
  assert(is_sorted(arrivals.begin(),arrivals.end(),[&](int a,int b){return rows[a].ts<rows[b].ts;}));
  string().swap(data);
  auto mid=Clock::now();
  if(apc){
   intern();
   for(auto &a:rows)a.shared=a.path.size();
   if(compact)compress();
  }
  read_s=chrono::duration<double>(mid-t).count();
  index_s=chrono::duration<double>(Clock::now()-mid).count();
 }
 // A generated page with no legal observer before producer completion
 // may remain implicit even across failed head probes. All deeper shared
 // keys inherit the guarantee. No eligibility is inferred from timestamps.
 void plan(bool delay){
  for(auto &a:rows){
   a.eager=a.shared;
   generation_shared|=a.p/P<a.shared;
  }
  if(!delay||size.empty())return;
  auto t=Clock::now();
  vector<vector<int>> users(widths.size());
  for(int j=0;j<int(rows.size());j++)
   for(auto r:rows[j].runs)users[r.key].push_back(j);
  vector<int> mark(rows.size(),-1),stack;
  for(int j=0;j<int(rows.size());j++){
   auto &a=rows[j];
   if(a.tree<0||a.after.empty()||a.p/P>=a.shared)continue;
   stack.push_back(j);
   while(!stack.empty()){
    int p=stack.back();stack.pop_back();
    for(auto e:rows[p].after)if(mark[e.id]!=j){
     mark[e.id]=j;stack.push_back(e.id);
    }
   }
   for(auto r:a.runs)if(r.end>a.p/P){
    const auto &v=users[r.key];
    if(v.front()==j&&all_of(v.begin()+1,v.end(),[&](int x){return mark[x]==j;})){
     a.eager=max(a.p/P,r.end-widths[r.key]);
     deferrable+=a.shared-a.eager;break;
    }
   }
  }
  index_s+=chrono::duration<double>(Clock::now()-t).count();
 }
 // Internal prepared trace, little endian 32/64-bit integers. Store
 // paths once as radix edges. Page mode expands the same representation.
 void pack(const string& name,bool apc) const {
  ofstream f(name,ios::binary);f.exceptions(ios::failbit|ios::badbit);
  auto write=[&](auto x){f.write((const char*)&x,sizeof x);};
  bool v5=!merged.empty();
  write(v5?0x3554564b:page_magic); write(int(apc));write(ids);write(int(widths.size()));
  for(int x:widths)write(x);
  if(v5)for(auto flag:merged)write(flag);
  write(int(rows.size()));
  for(auto &a:rows){
   write(a.ts);write(a.p);write(a.d);write(a.tree);
   write(int(a.after.size()));
   for(auto e:a.after){write(e.id);write(e.delay);}
   write(int(a.runs.size()));
   int start=0;
   for(auto r:a.runs){
    if(v5&&r.end-start<widths[r.key]){write(~r.key);write(r.end-start);}
    else write(r.key);
    start=r.end;
   }
  }
  f.close();
 }
 void unpack(const string& name,bool apc,bool compact,bool bulk=false){
  auto t=Clock::now();
  ifstream f(name,ios::binary);f.exceptions(ios::failbit|ios::badbit);
  auto read=[&](auto& x){f.read((char*)&x,sizeof x);};
  auto num=[&]{int x;read(x);return x;};
  int magic=num();bool v5=magic==0x3554564b;
  if((v5&&P!=16)||num()!=int(apc))throw runtime_error("trace version or APC mismatch");
  ids=num();int groups=num();
  if(!v5)check_pages(magic,ids,groups);
  widths.resize(groups);for(auto &w:widths)read(w);
  if(v5){merged.resize(widths.size());for(auto &flag:merged)read(flag);}
  rows.resize(num());vector<int> keys;
  for(int i=0;i<(int)rows.size();i++){
   auto &a=rows[i];read(a.ts);read(a.p);read(a.d);read(a.tree);
   a.after.resize(num());
   for(auto &e:a.after){read(e.id);read(e.delay);rows.at(e.id).incoming++;}
   a.runs.resize(num());
   if(bulk&&!v5){
    keys.resize(a.runs.size());
    if(!keys.empty())f.read(reinterpret_cast<char*>(keys.data()),sizeof(int)*keys.size());
    for(size_t j=0;j<keys.size();++j){a.shared+=widths.at(keys[j]);a.runs[j]={keys[j],a.shared};}
    continue;
   }
   for(auto &r:a.runs){
    read(r.key);
    if(v5&&r.key<0){
     r.key=~r.key;int len=num();
     if(len<=0||len>widths.at(r.key))throw runtime_error("invalid path offset");
     a.shared+=len;
    }else a.shared+=widths.at(r.key);
    r.end=a.shared;
   }
  }
  auto mid=Clock::now();
  vector<int> offset(widths.size()+1);
  partial_sum(widths.begin(),widths.end(),offset.begin()+1);
  for(int i=0;i<(int)rows.size();i++){
   auto &a=rows[i];
   if(a.tree<0)arrivals.push_back(i);
   else{
    if(a.tree==(int)size.size()){roots.emplace_back();size.push_back(0);}
    size.at(a.tree)++;
    if(!a.incoming)roots[a.tree].push_back(i);
   }
   if(!compact){
    a.path.reserve(a.shared);
    for(auto r:a.runs){
     int len=r.end-int(a.path.size());
     for(int j=offset[r.key];j<offset[r.key]+len;j++)a.path.push_back(j);
    }
    vector<Run>().swap(a.runs);
   }
  }
  read_s=chrono::duration<double>(mid-t).count();
  index_s=chrono::duration<double>(Clock::now()-mid).count();
 }
 // A base run has one contiguous range in every row that uses it.
 // Each new branch starts a new range. The end of each adjacent
 // common prefix must also be a cut even on the longer path.
 void compress(){
  vector<int> base(ids+1,-1);
  for(auto &a:rows)if(a.shared){
   base[a.path.front()]=base[a.path.back()+1]=0;
   for(int j=1;j<a.shared;j++)
    if(a.path[j]!=a.path[j-1]+1)base[a.path[j-1]+1]=base[a.path[j]]=0;
  }
  for(int i=0;i<ids;i++){
   if(!i||base[i]==0)widths.push_back(0);
   base[i]=widths.size()-1;widths.back()++;
  }
  for(auto &a:rows){
   for(int j=0;j<a.shared;){
    int k=base[a.path[j]];
    j+=widths[k];assert(j<=a.shared);
    a.runs.push_back({k,j});
   }
   vector<u32>().swap(a.path);
  }
 }
 // Adjacent paths in lexicographic order suffice to identify every shared page.
 // Replace labels by compact parent-specific IDs and elide private suffixes.
 void intern(){
  vector<int> o(rows.size()),lcp(o.size()+1);
  iota(o.begin(),o.end(),0);
  sort(o.begin(),o.end(),[&](int a,int b){return rows[a].path<rows[b].path;});
  for(int i=1;i<(int)o.size();i++){
   auto &a=rows[o[i-1]].path,&b=rows[o[i]].path;
   int j=0;while(j<(int)min(a.size(),b.size())&&a[j]==b[j])j++;lcp[i]=j;
  }
  for(int i=0;i<(int)o.size();i++){
   auto &b=rows[o[i]].path;
   b.resize(max(lcp[i],lcp[i+1]));
   if(lcp[i])copy_n(rows[o[i-1]].path.begin(),lcp[i],b.begin());
   for(int j=lcp[i];j<(int)b.size();j++)b[j]=ids++;
  }
 }
};
#include "flow16.hpp"
struct Conf {
 int rate,cap,batch,budget,apc,reserve,mode,dump;
 struct Profile *profile=nullptr;
 int lanes=4;
 bool fixed=false;
 bool by_priority=false;
 static constexpr array<const char*,4> revisions{"a772dcc2","e14cdc39","0.31.0","0.30.0"};
 int revision=0;
 i64 interval=1;
 i64 local_interval()const{return revision==0?interval:1;}
 bool single_prefill_exempt()const{return revision!=3;}
 const vector<int>* priority=nullptr;
 i64 cutoff=INT64_MAX,timeout=INT64_MAX;
 enum Registration { Immediate, DAG, Online, Depth } registration=Immediate;
 bool jump=true,suppress=false,gap=false,cross=false;
 array<i64,4> target{};
 int chunk=INT_MAX;
 int fill=0;
 bool pure_jump=true,mixed_jump=true;
 i64 first_limit=INT64_MAX,end_limit=INT64_MAX;
 bool deadlines=false;
 bool verdict=false,full_rank=false,rank_replay=false,envelope=false;
 Flow16* flow=nullptr;
 int calendar=-1;
 i64 policy_event=-1;
 bool ordered23=false;
 bool gate=true,compound=true,audit_gate=false,wheel=false,trim=false;
 bool atomic_prefill=false, direct=true;
 int retry=2; // 0 decode failures only, 1 first missing key, 2 depth, 3 exact overlap bound
 const vector<pair<i64,int>> *cancel=nullptr;
 uintmax_t source_bytes=0,auxiliary_bytes=0;
#ifdef SF_ROUTING18
 Fees18* fees=nullptr;
#endif
};
struct Node {
 int key=-1,refs=0,span=0;
 Node *prev=nullptr,*next=nullptr,*dup=nullptr,*frag=nullptr;
};
struct Chain{Node *first=nullptr,*last=nullptr;};
struct Private15;
struct Anon15;
struct BasicReq {
 int entry=0,grant_blocks=0;
 bool prefill_chunk=false;
 int slot=-1,peak_c=0,entered_h=0;
 i64 ts=-1,first=-1,end=-1,admit=-1,hits=0,computed=0;
 int preempt=0,pending=0,eager=0;
 i64 ready=0;
 int id=0,c=0,out=0,grant=0,hit=-1,pinned_pages=0;
};
struct TailReq:BasicReq { Node tail; };
struct Req:TailReq {
 vector<Node*> held;
 vector<int> lengths;
};
struct Pool {
 int freeN,unhashed,dups=0;
 i64 probes=0,visited=0,allocs=0,dropped=0;
 i64 pubs=0,released=0;
 vector<Chain> keys;
 vector<Node> nodes;
 vector<Node*> spare;
 Node head;
#ifdef TAIL_LRU
 deque<Node> anonymous;
 vector<Node*> free_anon;
 void recycle_anon(Node*b){if(b->key==-2)free_anon.push_back(b);}
#else
 void recycle_anon(Node*){}
#endif
 void return_unhashed(int n){
#ifdef TAIL_LRU
  if(!n)return;
  Node *b;
  if(free_anon.empty())b=&anonymous.emplace_back();
  else {b=free_anon.back();free_anon.pop_back();}
  *b=Node{-2,0,n};append(b);
#else
  freeN+=n;unhashed+=n;
#endif
 }
 Pool(int cap,const Input& in):Pool(cap,in.ids){}
 Pool(int cap,int ids):freeN(cap),unhashed(cap),keys(ids),nodes(min(cap,ids?cap:0)){
  head.next=head.prev=&head;
  for(auto&b:nodes)spare.push_back(&b);
 }
 void unlink(Node*b){
  b->next->prev=b->prev;b->prev->next=b->next;
 }
 void append(Node*b){
  b->next=&head;b->prev=head.prev;b->prev->next=b;head.prev=b;
  freeN+=b->span;
 }
 void evict(Node*b){
  auto &k=keys[b->key];
  if(k.first==b)k.first=b->dup;
  else{
   Node *a=k.first;while(a->dup!=b)a=a->dup;
   a->dup=b->dup;
   if(k.last==b)k.last=a;
  }
  if(k.last==b)k.last=nullptr;
  spare.push_back(b);
 }
 // Anonymous partial pages are freed to the front. Cached pages are freed to the back.
 void consume(int n){
  assert(n>=0&&n<=freeN);
  allocs+=n;freeN-=n;
  int u=min(n,unhashed);unhashed-=u;n-=u;
  while(n){
   auto b=head.next;assert(b!=&head);
   int k=min(n,b->span);n-=k;b->span-=k;dropped+=k;
   if(!b->span){unlink(b);if(b->key>=0)evict(b);else recycle_anon(b);}
  }
 }
 void publish(Req&r,int key){
  pubs++;
  auto &v=keys[key];
  auto b=spare.back();spare.pop_back();
  *b=Node{key,1,1};
  if(v.last){v.last->dup=b;dups++;}
  else v.first=b;
  v.last=b;r.held.push_back(b);
 }
 // Prefix hit; pinned counts only blocks whose first visible copy is active.
 pair<int,int> probe(const Row&a,Req&r){
  probes++;
  int mx=(a.p+r.out-1)/P;
  int n=min(mx,(int)a.path.size()),j=0,pinned=0;
  for(;j<n;j++){
   auto b=keys[a.path[j]].first;visited++;if(!b)break;
   pinned+=b->refs>0;
  }
  if(r.tail.span){
   // The private run was released before every shared ancestor, in reverse order.
   assert(j==(int)a.path.size()&&j+r.tail.span<=mx);
   j+=r.tail.span;
  }
  return {j,pinned};
 }
 void adopt(const Row&a,Req&r,int m){
  int s=min(m,(int)a.path.size());
  for(int j=0;j<s;j++){
   auto b=keys[a.path[j]].first;
   if(!b->refs++){unlink(b);freeN--;}
   r.held.push_back(b);
  }
  if(r.tail.span){unlink(&r.tail);freeN-=r.tail.span;r.tail.span=0;}
  r.c=m*P;
 }
 void advance(const Row&a,Req&r,int k){
  int end=r.c+k;
  int more=pages(end)-pages(r.c);
  // Save the actual successful reservation with the grant. A later
  // preemption can return these pages and spend them again in this pass.
  if(more)consume(more);
  r.grant_blocks=more;
  int hi=min((int)a.path.size(),end/P);
  for(int j=(int)r.held.size();j<hi;j++)publish(r,a.path[j]);
  r.grant=k;r.c=end;
  r.prefill_chunk=end<a.p+r.out;
 }
 void release(Req&r,bool apc){
  released+=r.held.size();
  int uncached=apc?(r.c%P!=0):pages(r.c);
  return_unhashed(uncached);
  if(apc){
   r.tail.span=r.c/P-r.held.size();
   if(r.tail.span)append(&r.tail);
   for(auto it=r.held.rbegin();it!=r.held.rend();++it)if(!--(*it)->refs)append(*it);
  }
  r.held.clear();r.c=0;
 }
};
