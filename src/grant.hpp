#pragma once
// Whole=true is the conservative competitor. Modes 73,77,78 share
// one template instantiation, including all scheduling work. They keep the
// original scalar barriers, ordered single-page debits and pure jump.
template<bool Whole,bool Lazy=false>
struct Epoch8 : ChunkEngine<FrontPool,Histogram,OnFailure,true,true>{
 using Parent=ChunkEngine<FrontPool,Histogram,OnFailure,true,true>;
 EpochClock tick;
#ifdef CHUNK_DIAG
 vector<unsigned char> was=vector<unsigned char>(qs.size());
 i64 resumes=0,drops=0,zeros=0;
 i64 max_scan=0,max_move=0,max_expand=0,max_restore=0,max_pool=0;
#endif
 Epoch8(const Input&a,Conf c):Parent(a,c),tick(c){}
 bool decode(int i)const{
  int j=live[i];auto &r=qs[j];return r.out&&r.c==in.rows[j].p+r.out-1;
 }
 // A stable prefix needs no permutation. At an inversion materialize
 // the suffix once, then stably move decoders before all prefill rows.
 void order(){
  int i=0,n=live.size(),first=-1;
  while(i<n){
   if(begins(i)){if(first>=0)break;i+=span[i].n;continue;}
   if(decode(i)){if(first>=0)break;}else if(first<0)first=i;
   ++i;
  }
  if(i==n)return;
  for(uint64_t mask=starts&(~uint64_t(0)<<first);mask;mask&=mask-1)detach(countr_zero(mask));
  int tmp[64],d=0,w=first;
  for(int k=first;k<n;k++){
   if(decode(k))live[w++]=live[k];else tmp[d++]=live[k];
  }
  copy_n(tmp,d,live.begin()+w);++tick.reordered;dyn.ordered+=n-first;
 }
 bool enough(){
  int n=live.size(),d=n-1;
  if(n<2)return true;
  // Count only unrepresented rows before the final member.
  for(uint64_t mask=starts;mask;mask&=mask-1){
   int k=countr_zero(mask);d-=min(n-1-k,span[k].n);
  }
  if(i64(d)*(cfg.chunk-1)<=cfg.budget-n){++dyn.cheap;return true;}
  ++dyn.fine;
  int left=cfg.budget;
  for(int i=0;i<n-1;){
   if(begins(i)){int l=min(n-1-i,span[i].n);left-=l;i+=l;}
   else {
    int j=live[i++];auto &r=qs[j];
    left-=min(cfg.chunk,in.rows[j].p+r.out-r.c);++dyn.inspected;
   }
   if(left<=0)return false;
  }
  return true;
 }
 void v8(ostream&o)const{
  tick.report(o);
#ifdef CHUNK_DIAG
  obs.write(o);
  o<<",\"resumed\":"<<resumes<<",\"paused_drop\":"<<drops<<",\"zero_rebuilt\":"<<zeros
   <<",\"max_scan\":"<<max_scan<<",\"max_move\":"<<max_move<<",\"max_expand\":"<<max_expand
   <<",\"max_restore\":"<<max_restore<<",\"max_pool\":"<<max_pool;
#endif
#define REPORT8(x) o<<",\"" #x "\":"<<dyn.x
  REPORT8(paused);REPORT8(pause_ranges);REPORT8(partial);
  o<<",\"span_expanded\":"<<dyn.expanded;
  REPORT8(all_back);REPORT8(cheap);REPORT8(fine);REPORT8(inspected);REPORT8(rebased);
  REPORT8(ordered);REPORT8(paid_spans);REPORT8(cut_ns);REPORT8(pause_ns);
  REPORT8(no_settle);REPORT8(saved_explicit);REPORT8(saved_starts);
#undef REPORT8
 }
 void run(){
  while(true){
   if(reject_query())return;
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   CLOCK9(auto begin9=meter9.start();)
   drain();int h=tick.update(m.steps,cfg,blocked);
   OBS9(i64 at=m.steps+1;)
   if(cfg.jump&&h>=2&&((cfg.mixed_jump&&(cfg.mode==81||cfg.mode==88||cfg.mode==89||cfg.mode==102||(cfg.mode>=92&&cfg.mode<=94))&&advance_mixed<true>(*this,h))||(cfg.pure_jump&&jump(h)))){
    m.observe(live.size(),pool.freeN);
    CLOCK9(meter9.close(begin9,m.steps,true);)
    OBS9(tick.flow.jump(*this,at);)
#ifdef CHUNK_DIAG
    for(int j:live){resumes+=was[j];was[j]=0;}
#endif
    continue;
   }
#ifdef CHUNK_DIAG
   auto last=obs;auto counters=dyn;
   i64 allocations=pool.allocs;
#endif
   i64 order0=tick.reordered;
   if(policy8.df){
    CLOCK9(auto order9=meter9.enter(4);)
    order();
    CLOCK9(meter9.leave(4,order9);)
   }
   OBS9(tick.flow.start(*this);)
#ifdef CHUNK_DIAG
   int before[64],n=live.size();copy_n(live.begin(),n,before);
   i64 v0=m.visits,e0=m.evict;
#endif
   if constexpr(Whole)if(starts&&!enough()){
    ++dyn.all_back;
    while(starts)detach(countr_zero(starts));
   }
   if constexpr(Lazy)Parent::template step_impl<true>(order0!=tick.reordered);
   else step();
   CLOCK9(meter9.close(begin9,m.steps,false);)
   OBS9(tick.flow.end(*this);)
#ifdef CHUNK_DIAG
   int left=n-int(m.evict-e0),paid=min(left,int(m.visits-v0));
   for(int i=0;i<n;++i){
    int j=before[i];
    if(i>=left)drops+=was[j];else if(i<paid)resumes+=was[j];
    was[j]=i>=paid&&i<left;zeros+=was[j];
   }
   max_scan=max(max_scan,obs.scanned-last.scanned);
   max_move=max(max_move,obs.compacted-last.compacted);
   max_expand=max(max_expand,dyn.expanded-counters.expanded);
   max_restore=max(max_restore,obs.restored_rows-last.restored_rows);
   max_pool=max(max_pool,i64(pool.allocs-allocations));
#endif
#ifdef AUDIT
   if(cfg.dump==2)snapshot();
#endif
  }
#ifdef AUDIT
  if(cfg.dump==2)audit_state(*this);
#endif
  assert(m.done==i64(qs.size())&&pool.freeN==cfg.cap);
 }
};
