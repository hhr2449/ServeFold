#pragma once
// A stable leading run fits every admissible epoch budget. Keep the exact
// same front, page pool, publication calendar and victim logic as V7.
// Only rows outside the prefix can need a permutation or receive no grant.
template<int kind>
struct Head8 : Engine<FrontPool,Histogram,OnFailure,kind> {
 using Base=Engine<FrontPool,Histogram,OnFailure,kind>;
 using Base::in;using Base::m;using Base::live;using Base::qs;
 using Base::front;using Base::cfg;using Base::blocked;using Base::wait;
 EpochClock tick;
 i64 paused=0,moved_rows=0;
 Head8(const Input&a,Conf c):Base(a,c),tick(c){}
 void v8(ostream&o)const{
  tick.report(o);o<<",\"paused\":"<<paused<<",\"ordered\":"<<moved_rows;
 }
 void order(){
  int n=live.size(),first=front.n;
  auto ready=[&](int j){auto &r=qs[j];return r.out&&r.c==in.rows[j].p+r.out-1;};
  while(first<n&&ready(live[first]))++first;
  int last=n-1;
  while(last>first&&!ready(live[last]))--last;
  if(last<=first)return;
  int tail[64],d=0,w=first;
  for(int i=first;i<=last;i++){
   int j=live[i];
   if(ready(j))live[w++]=j;else tail[d++]=j;
  }
  copy_n(tail,d,live.begin()+w);
  ++tick.reordered;moved_rows+=last-first+1;
  // Catch up the relocated decoders before resource decisions.
  if(n>=8||front.n)while(front.n<w){
   int k=front.n;
   this->attach(live[k]);
   if(front.n==k)break;
  }
 }
 void run(){
  while(true){
   if(live.empty()&&wait.empty()){
    auto e=this->next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   this->drain();
   int h=tick.update(m.steps,cfg,blocked);
   OBS9(i64 at=m.steps+1;)
   if(cfg.jump&&h>=2&&this->jump(h)){OBS9(tick.flow.jump(*this,at);)continue;}
   if(policy8.df)order();
   OBS9(tick.flow.start(*this);)
   i64 balance=live.size()+m.visits+m.evict-m.admit;
   this->step();
   OBS9(tick.flow.end(*this);)
   paused+=balance-m.visits-m.evict+m.admit;
#ifdef AUDIT
   if(cfg.dump==2)this->snapshot();
#endif
  }
#ifdef AUDIT
  if(cfg.dump==2)this->snapshot();
#endif
  assert(m.done==i64(qs.size())&&this->pool.freeN==cfg.cap);
 }
};
