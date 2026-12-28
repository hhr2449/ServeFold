#pragma once
#include <cstdint>
#include <array>
#include <unordered_map>
#include <memory>
#include <vector>
#include <stdexcept>
#include "factor22_fpm.hpp"
#include "native22.hpp"
#include "pre22.hpp"

// One immutable whole-model estimator per batch. No expiry or cross-job state.
// Both stores use the identical callback, only after a committed query.
struct Direct22 {
 using I=std::int64_t;
 using Quote=I(*)(int,int,int,int,int);
 using Key=std::array<I,5>;
 struct Hash {
  std::size_t operator()(const Key& k)const{
   std::size_t h=0;
   for(auto n:k)h=h*1000003+n;
   return h;
  }
 };
 using Page=std::array<I,512>;
 std::vector<std::vector<std::unique_ptr<Page>>> decode;
 std::unordered_map<Key,I,Hash> by_key;
 Factor22 factor;
 PrefixMemo22 memo;
 std::unique_ptr<Native22> native;
 int mode=0;
 I native_calls=0;
 I lookup(const Key& k){
  ++native_calls;
  return Factor22::ns(native->ms(k[0],k[1],k[2],k[3],k[4]));
 }
 Quote quote;
 bool dense;
 I calls=0,pages=0,decode_calls=0,queries=0;
 Direct22(Quote q,bool enable):quote(q),dense(enable){}
 I price(const Key& k){
  ++queries;
  if(factor.parts)return factor.evaluate(k,calls,decode_calls,pages,factor.parts);
  if(mode==1||mode>=5){
   if(!k[0]){++decode_calls;return lookup(k);}
   if(mode<=5)return lookup(k);
   const auto old=memo.fills;
   double value=memo.pre(*native,k[0],k[1],k[2]);
   if(k[3])value+=native->marginal(k[3],k[4]);
   native_calls+=k[3]||memo.fills!=old;
   return Factor22::ns(value);
  }
  if(mode==4){
   return factor.evaluate(k,native_calls,decode_calls,pages,[&](int n,int t,int kv,int b,int past,double* dst){
    if(n)dst[0]=native->prefill(n,t,kv);
    if(b){
     auto [full,baseline]=native->decode_with_baseline(b,past);
     dst[1]=full;
     if(n)dst[2]=std::max(0.,full-baseline);
    }
    return 0;
   });
  }
  I* target;
  if(dense&&!k[0]){
   const auto b=std::size_t(k[3]),past=std::size_t(k[4]);
   if(b>=decode.size())decode.resize(b+1);
   auto& line=decode[b];
   const auto j=past/512;
   if(j>=line.size())line.resize(j+1);
   if(!line[j]){line[j]=std::make_unique<Page>();++pages;}
   target=&(*line[j])[past%512];
  }else{
   target=&by_key.try_emplace(k,0).first->second;
  }
  if(*target)return *target;
  auto value=mode?lookup(k):quote(k[0],k[1],k[2],k[3],k[4]);
  if(value<=0)throw std::runtime_error("Replay FPM rejected an issued shape");
  calls+=!mode;decode_calls+=!k[0];
  return *target=value;
 }
};
