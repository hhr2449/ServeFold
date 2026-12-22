#pragma once
// Both representations operate on one Engine subobject. Only switch between
// committed rounds. Queue ownership and the reader map never move.
struct AutoChunk:ChunkEngine<FrontPool,Histogram,OnFailure>{
 AutoChunk(const Input&a,Conf c):ChunkEngine(a,c){m.chosen=57;}
};
struct AutoHot:HotEngine<FrontPool,Histogram,OnFailure>{
 AutoHot(const Input&a,Conf c):HotEngine(a,c){m.chosen=51;}
};
template<int Kind>
struct Adaptive:HotEngine<FrontPool,Histogram,OnFailure,Kind>{
 using Hot=HotEngine<FrontPool,Histogram,OnFailure,Kind>;
 using Core=typename Hot::Base;
 using Hot::cfg;using Hot::in;using Hot::m;using Hot::live;using Hot::pool;
 using Hot::qs;using Hot::wait;using Hot::next;using Hot::hot;using Hot::project;
 using Core::front;using Core::remove_member;using Core::attach;
 explicit Adaptive(const Input&a,Conf c):Hot(a,c){m.chosen=Kind==Ordered?60:39;}
 static constexpr int period=128,enter=7,leave=4;
 void summarize(){
  ++m.entered;m.moved+=live.size();
  for(int i=0;i<int(live.size());++i){
   project(i);
   if(front.n==i&&live.size()>=8)attach(live[i]);
  }
 }
 void materialize(){
  ++m.exited;m.moved+=live.size();
  while(front.n)remove_member(--front.n);
  front={};
  for(int i=0;i<int(live.size());++i){
   int j=live[i];const auto &r=qs[j];const auto &a=in.rows[j];
   int gap=a.p+r.out-r.c;
   hot[i]={r.c,a.d-r.out,(r.out&&gap==1)?0:gap,r.eager*P};
  }
 }
 template<bool grouped> bool epoch(){
  int width=0,sampled=0;
  while(true){
   if(this->reject_query())return false;
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)return false;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   if constexpr(grouped)Core::drain();else Hot::drain();
   if(cfg.jump){
    if(cfg.fill&&(grouped?Core::prefill():Hot::prefill())){
     m.observe(live.size(),pool.freeN);
#ifdef AUDIT
     if(cfg.dump==4){if constexpr(grouped)Core::snapshot();else Hot::snapshot();}
#endif
     continue;
    }
    if(grouped?Core::jump():Hot::jump()){m.observe(live.size(),pool.freeN);continue;}
   }
   width+=int(live.size());
   if constexpr(grouped){Core::step();++m.summary_rounds;}
   else{
    if(cfg.dump)Hot::template step<true>();else Hot::template step<false>();
    ++m.hot_rounds;
   }
#ifdef AUDIT
   if(cfg.dump==2){if constexpr(grouped)Core::snapshot();else Hot::snapshot();}
#endif
   if(++sampled==period){
    if(grouped?width<=period*leave:width>=period*enter)return true;
    width=sampled=0;
   }
  }
 }
 void run(){
  while(epoch<false>()){
   summarize();
   if(!epoch<true>())break;
   materialize();
  }
#ifdef AUDIT
  if(cfg.dump==2||cfg.dump==4)audit_state(*this);
#endif
  if(!m.rejected)assert(m.done==i64(qs.size())&&pool.freeN==cfg.cap);
 }
};
