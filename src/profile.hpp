#pragma once
#include "kernel.hpp"
// Pure decode mean context advances by one exactly, even after floor.
// Prefix sum over the measured table segment and an affine sensitivity tail.
struct Profile{
 using Wide=WideTime;
 i64 coef[4],fixed[4097],dec[64][4096];
 Wide prefix[64][4097];
 explicit Profile(string f){
  ifstream src(f,ios::binary);
  src.read((char*)coef,sizeof coef);src.read((char*)fixed,sizeof fixed);src.read((char*)dec,sizeof dec);
  if(!src)throw runtime_error("missing or short profile");
  for(int b=0;b<64;b++){
   prefix[b][0]=0;
   for(int j=0;j<4096;j++)prefix[b][j+1]=prefix[b][j]+dec[b][j];
  }
 }
 Wide mixed(int tokens,int b,i64 sumc,i64 pairs)const{
  Wide t=fixed[tokens];
  if(tokens>b)t+=coef[0]+Wide(coef[1])*(tokens-b)+(Wide(coef[2])*pairs+512)/1024;
  if(b){
   int c=sumc/b;
   t+=dec[b-1][min(4095,c)]+Wide(coef[3])*b*max(0,c-4095);
  }
  return t;
 }
 Wide decode(int b,int c,int n)const{
  int l=min(c,4096),r=min(c+n,4096);
  Wide cost=prefix[b-1][r]-prefix[b-1][l];
  i64 k=n-(r-l);
  return cost+Wide(k)*dec[b-1][4095]+Wide(coef[3])*b*k*(2*max(c-4095,1)+k-1)/2;
 }
 Wide pure(int b,int c,int n)const{
  return Wide(fixed[b])*n+decode(b,c,n);
 }
 // Sum floor((a*i+r)/den) for 0<=i<n, all inputs nonnegative.
 // Remove whole multiples, then count the integer levels below the line
 // by swapping axes. The new denominator is strictly smaller.
 static Wide floors(Wide n,Wide den,Wide a,Wide r){
  Wide total=0;
  while(true){
   total+=(n*(n-1)/2)*(a/den)+n*(r/den);
   a%=den;r%=den;
   Wide y=a*n+r;
   if(y<den)return total;
   n=y/den;r=y%den;swap(a,den);
  }
 }
 Wide window(int n,int tokens,int b,i64 sumc,i64 first_pairs,i64 slope)const{
  int s=tokens-b;
  if(!s)return pure(b,int(sumc/b),n);
  Wide v=n*(Wide(fixed[tokens])+coef[0]+Wide(coef[1])*s);
  // mixed() charges decoder contexts through dec only. Its pair
  // coefficient multiplies the attention pairs of prefill tokens alone.
  v+=floors(n,1024,Wide(coef[2])*slope,Wide(coef[2])*first_pairs+512);
  if(b)v+=decode(b,int(sumc/b),n);
  return v;
 }
 Wide prefill_cost(int n,int tokens,int b,i64 sumc,i64 first_pairs)const{
  return window(n,tokens,b,sumc,first_pairs,i64(tokens-b)*(tokens-b));
 }
};
