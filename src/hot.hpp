#pragma once
#if defined(SF_GRID22) && defined(SF_ROUTING18)
#include "native_d22.hpp"
#endif
// A: FCFS over all active rows. No membership, shared clock or page summary.
// live[] is the parallel array of request ids. gap>0 is the exact remaining
// prefill/recompute work to produce the next output. gap==0 means caught up.
template<class Memory,Limit limit,Guard guard,int Kind=Plain,int Width=64,class State=Engine<Memory,limit,guard,Kind>>
struct HotEngine : State {
 using Base=State;
 using Base::cfg;using Base::in;using Base::m;using Base::pool;using Base::qs;
 using Base::live;using Base::wait;
 using Base::next;using Base::complete;using Base::blocked;
 using Base::gap_depth;using Base::gap_key;using Base::watch_gap;using Base::edge_at;
 struct Hot {int c,left,gap,hi;};
 Hot hot[Width];
#ifdef SF_ROUTING18
 // Correction to computed - (delivered - done) for resumed grants.
 i64 prefill_delta22=0;
 // Sticky per actor, not per shared estimator or speculative span.
 bool clipped22=false;
#endif
 static constexpr bool modern=Width>64;
 bool spare11=false,may_mix=false;
 explicit HotEngine(const Input &a,Conf c):Base(a,c){
  static_assert(limit==Histogram&&guard==OnFailure);
  if((!modern&&(!c.apc||c.fixed))||c.batch>Width||c.cutoff!=INT64_MAX||c.timeout!=INT64_MAX||
     c.cross||(c.registration!=Conf::Immediate&&c.registration!=Conf::Depth))
   throw invalid_argument("unsupported hot engine configuration");
 }
 // While the row is decoding, the cold count includes exactly the work
 // through r.c. All later grants belong to this same, uninterrupted lease.
 void project(int i){
  const auto &d=hot[i];int j=live[i];auto &r=qs[j];
  r.computed+=d.c-r.c;r.c=d.c;r.out=in.rows[j].d-d.left;
 }
 void observe_depth(int j){
  auto& covers=this->covers;
  if(covers.empty())covers.resize(in.widths.size());
  const auto &a=in.rows[j];auto &r=qs[j];int from=0;
  for(auto [g,end]:a.runs){
   auto &s=covers[g];
   if(s.owner>=0&&end>qs[s.owner].eager){
    auto &q=qs[s.owner];const auto &b=in.rows[s.owner];
    // A live owner has a slot because this suffix is shared. A released
    // owner has c==0. Change the hot bound before the next scheduling pass.
    if(q.slot>=0){
     int i=find(live.begin(),live.end(),s.owner)-live.begin();
     assert(i<int(live.size()));project(i);hot[i].hi=b.shared*P;
    }
    int z=min(b.shared,q.c/P);
    if(z>q.pinned_pages){pool.publish_to(b,q,z);++pool.flushes;}
    q.eager=b.shared;s.owner=-1;
   }
   int bound=max({s.depth,from,a.p/P});
   if(end>bound&&r.eager==a.shared){
    r.eager=bound;pool.deferred+=a.shared-bound;s.owner=j;
   }
   s.depth=max(s.depth,end);from=end;
  }
 }
 void drain(){
  if constexpr(requires{Base::windowed;})return;
  else while(true){
   auto [t,j]=next();
   if(j<0||t>m.now){this->peak_wait=max(this->peak_wait,wait.size());return;}
   if(in.rows[j].tree<0)this->idx++;else this->events.pop();
   if(cfg.registration==Conf::Depth)observe_depth(j);
   qs[j].ts=t;wait.push_back(j);m.client++;
  }
 }
 void wake(const Row&a,int c,int k){
  if(!cfg.gap||(gap_key>=0&&c/P<=gap_depth&&(c+k)/P>gap_depth&&edge_at(a,gap_depth)==gap_key)){
   blocked=false;m.wake_pub++;
  }else m.ignored_pub++;
 }
 void release(int j){
  auto& r=qs[j];
  if constexpr(requires{pool.release(r,cfg.apc,in.rows[j]);})pool.release(r,cfg.apc,in.rows[j]);
  else if constexpr(requires{pool.release(r,cfg.apc,0);})pool.release(r,cfg.apc,in.rows[j].p);
  else pool.release(r,cfg.apc);
 }
 bool direct_failure=false;
 bool pressure(int i,int need,vector<int>& victims,bool&pure){
  MARK(pressure);
  do{
   int tail=int(live.size())-1;project(tail);
   int j=live.back();auto &r=qs[j];live.pop_back();
   // With a fixed policy, the returning head needs at least 'need'
   // fresh pages. Only the old free pages and its partial page can pay.
   if constexpr(modern)if(i==tail)direct_failure=need>pool.freeN+(r.c%P!=0);
   if(cfg.dump)victims.push_back(this->external_id(j));
   m.reprocessed+=r.c;m.end_lease(r);
   PHASE(cache);MARK(release);release(j);PHASE(scheduler);MARK(pressure);
   ++r.preempt;++m.evict;wait.push_front(j);
   pure=blocked=false;
   if(i==tail){MARK(scheduler);return false;}
  }while(need>pool.freeN);
  direct_failure=true;MARK(scheduler);return true;
 }
 void retire(){
  int n=live.size(),i=0;
  while(hot[i].left)++i;
  int write=i;
  for(;i<n;i++){
   int j=live[i];
   if(!hot[i].left){
    MARK(restore);project(i);auto &r=qs[j];r.end=m.now;++m.done;
    m.end_lease(r);PHASE(cache);MARK(release);release(j);blocked=false;
    PHASE(client);complete(j);PHASE(state);
   }else{
    hot[write]=hot[i];live[write++]=j;
   }
  }
  live.resize(write);
 }
 template<bool Dump,class Prefix=nullptr_t>void step(Prefix* front=nullptr){
  int room=cfg.budget,ctx=0,prefill_tokens=0,miss=0;
  i64 pairs=0;
  bool pure=true,finishing=false,show_end=false;
  int first[Width],nf=0,grant[Width];
  bool pre=false,dec=false;
  int grouped=0,unpaid=0;
  vector<int> victims;
  bool lost=false;
  if constexpr(!is_same_v<Prefix,nullptr_t>){
   lost=front->pay(*this,victims);
   if(lost)pure=false;
   grouped=front->count;ctx=front->sum;room-=grouped;dec=true;
  }
  const int nr=live.size();
  // Admission and interrupted prefill already have current cold state.
  // In particular, the table class for a one-token recompute uses old
  // output, even though the scheduler must still treat it as mixed.
  auto dynamic=[&](int i,int j,int k){
   auto &d=hot[i];auto &r=qs[j];const auto &a=in.rows[j];
#ifdef SF_ROUTING18
   if(r.out)prefill_delta22+=int(k==d.gap)-(r.c>=a.p?k:0);
   if(cfg.fees)cfg.fees->work(r.c,k,a.p,r.out);
#endif
   if constexpr(Dump){show_end|=d.left==1;grant[i]=k;}
   if constexpr(modern)if(cfg.fixed){
    pre|=r.c<a.p;
    dec|=r.out>0&&r.c+k==a.p+r.out;
   }
   if(k==1&&r.out)ctx+=r.c;
   else{prefill_tokens+=k;pairs+=i64(k)*(2*r.c+k+1)/2;}
   // Capture the pre-sampling target. A last missing recovery token
   // can share the decode representation after this update.
   if constexpr(modern)if(cfg.reserve==3)unpaid+=pages(a.p+r.out)-pages(r.c+k);
   PHASE(cache);MARK(advance);pool.advance(a,r,k);PHASE(scheduler);
   r.computed+=k;d.c=r.c;d.gap-=k;room-=k;pure=false;
   if(!d.gap){
    if(!r.out)first[nf++]=j;
    ++r.out;finishing|=--d.left==0;
   }else{
    ++miss;
    // Recovery can reach c=p+out-1 without producing output this round.
    // Its next grant is already a decode when an earlier output exists.
    if(d.gap==1&&r.out)d.gap=0;
   }
  };
  int s=0;
  for(;s<int(live.size())&&room;s++){
   auto &d=hot[s];int c=d.c;
   if(d.gap){
    int k=min({room,cfg.chunk,d.gap}),need=pages(c+k)-pages(c);
    if constexpr(requires{Base::windowed;})if(cfg.envelope)this->certificate.test(cfg.budget-room,k,d.gap);
    if(need>pool.freeN&&!pressure(s,need,victims,pure))break;
    int j=live[s];
    if(blocked&&c<d.hi&&(c+k)/P>c/P)wake(in.rows[j],c,k);
    dynamic(s,j,k);
   }else{
    // A caught-up row requests one token. Allocate and publish at the
    // two distinct boundaries in FCFS order, never batch page requests.
    if(!(c&(P-1))){
     if(!pool.freeN&&!pressure(s,1,victims,pure))break;
     PHASE(cache);pool.consume(1);PHASE(scheduler);
    }else if(c<d.hi&&!((c+1)&(P-1))){
     int j=live[s];const auto &a=in.rows[j];
     if(blocked)wake(a,c,1);
     PHASE(cache);pool.publish_to(a,qs[j],(c+1)/P);PHASE(scheduler);
    }
    if constexpr(Dump){show_end|=d.left==1;grant[s]=1;}
#ifdef SF_ROUTING18
    if(cfg.fees)cfg.fees->grant(c,1,true);
#endif
    dec=true;ctx+=c;--room;d.c=c+1;finishing|=--d.left==0;
   }
  }
  if(blocked&&(!modern||room))m.avoided++;
  // A successful last allocation consumes the preceding free list and
  // the victim's residual page. No spare slot remains outside its hits.
  if constexpr(modern)if(int(live.size())<nr&&cfg.direct&&cfg.suppress&&!finishing){
   bool exhausted=!pool.freeN;
#ifdef TAIL_LRU
   exhausted|=cfg.apc&&!in.ids&&s==int(live.size())&&direct_failure;
#endif
   if(exhausted){blocked=true;gap_key=-1;++m.direct_guards;}
  }
  if(s==nr&&!blocked&&!lost){
   int prior=0,owed=0;
   if constexpr(!is_same_v<Prefix,nullptr_t>)
    if(cfg.reserve==2)owed=front->phase[(m.steps+1)&(P-1)];
   while(room&&int(live.size())+grouped<cfg.batch&&!wait.empty()){
    int j=wait.front();auto &r=qs[j];const auto &a=in.rows[j];
    PHASE(cache);MARK(probe);auto [h,pinned]=pool.probe(a,r);PHASE(scheduler);MARK(retry);
    int gap=a.p+r.out-h*P,k=min({room,cfg.chunk,gap});
    if constexpr(requires{Base::windowed;})if(cfg.envelope)this->certificate.test(cfg.budget-room,k,gap);
    if constexpr(modern)if(cfg.atomic_prefill&&k<gap)break;
    ++m.checks;
    if(pages(cfg.reserve?a.p+r.out:h*P+k)-pinned>pool.freeN){
     BOOK(book.finish(false));++m.failed;
     if((pure||(modern&&cfg.retry))&&cfg.suppress){
      blocked=true;++m.guards;
      if constexpr(modern){
       m.mixed_guards+=!pure;
       // N-L is the shallowest depth that could make admission possible.
       // u <= h+1 even when a pinned copy is hidden by an idle one.
       int N=pages(a.p+r.out),F=pool.freeN,L=F-h+pinned;
       if(cfg.retry<2)watch_gap(a,r,h);
       else{
        int J=N-L, u=h+1;
        if(cfg.retry==3&&J<=a.shared&&N<=F+u){
         u=0;
         for(int i=0;i<s;++i){
          ++m.overlap_scans;
          const auto &b=in.rows[live[i]];
          int z=min({a.shared,b.shared,pages(hot[i].c),N-1});
          if(z>u&&edge_at(a,z-1)==edge_at(b,z-1))u=z;
          else if(z>u){
           // Equal-depth prefix equality is monotone.
           int lo=u,hi=z;
           while(lo+1<hi){
            int mid=(lo+hi)/2;
            if(edge_at(a,mid-1)==edge_at(b,mid-1))lo=mid;else hi=mid;
           }
           u=lo;
          }
         }
        }
        gap_depth=J-1;
        gap_key=L>0&&J<=a.shared&&N<=F+u?edge_at(a,J-1):-1;
        m.depth_guards+=gap_key<0||J>h+1;
       }
      }else if(cfg.gap)watch_gap(a,r,h);
     }
     break;
    }
    if constexpr(modern)if(cfg.reserve==3&&pages(a.p+r.out)-pinned+unpaid+s+grouped>pool.freeN){
     BOOK(book.finish(false));++m.failed;break;
    }
    if constexpr(modern)if(cfg.reserve==2){
     // The calendar has already paid this round. Count its next phase
     // plus the outstanding known pages of every explicit predecessor.
     for(;prior<s;++prior){
      const auto& d=hot[prior];
      owed+=pages(d.c+max(1,d.gap))-pages(d.c);
     }
     if(pages(a.p+r.out)-pinned+owed>pool.freeN){
      BOOK(book.finish(false));++m.failed;break;
     }
    }
    ++m.admit;m.hits+=h*P;
    r.hit=h*P;r.hits+=r.hit;r.entered_h=r.hit;
    if(r.admit<0){r.admit=m.now;m.initial_hits+=r.hit;}
    else m.reprocessed-=r.hit;
    wait.pop_front();live.push_back(j);
    PHASE(cache);MARK(adopt);pool.adopt(a,r,h);PHASE(scheduler);
    hot[s]={r.c,a.d-r.out,gap,r.eager*P};dynamic(s,j,k);++s;
   }
  }
  MARK(scheduler);assert(s+grouped>0);
  spare11=room>0;
  if constexpr(modern)may_mix=miss||s<int(live.size());
  int tokens=cfg.budget-room,db=tokens-prefill_tokens;
  if constexpr(requires{Base::windowed;})if(cfg.envelope)
   this->certificate.round(tokens,!room&&(s<int(live.size())||
         (s>=nr&&!blocked&&int(live.size())+grouped<cfg.batch&&!wait.empty())));
  ++m.steps;m.computed+=tokens;m.pure+=pure;m.visits+=s;m.generated+=grouped+s-miss;
  BOOK(book.step=m.steps);
  bool show=false;
  if constexpr(Dump){
   m.victim_bytes=max(m.victim_bytes,victims.capacity()*sizeof(int));
   show=cfg.dump==1||cfg.dump==2||(cfg.dump==3&&(!pure||show_end));
   if(show){
    cout<<"S "<<m.steps<<" "<<m.now<<" "<<pool.freeN;
    for(int j:victims)cout<<" -"<<j;
    if constexpr(!is_same_v<Prefix,nullptr_t>)front->dump(*this,m.steps);
    for(int i=0;i<s;i++)
     cout<<" "<<this->external_id(live[i])<<","<<grant[i]<<","<<hot[i].c<<","<<(i<nr?-1:qs[live[i]].hit);
   }
  }
  PHASE(forecast);
#ifdef SF_ROUTING18
  if(cfg.fees){
   auto fee=cfg.fees->finish(i64(cfg.cap)*P,&clipped22);
   m.now=cfg.fees->replay?this->clock22.add(fee):time_after(m.now,fee);
  }else
#endif
  m.now=time_after(m.now,
                  modern&&cfg.fixed?5000000LL*(pre+dec):
                  cfg.profile?cfg.profile->mixed(tokens,db,ctx,pairs):5000000+40000LL*tokens+ctx+db+pairs);
  PHASE(state);
  for(int i=0;i<nf;i++){auto &r=qs[first[i]];r.first=m.now;
   m.misses+=r.first-r.ts>cfg.first_limit;
  }
  m.observe(live.size()+grouped,pool.freeN);
  if constexpr(!is_same_v<Prefix,nullptr_t>)front->commit(*this,1);
  if(finishing)retire();
  if constexpr(Dump)if(show)cout<<" F "<<pool.freeN<<" "<<m.now<<"\n";
 }
 // V6 histogram jump. Check the last row first for a common, immediately
 // disqualifying prefill. This may change a stop reason, never the bound.
 bool jump(int horizon=INT_MAX){
  const int b=live.size();
  if(!b)return false;
  const bool full=b==cfg.batch;
  if(!full&&!wait.empty()&&!blocked){++m.blocked_rounds;return false;}
  if(hot[b-1].gap){++m.stop_mixed;return false;}
  int k=horizon,count[P]={},sum=0;
  i64 *stop=&m.stop_finish;
  auto bound=[&](int h,i64 &reason){if(h<k){k=h;stop=&reason;}};
  for(int i=0;i<b;i++){
   const auto &d=hot[i];
   if(d.gap){++m.stop_mixed;return false;}
   bound(d.left-1,m.stop_finish);
   int phase=d.c&(P-1);
   if(d.c<d.hi&&k>=P-phase){bound(P-phase-1,m.stop_pub);++m.stops;}
   if(k<2){++*stop;return false;}
   ++count[(-d.c)&(P-1)];sum+=d.c;
  }
  PHASE(forecast);
#ifdef SF_ROUTING18
#ifdef SF_GRID22
  if(cfg.fees&&cfg.fees->direct)
   return native_d22(*this,b,sum,k,count,stop,full);
#endif
  Fees18::Slice quoted{};
  if(cfg.fees){
   // The capacity test below can still reject the very first decode.
   // Only committed grants require a covered price.
   // Never consume an unclipped interval past this replica's bound.
   if(cfg.fees->replay){
    i64 left=i64(cfg.cap)*P-sum;
    if(left<b)return false;
    k=int(min<i64>(k,1+left/b));
   }
   quoted=cfg.fees->slice(b,sum,true);
   if(!quoted.start)return false;
   k=min(k,quoted.size());
   if(k<2)return false;
  }
#endif
  auto cost=[&](i64 h)->WideTime{
#ifdef SF_ROUTING18
   if(cfg.fees)return quoted.cost(h);
#endif
   if constexpr(modern)if(cfg.fixed)return 5000000LL*h;
   if(cfg.profile)return cfg.profile->pure(b,sum/b,h);
   return h*(5000000+40001LL*b+sum)+b*h*(h-1)/2;
  };
  if(i64 end=next_read_ns(*this,!full&&wait.empty());end>=0){
   i64 diff=end-m.now;
   // The cumulative cost may reach an arrival and then stay flat.
#ifdef SF_ROUTING18
   if(cfg.fees&&cfg.fees->replay){
    auto preview=this->clock22;
    for(int i=0;i<k;i++){
     // Admission checks raw ms, actor sampling sees published ns. Stop
     // on either boundary and let Ready decide actual visibility.
     i64 published=preview.add(quoted.one(i));
     if(published>=end||preview.reached(end)){bound(i+1,m.stop_arrival);break;}
    }
   }else
#endif
   if(cost(k)>=diff){
    int l=1,u=k;
    while(l<u){int mid=(l+u)/2;if(cost(mid)>=diff)u=mid;else l=mid+1;}
    // A bulk allocation must not conceal evictions in retired steps.
    if(cfg.ordered23&&l>1&&cost(l)>diff)--l;
    bound(l,m.stop_arrival);
   }
  }
  PHASE(scheduler);MARK(jump);
  int q=pool.freeN/b,r=pool.freeN%b,s=0;
  while(r>=count[s])r-=count[s++];
  if(i64(q)*P+s<k)bound(q*P+s,m.stop_capacity);
  ++*stop;if(k<2)return false;
  auto need=[&](int n){return n/P*b+accumulate(count,count+n%P,0);};
  if(cfg.dump==1){
#ifdef SF_ROUTING18
   auto trace_clock=this->clock22;
#endif
   i64 trace_time=m.now;
   for(int t=1;t<=k;t++){
    int left=pool.freeN-need(t);
    cout<<"S "<<m.steps+t<<" "<<trace_time<<" "<<left;
    for(int i=0;i<b;i++)cout<<" "<<this->external_id(live[i])<<",1,"<<hot[i].c+t<<",-1";
#ifdef SF_ROUTING18
    if(cfg.fees&&cfg.fees->replay)trace_time=trace_clock.add(quoted.one(t-1));
    else
#endif
    trace_time=time_after(m.now,cost(t));
    cout<<" F "<<left<<" "<<trace_time<<"\n";
   }
  }
#ifdef SF_ROUTING18
  if(cfg.fees)cfg.fees->commit_span(k);
#endif
  PHASE(cache);pool.consume(need(k));PHASE(state);
  for(int i=0;i<b;i++){hot[i].c+=k;hot[i].left-=k;}
  m.generated+=i64(k)*b;m.computed+=i64(k)*b;
#ifdef SF_ROUTING18
  if(cfg.fees&&cfg.fees->replay){
   for(int i=0;i<k;i++)m.now=this->clock22.add(quoted.one(i));
  }else
#endif
  m.now=time_after(m.now,cost(k));
  m.pure+=k;m.steps+=k;++m.jumps;m.skipped+=k;m.visits+=b;
  if(blocked){m.avoided+=k;m.guard_jumps+=k;}
  return true;
 }
 // Same window and modes as V6 prefill.hpp. Every non-tail row is
 // rechecked, and none may complete or publish within this window.
 i64 observed_until=0;
 bool prefill(){
  const int b=int(live.size())-1;
  if(b<0||blocked||cfg.chunk!=INT_MAX||cfg.dump==2||cfg.dump==3)return false;
  if(cfg.fill==1&&observed_until>m.steps)return false;
  auto &tail=hot[b];const int s=cfg.budget-b;
  int h=(tail.gap-1)/s;
  if(h<2)return false;
  ++m.fill_cases;
  auto &r=qs[live[b]];const auto &a=in.rows[r.id];
  if(cfg.profile&&((s==1&&r.out>0)||cfg.profile->coef[2]<0))return false;
  i64 sumc=0;
  for(int i=0;i<b;i++){
   const auto &d=hot[i];
   if(d.gap)return false;
   h=min(h,d.left-1);
   if(d.c<d.hi)h=min(h,P-d.c%P-1);
   if(h<2){++m.fill_front_stop;return false;}
   sumc+=d.c;
  }
  const i64 first_pairs=i64(s)*(2LL*r.c+s+1)/2;
  auto cost=[&](i64 n)->WideTime{
   if(cfg.profile)return cfg.profile->prefill_cost(n,cfg.budget,b,sumc,first_pairs);
   return i64(n*(5000000+40000LL*cfg.budget+sumc+b+first_pairs)+(i64(s)*s+b)*n*(n-1)/2);
  };
  auto end=event_ns(next());
  if(end>=0&&cost(h-1)>=end-m.now){
   int l=1,u=h-1;
   while(l<u){int z=(l+u)/2;if(cost(z)>=end-m.now)u=z;else l=z+1;}
   h=l;++m.fill_arrival;
  }
  if(h<2)return false;
  auto decode_need=[&](int n){
   int v=0;
   for(int i=0;i<b;i++){int c=hot[i].c;v+=pages(c+n)-pages(c);}
   return v;
  };
  auto need=[&](int n){return pages(r.c+n*s)-pages(r.c)+decode_need(n);};
  if(need(h)>pool.freeN){
   int l=0,u=h-1;
   while(l<u){int z=(l+u+1)/2;if(need(z)<=pool.freeN)l=z;else u=z-1;}
   h=l;++m.fill_capacity;
  }
  if(h<2)return false;
  if(min(r.eager,(r.c+h*s)/P)>r.pinned_pages&&!pool.absent(a,r)){
   ++m.fill_present;return false;
  }
  ++m.fill_runs;m.fill_rounds+=h;m.fill_visits+=i64(b+1)*h;
  m.fill_wait+=!wait.empty()?h:0;m.fill_mixed+=b?h:0;
  if(cfg.fill==1){observed_until=m.steps+h;return false;}
  if(cfg.dump==1){
   for(int t=1;t<=h;t++){
    int left=pool.freeN-need(t);
    cout<<"S "<<m.steps+t<<" "<<time_after(m.now,cost(t-1))<<" "<<left;
    for(int i=0;i<b;i++)cout<<" "<<this->external_id(live[i])<<",1,"<<hot[i].c+t<<",-1";
    cout<<" "<<r.id<<","<<s<<","<<r.c+t*s<<",-1 F "<<left<<" "<<time_after(m.now,cost(t))<<"\n";
   }
  }
  PHASE(cache);
  if(cfg.fill==2){
   for(int t=0;t<h;t++){
    for(int i=0;i<b;i++)if(!((hot[i].c+t)&(P-1)))pool.consume(1);
    pool.advance(a,r,s);
   }
  }else{
   int dn=decode_need(h);if(dn)pool.consume(dn);
   pool.advance(a,r,h*s);
  }
  r.grant=s;r.hit=-1;r.computed+=h*s;tail.gap-=h*s;tail.c=r.c;
  if(tail.gap==1&&r.out)tail.gap=0;
  for(int i=0;i<b;i++){hot[i].c+=h;hot[i].left-=h;}
  m.generated+=i64(b)*h;m.computed+=i64(cfg.budget)*h;m.steps+=h;
  m.skipped+=h;++m.jumps;m.visits+=b+1;m.now=time_after(m.now,cost(h));
  return true;
 }
#ifdef AUDIT
 void snapshot(){
  for(int i=0;i<int(live.size());i++)project(i);
  audit_state(*this);
 }
#endif
 void run(){
  while(true){
   if(this->reject_query())return;
   BOOK(book.step=m.steps);
   PHASE(client);
   if(live.empty()&&wait.empty()){
    auto e=next();if(e.second<0)break;
    i64 t=max(m.now,e.first);m.idle_ns+=t-m.now;m.now=t;
   }
   drain();
   PHASE(scheduler);MARK(jump);
   if(cfg.jump){
    if(cfg.fill&&prefill()){
     m.observe(live.size(),pool.freeN);
#ifdef AUDIT
     if(cfg.dump==4)snapshot();
#endif
     continue;
    }
    if(cfg.dump!=2&&jump()){m.observe(live.size(),pool.freeN);continue;}
   }
   PHASE(scheduler);
   if(cfg.dump)step<true>();else step<false>();
#ifdef AUDIT
   if(cfg.dump==2)snapshot();
#endif
  }
  PHASE(outside);
#ifdef AUDIT
  if(cfg.dump==2||cfg.dump==4)audit_state(*this);
#endif
  assert(m.done==i64(qs.size())&&pool.freeN==cfg.cap);
 }
};
