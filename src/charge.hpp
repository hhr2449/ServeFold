#pragma once
// Optional diagnostic build only. Segments are disjoint; switching
// overhead remains in the charged times. Do not time this binary as release.
#ifdef SAMPLING
#define PHASE(x) MARK(x)
#elif defined(CHARGE)
#include <fstream>
#include <iostream>
#include <time.h>
struct Meter {
 enum Slot {outside, scheduler, client, cache, forecast, state, slots};
 long long ns[slots]={},last=0,changes=0;
 Slot current=outside;
 Slot change(Slot to){
  timespec t;clock_gettime(CLOCK_MONOTONIC,&t);
  auto now=t.tv_sec*1000000000LL+t.tv_nsec;
  auto prior=current;
  if(last)ns[prior]+=now-last;
  current=to;last=now;changes++;return prior;
 }
 ~Meter(){
  long peak=0;std::ifstream status("/proc/self/status");
  for(std::string k;status>>k;){
   if(k=="VmHWM:"){status>>peak;break;}
   std::string l;std::getline(status,l);
  }
  std::cerr<<"{\"switches\":"<<changes<<",\"scheduler_ns\":"<<ns[scheduler]<<",\"client_ns\":"<<ns[client]
           <<",\"cache_ns\":"<<ns[cache]<<",\"forecast_ns\":"<<ns[forecast]<<",\"state_ns\":"<<ns[state]
           <<",\"VmHWM_kib\":"<<peak<<"}\n";
 }
};
inline Meter meter;
#define PHASE(x) meter.change(Meter::x)
#else
#define PHASE(x) ((void)0)
#endif
