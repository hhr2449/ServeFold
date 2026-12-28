#pragma once
// Diagnostic build only. Preserve the chronological identity of every
// pause, resumption, and victim, including pauses interrupted by a jump.
#ifdef V9_OBS
struct Flow9 {
 vector<unsigned char> parked;
 uint64_t seq=14695981039346656037ULL;
 i64 paused=0,resumed=0,lost=0,events=0;
 int old[MaxBatch],n=0;
 i64 before_visit=0,before_evict=0;
 void push(i64 t,int j,int what){
  ++events;
  seq=(seq^uint64_t(t))*1099511628211ULL;
  seq=(seq^(uint64_t(j)*8+what))*1099511628211ULL;
 }
 template<class E> void start(const E&e){
  if(parked.empty())parked.resize(e.qs.size());
  n=e.live.size();copy_n(e.live.begin(),n,old);
  before_visit=e.m.visits;before_evict=e.m.evict;
 }
 template<class E> void end(const E&e){
  i64 t=e.m.steps;
  int left=n-int(e.m.evict-before_evict),s=min(left,int(e.m.visits-before_visit));
  for(int i=n;i>left;){
   int j=old[--i];push(t,j,parked[j]?4:3);lost+=parked[j];parked[j]=0;
  }
  for(int i=0;i<left;i++){
   int j=old[i];
   if(i>=s){push(t,j,1);++paused;parked[j]=1;}
   else if(parked[j]){push(t,j,2);++resumed;parked[j]=0;}
  }
 }
 template<class E> void jump(const E&e,i64 t){
  if(parked.empty())return;
  for(int j:e.live)if(parked[j]){push(t,j,2);++resumed;parked[j]=0;}
 }
 void report(ostream&o)const{
  o<<",\"flow\":\""<<seq<<"\",\"flow_n\":"<<events<<",\"zeros9\":"<<paused
   <<",\"resumes9\":"<<resumed<<",\"lost9\":"<<lost;
 }
};
struct Cuts9 {
 ofstream cuts,flags;
 vector<int> prev;
 int full=0;
 i64 cut_t=0,pressure=0,same=0,run=0,longest=0,missing=0,checked=0,checked_members=0;
 i64 dropped=0,done=0,singletons=0,mixed=0,opportunity=0,op_rows=0,aligned=0,without_short=0;
 Cuts9(){
  if(auto p=getenv("KV9_CUTS"))cuts.open(p);
  if(auto p=getenv("KV9_FLAGS"))flags.open(p,ios::binary);
 }
 void row(i64 t,const Conf&c,int n,int left,int paid,int *id,bool*ok,int *u,bool new_entries){
  bool multi=false;
  int stable=0,streak=0;
  for(int i=0;i<paid;i++){
   if(u[i]>1)multi=true;
   if(ok[i]){if(++streak>=2)stable+=streak==2?2:1;}
   else streak=0;
  }
  bool event=multi||left!=n||new_entries;
  mixed+=event;opportunity+=event&&stable;op_rows+=event?stable:0;
  if(flags.is_open())flags.put(char(!event?0:stable?2:1));
  if(t==cut_t+1&&!prev.empty()&&!policy8.df){
   bool bound=i64(c.budget)>=i64(full)*c.chunk+c.batch-full;
   checked+=bound;
   for(int j:prev){
    int i=find(id,id+n,j)-id;
    if(i==n){++done;continue;}
    if(i>=left){++dropped;continue;}
    checked_members+=bound;missing+=bound&&i>=paid;
   }
  }
  int l=paid,r=paid;
  while(l&&ok[l-1])--l;
  while(r<left&&ok[r])++r;
  if(l==paid||paid==r)return;
  int a=0,h=0,z=0,S=0;
  for(int i=0;i<l;i++){
   S+=u[i];
   if(u[i]==c.chunk)++a;
   else if(u[i]==1)++h;
   else ++z;
  }
  assert(S<c.budget&&c.budget<S+r-l);
  bool align=c.chunk>=c.batch&&c.budget%c.chunk==0;
  aligned+=align;without_short+=!z;pressure+=left!=n;singletons+=paid-l==1;
  vector<int> members(id+l,id+r);
  bool again=t==cut_t+1&&members==prev;
  same+=again;run=again?run+1:1;longest=max(longest,run);
  if(cuts.is_open()){
   cuts<<t<<','<<c.budget<<','<<c.chunk<<','<<a<<','<<h<<','<<z<<','<<S<<','<<r-l<<','<<paid-l<<','<<n-left<<','<<run<<',';
   for(int j:members)cuts<<j<<' ';
   cuts<<',';
   for(int i=0;i<l;i++)if(u[i]>1&&u[i]!=c.chunk)cuts<<u[i]<<' ';
   cuts<<',';
   for(int i=n;i>left;)cuts<<id[--i]<<' ';
   cuts<<'\n';
  }
  assert(!align||z>0);
  prev=move(members);cut_t=t;full=a;
 }
 void report(ostream&o)const{
#define NUM9(x) o<<",\"" #x "\":"<<x
  NUM9(pressure);NUM9(same);NUM9(longest);NUM9(missing);NUM9(checked);
  NUM9(checked_members);NUM9(singletons);NUM9(mixed);
  o<<",\"next_victims\":"<<dropped<<",\"next_finished\":"<<done;
  NUM9(opportunity);NUM9(op_rows);NUM9(aligned);NUM9(without_short);
#undef NUM9
 }
};
#define OBS9(a) a
#else
#define OBS9(a)
#endif
