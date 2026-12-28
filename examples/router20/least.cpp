#include "router20.h"
extern "C" int32_t sf_route20(const SFRoute20 *r){
 int best=0;
 for(int j=1;j<r->count;++j)
  if(r->workers[j].unfinished<r->workers[best].unfinished)best=j;
 return best;
}
