#pragma once
#ifdef OBS11
#define DIAG11(x) x
struct Diagnostics11 {
 ofstream windows{"windows.txt"};
 i64 loose=0,slack=0,attempts=0,fail_ns=0,active=0,full=0,peak=0,extrap=0,extrap_ns=0,maxctx=0;
 i64 parked=0,smaller=0,strict=0,waiting=0,unit_recompute=0,edge_equal=0,edge_cross=0;
 i64 fail[8]={},width[MaxBatch+1]={};
 template<class E> void record(E&e,int h,int s,int nd,int tokens,int cost,i64 dt){
  int n=e.live.size();
  bool shortfall=tokens-nd<i64(s-nd)*e.cfg.chunk;
  parked+=(n>s)*h;smaller+=shortfall*(h-1);
  strict+=(n==e.cfg.batch&&s==n&&!shortfall&&tokens<e.cfg.budget)*(h-1);
  waiting+=(!e.wait.empty())*h;
  auto end=event_ns(e.next());
  if(end>=0&&time_after(e.m.now,dt)==end)++edge_equal;
  if(end>=0&&time_after(e.m.now,dt)>end)++edge_cross;
  windows<<e.m.steps+1<<" "<<h<<" "<<n<<" "<<s<<" "<<nd<<" "<<tokens<<" "
         <<cost<<" "<<e.m.now<<" "<<dt<<" "<<e.pool.freeN<<" "<<e.wait.size()<<"\n";
 }
 void report(ostream&o){
#define X11(k) o<<",\"" #k "\":"<<k
  X11(loose);X11(slack);X11(attempts);X11(fail_ns);X11(parked);X11(smaller);X11(strict);X11(waiting);
  X11(unit_recompute);X11(edge_equal);X11(edge_cross);
  X11(full);X11(peak);X11(extrap);X11(extrap_ns);X11(maxctx);
  o<<",\"old_n\":"<<active<<",\"fail\":[";
  for(int i=0;i<8;++i)o<<(i?",":"")<<fail[i];
  o<<"],\"width\":[";
  for(int i=0;i<=64;++i)o<<(i?",":"")<<width[i];
  o<<"]";
 }
} diag11;
inline bool reject11(int i){++diag11.fail[i];return false;}
#else
#define DIAG11(x)
inline bool reject11(int){return false;}
#endif
