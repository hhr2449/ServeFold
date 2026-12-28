// Included inside Engine. A prefix of decoder-only rows leaves S tokens
// for the last, still-prefilling row. If it must take S every round, nobody
// from the waiting queue can be probed. Stop strictly before its completion.
// Pure decode jumps are separate, and the two eligibility sets are disjoint.
i64 observed_until=0;
bool prefill(){
 const int b=int(live.size())-1;
 if(b<0||blocked||cfg.fixed||cfg.chunk!=INT_MAX||cfg.dump==2||cfg.dump==3)return false;
 if(cfg.fill==1&&observed_until>m.steps)return false;
 auto &r=qs[live.back()];const auto &a=in.rows[r.id];
 const int s=cfg.budget-b;
 int h=(a.p+r.out-r.c-1)/s;
 if(h<2)return false;
 ++m.fill_cases;
 if(cfg.profile&&((s==1&&r.out>0)||cfg.profile->coef[2]<0))return false;
 i64 sumc=0;
 const int prefix=front_size();
 if constexpr(Group)if(prefix){
  assert(prefix<=b);
  if constexpr(Dense){
   for(int i=0;i<prefix;i++){
    h=min(h,remaining_at(i)-1);
    sumc+=context_at(i);
   }
  }else{
   h=min(h,int(front.earliest-m.steps-1));
   if constexpr(Limited)if(front.until!=INT64_MAX)h=min(h,int(front.until-m.steps-1));
   sumc+=front.sum;
  }
  if(h<2){++m.fill_front_stop;return false;}
 }
 for(int i=prefix;i<b;i++){
  auto &d=qs[live[i]];
  if(!d.out||d.c!=in.rows[d.id].p+d.out-1)return false;
  h=min(h,target(d.id)-d.out-1);
  if(d.c/P<d.eager)h=min(h,P-d.c%P-1);
  if(h<2){++m.fill_front_stop;return false;}
  sumc+=d.c;
 }
 // The following additions form arithmetic progressions under the
 // standard integer clock. Arrival at the very end needs no earlier work.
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
 if(cfg.timeout!=INT64_MAX&&cost(h)>cfg.timeout-m.now){
  int l=0,u=h-1;
  while(l<u){int z=(l+u+1)/2;if(cost(z)<=cfg.timeout-m.now)l=z;else u=z-1;}
  h=l;++m.fill_cut;
 }
 if(h<2)return false;
 auto decode_need=[&](int n){
  int v=prefix_pages(n);
  for(int i=prefix;i<b;i++){int c=qs[live[i]].c;v+=pages(c+n)-pages(c);}
  return v;
 };
 auto need=[&](int n){return pages(r.c+n*s)-pages(r.c)+decode_need(n);};
 if(need(h)>pool.freeN){
  int l=0,u=h-1;
  while(l<u){int z=(l+u+1)/2;if(need(z)<=pool.freeN)l=z;else u=z-1;}
  h=l;++m.fill_capacity;
 }
 if(h<2)return false;
 // Delay only a new suffix. A missing ancestor excludes all resident
 // descendants. No other producer can insert a competing copy here.
 if(min(r.eager,(r.c+h*s)/P)>r.pinned_pages&&!pool.absent(a,r)){
  ++m.fill_present;return false;
 }
 m.fill_runs++;m.fill_rounds+=h;m.fill_visits+=i64(b+1)*h;
 m.fill_wait+=!wait.empty()?h:0;m.fill_mixed+=b?h:0;
 if(cfg.fill==1){observed_until=m.steps+h;return false;}
 if(cfg.dump==1){
  for(int t=1;t<=h;t++){
   int left=pool.freeN-need(t);
   cout<<"S "<<m.steps+t<<" "<<time_after(m.now,cost(t-1))<<" "<<left;
   for(int i=0;i<b;i++){
    int j=live[i];cout<<" "<<j<<",1,"<<qs[j].c+t+missing(i)<<",-1";
   }
   cout<<" "<<r.id<<","<<s<<","<<r.c+t*s<<",-1 F "<<left<<" "<<time_after(m.now,cost(t))<<"\n";
  }
 }
 PHASE(cache);
 if(cfg.fill==2){
  for(int t=0;t<h;t++){
   if constexpr(Group){
    int np=prefix_pages(t+1)-prefix_pages(t);if(np)pool.consume(np);
   }
   for(int i=prefix;i<b;i++){
    int j=live[i];pool.advance(in.rows[j],qs[j],1);
   }
   pool.advance(a,r,s);
  }
 }else{
  // Reordering fresh allocations cannot change any queue position.
  // No last-copy release or wait-head probe occurs inside the window.
  int dn=decode_need(h);if(dn)pool.consume(dn);
  for(int i=prefix;i<b;i++)qs[live[i]].c+=h;
  pool.advance(a,r,h*s);
 }
 r.grant=s;r.hit=-1;r.computed+=h*s;
 if constexpr(Group){if constexpr(!Dense)front.sum+=i64(h)*prefix;m.group_fill+=i64(h)*prefix;}
 for(int i=prefix;i<b;i++){
  auto &d=qs[live[i]];d.grant=1;d.hit=-1;d.computed+=h;d.out+=h;
 }
 m.generated+=i64(b)*h;m.computed+=i64(cfg.budget)*h;m.steps+=h;
 m.skipped+=h;++m.jumps;m.visits+=b+1;m.now=time_after(m.now,cost(h));
 return true;
}
