#pragma once
#include "scan11.hpp"
template<class E> bool attempt11(E&e,int h){
 const int mode=e.cfg.mode;
 if(mode==71)return false;
 DIAG11(auto t=Clock::now();++diag11.attempts;)
 bool ok=false;
 switch(mode){
  case 82:ok=advance_mixed<false>(e,h);break;
  case 83:ok=scan11<true,false>(e,h);break;
  case 84:if(!e.cfg.profile)ok=scan11<false,false>(e,h);break;
  case 97:case 98:case 100:case 91:case 85:case 90:ok=scan11<false,false>(e,h);break;
  case 99:case 86:ok=scan11<false,true>(e,h);break;
  case 87:if(!policy8.period&&!policy8.df)ok=e.prefill();break;
 }
 DIAG11(if(!ok)diag11.fail_ns+=chrono::duration_cast<chrono::nanoseconds>(Clock::now()-t).count();)
 return ok;
}
