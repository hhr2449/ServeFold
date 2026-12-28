#pragma once
#include <bit>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <unordered_map>
#include <array>
#include <vector>
#include <memory>

// Only the pinned single-rank, untuned whole-model FPM. The SDK supplies
// prefill, full decode and mixed marginal, never an inferred baseline.
struct Factor22 {
 using I=std::int64_t;
 using Parts=int(*)(int,int,int,int,int,double*);
 using Prefix=std::array<int,3>;
 struct PrefixHash {
  std::size_t operator()(const Prefix& p)const{
   return (std::size_t(p[0])*1000003+p[1])*1000003+p[2];
  }
 };
 struct D {I full=0;double marginal=-1;};
 using Page=std::array<D,512>;
 Parts parts=nullptr;
 std::vector<std::vector<std::unique_ptr<Page>>> decode;
 std::unordered_map<Prefix,double,PrefixHash> prefixes;
 I mixed_calls=0;
 // Round the exact value of the binary64 seconds once. The extra multiply
 // by 1e9 in double can move a shape across a half-nanosecond boundary.
 static I ns(double ms){
  using Wide=unsigned __int128;
  auto bits=std::bit_cast<std::uint64_t>(ms/1000.);
  int shift=1075-int(bits>>52);
  if(shift<1||shift>126)throw std::out_of_range("invalid forward duration");
  constexpr std::uint64_t unit=1ULL<<52;
  Wide numerator=Wide((bits&(unit-1))|unit)*1000000000;
  Wide q=numerator>>shift;
  Wide rem=numerator-(q<<shift),half=Wide(1)<<(shift-1);
  q+=rem>half||(rem==half&&(q&1));
  if(!q||q>INT64_MAX)throw std::out_of_range("invalid ns duration");
  return I(q);
 }
 template<class Query> I evaluate(const std::array<I,5>& k,I& calls,I& decode_calls,I& pages,Query&& query){
  const int np=k[0],p=k[1],pkv=k[2],nd=k[3],dkv=k[4];
  double* pre=nullptr;
  D* d=nullptr;
  if(np)pre=&prefixes.try_emplace(Prefix{np,p,pkv},0.).first->second;
  if(nd){
   const auto b=std::size_t(nd),page=std::size_t(dkv)/512;
   if(b>=decode.size())decode.resize(b+1);
   auto& line=decode[b];
   if(page>=line.size())line.resize(page+1);
   if(!line[page]){line[page]=std::make_unique<Page>();++pages;}
   d=&(*line[page])[dkv%512];
  }
  // If both components are cold, one real mixed call fills both. Reusing
  // P does not replace the marginal D query with a pure decode estimate.
  bool missing_d=d&&(np?d->marginal<0:d->full==0);
  if(missing_d||(pre&&!*pre)){
   double item[3]{};
   if(query(np,p,pkv,missing_d?nd:0,missing_d?dkv:0,item))
    throw std::runtime_error("AISim component query rejected");
   ++calls;decode_calls+=!np;mixed_calls+=np&&missing_d;
   if(pre){
    if(*pre&&*pre!=item[0])throw std::runtime_error("nonseparable prefill charge");
    *pre=item[0];
   }
   if(missing_d){
    I full=ns(item[1]);
    if(d->full&&d->full!=full)throw std::runtime_error("nonseparable decode charge");
    d->full=full;
    if(np)d->marginal=item[2];
   }
  }
  return np?ns(*pre+(nd?d->marginal:0.)):d->full;
 }
};
