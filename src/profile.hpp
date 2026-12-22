#pragma once
#include "kernel.hpp"
// Pure decode mean context advances by one exactly, even after floor.
// Prefix sum over the measured table segment and an affine sensitivity tail.
struct Profile{
 i64 coef[4],fixed[4097],dec[64][4096],prefix[64][4097];
 explicit Profile(string f){
  ifstream src(f,ios::binary);
  src.read((char*)coef,sizeof coef);src.read((char*)fixed,sizeof fixed);src.read((char*)dec,sizeof dec);
  if(!src)throw runtime_error("missing or short profile");
  for(int b=0;b<64;b++){
   prefix[b][0]=0;
   for(int j=0;j<4096;j++)prefix[b][j+1]=prefix[b][j]+dec[b][j];
  }
 }
 i64 mixed(int tokens,int b,i64 sumc,i64 pairs)const{
  i64 t=fixed[tokens];
  if(tokens>b)t+=coef[0]+coef[1]*(tokens-b)+(coef[2]*pairs+512)/1024;
  if(b){
   int c=sumc/b;
   t+=dec[b-1][min(4095,c)]+coef[3]*b*max(0,c-4095);
  }
  return t;
 }
 i64 pure(int b,int c,int n)const{
  int l=min(c,4096),r=min(c+n,4096);
  i64 cost=fixed[b]*n+prefix[b-1][r]-prefix[b-1][l];
  i64 k=n-(r-l);
  return cost+k*dec[b-1][4095]+coef[3]*b*k*(2*max(c-4095,1)+k-1)/2;
 }
 // Sum floor((a*i+r)/den) for 0<=i<n, all inputs nonnegative.
 // Remove whole multiples, then count the integer levels below the line
 // by swapping axes. The new denominator is strictly smaller.
 static i64 floors(i64 n,i64 den,i64 a,i64 r){
  i64 total=0;
  while(true){
   total+=(n*(n-1)/2)*(a/den)+n*(r/den);
   a%=den;r%=den;
   i64 y=a*n+r;
   if(y<den)return total;
   n=y/den;r=y%den;swap(a,den);
  }
 }
 i64 prefill_cost(int n,int tokens,int b,i64 sumc,i64 first_pairs)const{
  int s=tokens-b;
  i64 v=n*(fixed[tokens]+coef[0]+coef[1]*s);
  // mixed() charges decoder contexts through dec only. Its pair
  // coefficient multiplies the attention pairs of prefill tokens alone.
  v+=floors(n,1024,coef[2]*i64(s)*s,coef[2]*first_pairs+512);
  if(b)v+=pure(b,int(sumc/b),n)-fixed[b]*n;
  return v;
 }
};
