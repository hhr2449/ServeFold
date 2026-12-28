#pragma once
#include <algorithm>
namespace kv9 {
template<class i64,int P> struct Span{
  int n;
  int phase[P];
  i64 bias,first_due;
  i64 shift;
  // Move the coordinate system by one round without executing the span.
  void pause(){
   bias-=n;++first_due;++shift;
   int p=phase[P-1];
   for(int i=P-1;i>0;--i)phase[i]=phase[i-1];
   phase[0]=p;
  }
  i64 sum(i64 t)const{return bias+t*n;}
  void add(int c,i64 due,i64 t){
   if(!n)first_due=due;
   else first_due=std::min(first_due,due);
   ++n;++phase[(t-c)&(P-1)];bias+=c-t;
  }
  void remove(int c,i64 t){
   --n;--phase[(t-c)&(P-1)];bias-=c-t;
  }
  void merge(const Span&v){
   n+=v.n;first_due=std::min(first_due,v.first_due);bias+=v.bias;
   for(int i=0;i<P;i++)phase[i]+=v.phase[i];
  }
 };
}
