#include "router20.h"
extern "C" int32_t sf_route20(const SFRoute20 *r){
 int j=0;
 for(int k=1;k<r->count;k++){
  auto a=r->workers[k], b=r->workers[j];
  if(a.visible_prefix_pages<b.visible_prefix_pages||
     (a.visible_prefix_pages==b.visible_prefix_pages&&a.unfinished<b.unfinished))j=k;
 }
 return j;
}
