#pragma once
#include "writer23.hpp"

namespace sfj1 {
struct Gate23 {
 struct Test {
  int id=-1,src=-1,dst=-1,local=0,end=0;
  i64 at=-1;
 };
 Test below,above;
 int low=1,high=INT_MAX;
 i64 checked=0;
 void observe(int q,int id,int src,int dst,int h,int end,i64 at){
  const int d=end-h;
  ++checked;
  if(d<q){
   if(d>=low){low=d+1;below={id,src,dst,h,end,at};}
  }else if(d<high){high=d;above={id,src,dst,h,end,at};}
 }
 void write(std::ostream& out)const{
  out<<low<<','<<high<<','<<checked;
  for(const auto& t:{below,above})
   out<<','<<t.id<<','<<t.at<<','<<t.src<<','<<t.dst<<','<<t.local<<','<<t.end;
 }
};
}
