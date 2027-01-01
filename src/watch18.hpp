#pragma once
#include "directory18.hpp"
// Reference index. Every bit denotes at least one physical copy, including
// unpinned copies. Removals are reported only on the very last eviction.
struct PageWatch18 {
 vector<int>* touched23=nullptr;
 size_t words=0;
 vector<size_t> base;
 vector<uint64_t> bits;
 i64 changed=0,examined=0;
 void init(const Input& a,int count){
  words=(count+63)/64;
  base.resize(a.widths.size()+1);
  for(size_t g=0;g<a.widths.size();++g)base[g+1]=base[g]+words*a.widths[g];
  bits.resize(base.back());
 }
 void change(int j,int g,int start,int end,bool add){
  if(touched23){touched23->push_back(g);return;}
  uint64_t bit=uint64_t(1)<<(j%64);
  size_t p=base[g]+words*start+j/64;
  for(;start<end;++start,p+=words){
   uint64_t &v=bits[p];
   changed+=bool(v&bit)!=add;
   if(add)v|=bit;else v&=~bit;
  }
 }
 size_t bytes()const{return sizeof(size_t)*base.capacity()+sizeof(uint64_t)*bits.capacity();}
};

// At capacity C+d the extra idle copies form a FIFO prefix consisting
// of the last min(d,D) evictions at C, where D counts evicted pages
// (including private pages and gaps). Record only the newest eviction
// ordinal in each group. A read is safe if the entire prefix misses it.
struct Shadow18 {
 Directory18<i64> last;
 i64 bound=INT_MAX,reads=0,updates=0,overlap=0;
 void lost(int g,i64 ordinal){last[g]=ordinal;++updates;}
 void read(int g,i64 evicted){
  ++reads;
  auto stamp=static_cast<const Directory18<i64>&>(last)[g];
  if(stamp){++overlap;bound=min(bound,evicted-stamp);}
 }
};
