#pragma once
#include <cstdint>
#include <memory>

// One bounded array per workflow. A collision replaces a price, never a key match.
struct PrefixMemo22 {
 struct Entry {int n,t,kv; double price;};
 std::unique_ptr<Entry[]> slots;
 std::int64_t hits=0,fills=0,replaced=0;
 template<class Model> double pre(Model& model,int n,int t,int kv) {
  if(!slots)slots=std::make_unique<Entry[]>(65536);
  std::uint64_t key=(std::uint64_t(n)<<38)|(std::uint64_t(t)<<20)|std::uint64_t(kv);
  auto& e=slots[(key*0x9e3779b97f4a7c15ULL)>>48];
  if(e.n==n && e.t==t && e.kv==kv){ ++hits; return e.price; }
  const double value=model.prefill(n,t,kv);
  replaced+=e.n!=0;
  ++fills;
  e={n,t,kv,value};
  return value;
 }
};
