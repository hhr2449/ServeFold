#pragma once

namespace sfj1 {

// Static necessary conditions for the analytic position clock, independent of q.
// A first output must compute the suffix beyond the largest possible prefix.
// A new output cannot reuse its last token. A preemption may do more work.
struct Necessary23 {
 int capacity=-1,cancelled=-1;
 WideTime drain=0;
 vector<int> upper;
 bool possible=false;
 Necessary23(const Input& a,int cap,int budget,int replicas,
             const vector<Target23>& goals,const vector<pair<i64,int>>& cancels):upper(goals.size()){
  vector<WideTime> soon;
  if(!cancels.empty())soon.resize(a.count());
  for(int i=0;i<a.count();++i){
   auto& r=a.rows[i];
   if(pages(r.p+r.d-1)>cap&&capacity<0)capacity=i;
   i64 tail=r.p-P*min(int(r.path.size()),(r.p-1)/P);
   i64 first=(1+(tail-1)/budget)*5000000LL+tail*40000+tail*(2*r.p-tail+1)/2;
   i64 e2e=first+5040001LL*(r.d-1);
   WideTime end=WideTime(r.ts)+e2e;
   drain=max(drain,end);
   if(!soon.empty())soon[i]=end;
   for(size_t j=0;j<goals.size();++j)
    upper[j]+=first<=goals[j].first&&e2e<=goals[j].finish;
  }
  for(auto [at,id]:cancels)if(at<=soon[id]){cancelled=id;break;}
  if(capacity>=0||cancelled>=0)return;
  for(size_t j=0;j<goals.size();++j)
   if(upper[j]>=goals[j].need&&drain<=goals[j].budget/replicas)possible=true;
 }
};

// A cut cannot split either an arrival wave or the lifetime of any page key.
struct Cuts23 {
 vector<unsigned char> ok;
 int count=0;
 void build(const Input& in){
  const int n=in.count();
  ok.resize(n+1);
  vector<int> last(in.ids);
  for(int i=0;i<n;++i)for(auto k:in.rows[i].path)last[k]=i;
  int end=-1;
  for(int i=0;i+1<n;++i){
   for(auto k:in.rows[i].path)end=max(end,last[k]);
   if(end<=i&&in.rows[i].ts<in.rows[i+1].ts){ok[i+1]=1;++count;}
  }
  ok[0]=ok[n]=1;
 }
};
struct Block23 {
 int end,until;
 i64 now,transfers;
 Gate23 gate;
 vector<int> misses;
};
struct Memo23 {
 const Cuts23& cuts;
 bool dynamic;
 vector<int> slot;
 vector<Block23> blocks;
 Memo23(const Cuts23& c,bool d):cuts(c),dynamic(d){
  if(c.count)slot.assign(c.ok.size(),-1);
 }
};
struct Cursor23 {
 Memo23* memo=nullptr;
 Gate23 total;
 int start=0,reused=0,jumps=0,writes=0;
 i64 moved=0,skipped_transfers=0;
 vector<int> before;
 void bind(Memo23& m,size_t queries){
  if(m.cuts.count){memo=&m;before.resize(queries);}
 }
 void combine(const Gate23& g){
  if(g.low>total.low){total.low=g.low;total.below=g.below;}
  if(g.high<total.high){total.high=g.high;total.above=g.above;}
  total.checked+=g.checked;
 }
 template<class Engine> void advance(Engine& e){
  if(e.finished!=e.arrivals||!memo->cuts.ok[e.finished]||e.judge.failed)return;
  int n=e.input.count(),q=e.cfg.threshold;
  if(e.finished>start){
   int until=e.gate23.high;
   if(!memo->dynamic){
    // Strong simple alternative. Reuse only the segment's static no-copy tail.
    for(int i=start;i<e.finished;++i){
     auto& r=e.input.rows[i];
     if(q<=min((r.p-1)/P,int(r.path.size()))){until=q;break;}
    }
   }
   auto& pos=memo->slot[start];
   if(pos<0){pos=memo->blocks.size();memo->blocks.emplace_back();}
   auto& b=memo->blocks[pos];
   b.end=e.finished;b.until=until;b.now=e.now;b.transfers=e.transfers-moved;b.gate=e.gate23;
   b.misses.resize(before.size());
   for(size_t j=0;j<before.size();++j)b.misses[j]=e.judge.tests[j].misses-before[j];
   ++writes;
   combine(e.gate23);e.gate23={};
  }
  while(e.finished<n){
   int index=memo->slot[e.finished];
   if(index<0)break;
   auto& b=memo->blocks[index];
   if(q>b.until)break;
   if(e.cfg.override_id>=e.finished&&e.cfg.override_id<b.end)e.overridden=true;
   ++jumps;
   reused+=b.end-e.finished;
   skipped_transfers+=b.transfers;
   e.now=b.now;e.transfers+=b.transfers;
   e.router.ordinal=e.arrivals=e.finished=b.end;
   combine(b.gate);
   e.judge.latest=-1;
   for(size_t j=0;j<before.size();++j){
    auto& v=e.judge.tests[j];
    v.misses+=b.misses[j];
    if(v.misses<=v.allowed)e.judge.latest=max(e.judge.latest,v.latest);
   }
   if(e.judge.reject(e.now))break;
  }
  start=e.finished;moved=e.transfers;
  for(size_t j=0;j<before.size();++j)before[j]=e.judge.tests[j].misses;
 }
 template<class Engine> void close(Engine& e){
  if(memo){combine(e.gate23);e.gate23=total;}
 }
};
}
