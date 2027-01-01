#pragma once
// Linux process CPU samples. Volatile phase markers, no per-call clocks.
// Signal handler touches only sig_atomic_t objects, no I/O or allocation.
#ifdef SAMPLING
#include <csignal>
#include <sys/time.h>
namespace sampling {
enum Phase {outside,scheduler,client,cache,forecast,state,probe,adopt,advance,release,jump,pressure,retry,restore,reading,calendar,rank,writing,init,phase_count};
enum Detail {rest,allocate,publish,queue,maximum,exception,detail_count};
inline volatile sig_atomic_t phase=outside,detail=rest;
inline volatile sig_atomic_t count[phase_count],specific[detail_count];
inline void hit(int){
 auto p=phase;
 count[p]=count[p]+1;
 if(p!=outside){
  auto d=detail;
  specific[d]=specific[d]+1;
 }
}
inline void start(){
 struct sigaction a{};a.sa_handler=hit;sigemptyset(&a.sa_mask);a.sa_flags=SA_RESTART;
 if(sigaction(SIGPROF,&a,nullptr))throw runtime_error("SIGPROF");
 itimerval t{{0,1000},{0,1000}};
 if(setitimer(ITIMER_PROF,&t,nullptr))throw runtime_error("ITIMER_PROF");
}
inline void stop(){
 itimerval t{};setitimer(ITIMER_PROF,&t,nullptr);
 const char* labels[]={"outside","scheduler","client","cache","forecast","state","probe","adopt","advance","release","jump","pressure","retry","restore","reading","calendar","rank","writing","init"};
 cerr<<"{";
 for(int j=0;j<phase_count;j++)cerr<<(j?",":"")<<"\""<<labels[j]<<"\":"<<count[j];
 const char* kinds[]={"rest","allocate","publish","queue","maximum","exception"};
 for(int j=0;j<detail_count;j++)cerr<<",\""<<kinds[j]<<"\":"<<specific[j];
 cerr<<"}\n";
}
struct ScopedPhase{
 sig_atomic_t prev;
 explicit ScopedPhase(Phase p):prev(phase){phase=p;}
 ~ScopedPhase(){phase=prev;}
};
struct Region{
 sig_atomic_t prev;
 explicit Region(Detail d):prev(detail){detail=d;}
 ~Region(){detail=prev;}
};
}
#define PART(x) sampling::Region measured(sampling::x)
#define MARK(x) (sampling::phase=sampling::x)
#define SAMPLE_SCOPE(x) sampling::ScopedPhase scoped_phase(sampling::x)
#else
#define PART(x) ((void)0)
#define MARK(x) ((void)0)
#define SAMPLE_SCOPE(x) ((void)0)
#endif
